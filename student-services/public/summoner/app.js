'use strict';

/* ============================================================
   圣谱召唤师 · 知域远征
   单人对战 2 名 AI 召唤师 · 答题召唤 / 领地争夺 / 连锁 / 回城
   ============================================================ */

/* ── 元素 ───────────────────────────────────────────── */

const RACES = {
  dragon: { key: 'dragon', label: '龙族',   color: '#d2593a' },
  human:  { key: 'human',  label: '人形',   color: '#e0b45c' },
  beast:  { key: 'beast',  label: '兽族',   color: '#a6b45c' },
  slime:  { key: 'slime',  label: '史莱姆', color: '#58a894' },
  elf:    { key: 'elf',    label: '精灵',   color: '#6fa8d8' },
  undead: { key: 'undead', label: '亡灵',   color: '#9a86c6' }
};

/* 种族共鸣链：龙族→人形→兽族→史莱姆→精灵→亡灵→龙族 · 占优 ×1.3，吃亏 ×0.8 */
const RACE_BEATS = { dragon: 'human', human: 'beast', beast: 'slime', slime: 'elf', elf: 'undead', undead: 'dragon' };

/* ── 种族特性（2026-11-29 重构）────────────────────────────
   特性从「每张卡自己带」改成「一个种族一套」：同族三只共享同一种效果，
   玩家选种族 = 选打法，不用再逐张猜这张卡是什么特性。
   六个效果各占一个独立机制，避免出现两个「加血」这种分不清的组合：
   - 强打：出手伤害 ×1.5（爆发）
   - 先制：先出手，击破则对方不反击（节奏）
   - 复生：首次被击破时以 35% 生命复活一次（赖场）
   - 黏体：受到的所有伤害 −25%（减伤）
   - 连锁：人形守土时，整条人族连锁合兵迎战，攻/血相加（阵地/经营）
   - 回复：打死对方后回血——攻方回满，守方回 50%（续航）
   装备仍然可以额外给「先制 / 贯通 / 反弹 / 卷轴」等临时效果，与种族特性叠加。 */
const RACE_TRAIT = {
  dragon: { key: 'heavy',  label: '强打', short: '伤害 ×1.5',
    desc: '出手伤害 ×1.5：六族里一拳最疼，但没有任何防御或续航效果。' },
  beast:  { key: 'first',  label: '先制', short: '先出手',
    desc: '先出手；若先手直接把对方击破，对方这一场没有机会反击。双方都先制则同时出手。' },
  elf:    { key: 'heal',   label: '回复', short: '胜则回血',
    desc: '把对方打死时回血：作为攻方打赢 → 生命直接回满；作为守方守住 → 回复 50% 生命。' },
  slime:  { key: 'sticky', label: '黏体', short: '受伤 −25%',
    desc: '受到的伤害全部 −25%（标准攻击、卷轴、装备反弹都吃），血厚又抗揍。' },
  human:  { key: 'chain',  label: '连锁', short: '合兵守土',
    desc: '守土时，整条人族连锁的守军合兵迎战：攻击与生命相加（只对被挑战的那一块生效，最多 4 块）。' },
  undead: { key: 'revive', label: '复生', short: '倒下复活一次',
    desc: '战斗中首次被击破时，以 35% 生命复活一次（每场战斗只触发一次）。' }
};
function traitOf(race) { return RACE_TRAIT[race] || RACE_TRAIT.dragon; }
function traitLabel(race) { return traitOf(race).label; }


const TERRAINS = {
  lava:   { key: 'lava',   label: '熔岩', race: 'dragon', color: '#d2593a', mark: '▲' },
  town:   { key: 'town',   label: '城镇', race: 'human',  color: '#e0b45c', mark: '⌂' },
  forest: { key: 'forest', label: '森林', race: 'beast',  color: '#a6b45c', mark: '♣' },
  marsh:  { key: 'marsh',  label: '湿地', race: 'slime',  color: '#58a894', mark: '≈' },
  glade:  { key: 'glade',  label: '花原', race: 'elf',    color: '#6fa8d8', mark: '✿' },
  tomb:   { key: 'tomb',   label: '墓园', race: 'undead', color: '#9a86c6', mark: '☾' }
};
const TERRAIN_HP_RATE = 0.15;    // 地形共鸣：战斗缓冲 +15% 生命
const TERRAIN_TOLL_RATE = 0.15;  // 同族地形上的领地：过路费 +15%

const RACE_ICONS = Object.fromEntries(Object.keys(RACES).map(k=>[k,RACES[k].label.slice(0,1)]));

/* ── 棋盘 ─────────────────────────────────────────────
   9 列 × 5 行的横向棋盘，和《大富翁》一样铺满宽屏：
   外圈 24 格走一圈，中间是信息区（骰子/按钮）。
   - 星辉环道：24 格单环
   - 双生回廊：24 格 + 中间一层 7 格捷径 = 31 格
   ─────────────────────────────────────────────────── */

const RING_9x5 = [
  [1, 1], [1, 2], [1, 3], [1, 4], [1, 5], [1, 6], [1, 7], [1, 8], [1, 9],
  [2, 9], [3, 9], [4, 9],
  [5, 9], [5, 8], [5, 7], [5, 6], [5, 5], [5, 4], [5, 3], [5, 2], [5, 1],
  [4, 1], [3, 1], [2, 1]
];

const SHORTCUT_9x5 = [
  [3, 8], [3, 7], [3, 6], [3, 5], [3, 4], [3, 3], [3, 2]
];

const MAP_SINGLE = {
  id: 'single',
  name: '星辉环道',
  desc: '24 格单环 · 一圈到底，节奏快',
  coords: RING_9x5.slice(),
  nodes: [
    { kind: 'castle', name: '启程之门' },
    { kind: 'land', name: '晨曦营地', tier: 1, terrain: 'glade' },
    { kind: 'land', name: '苔径小站', tier: 1, terrain: 'marsh' },
    { kind: 'land', name: '石桥驿站', tier: 1, terrain: 'town' },
    { kind: 'land', name: '林间空地', tier: 1, terrain: 'forest' },
    { kind: 'spring', name: '魔力泉' },
    { kind: 'sprint', name: '连珠符阵' },
    { kind: 'land', name: '幽潭渡口', tier: 2, terrain: 'marsh' },
    { kind: 'land', name: '观星台', tier: 2, terrain: 'town' },
    { kind: 'land', name: '古木伐木场', tier: 2, terrain: 'forest' },
    { kind: 'land', name: '云脊栈道', tier: 2, terrain: 'glade' },
    { kind: 'vault', name: '秘藏宝库' },
    { kind: 'land', name: '龙骨断崖', tier: 3, terrain: 'lava' },
    { kind: 'proof', name: '法力之证 · 断崖' },
    { kind: 'land', name: '沉眠王座', tier: 3, terrain: 'tomb' },
    { kind: 'land', name: '雷鸣之巅', tier: 3, terrain: 'lava' },
    { kind: 'chapel', name: '圣堂' },
    { kind: 'land', name: '赤烬荒原', tier: 2, terrain: 'lava' },
    { kind: 'proof', name: '法力之证 · 荒原' },
    { kind: 'tax', name: '贡金哨卡' },
    { kind: 'land', name: '岩心洞窟', tier: 2, terrain: 'tomb' },
    { kind: 'land', name: '浮空遗迹', tier: 2, terrain: 'tomb' },
    { kind: 'wager', name: '风险押注' },
    { kind: 'stair', name: '叠响圣坛' }
  ]
};

const MAP_BRANCH = {
  id: 'branch',
  name: '双生回廊',
  desc: '31 格多线 · 右中岔口可选：绕外环（有法力之证和圣堂）或抄捷径（快但空手）',
  coords: RING_9x5.concat(SHORTCUT_9x5),
  nodes: [
    { kind: 'castle', name: '启程之门' },
    { kind: 'land', name: '晨曦营地', tier: 1, terrain: 'glade' },
    { kind: 'land', name: '苔径小站', tier: 1, terrain: 'marsh' },
    { kind: 'land', name: '石桥驿站', tier: 1, terrain: 'town' },
    { kind: 'land', name: '林间空地', tier: 1, terrain: 'forest' },
    { kind: 'spring', name: '魔力泉' },
    { kind: 'sprint', name: '连珠符阵' },
    { kind: 'land', name: '幽潭渡口', tier: 2, terrain: 'marsh' },
    { kind: 'land', name: '观星台', tier: 2, terrain: 'town' },
    { kind: 'land', name: '古木伐木场', tier: 2, terrain: 'forest' },
    { kind: 'land', name: '云脊栈道', tier: 2, terrain: 'glade' },
    { kind: 'vault', name: '秘藏宝库' },
    { kind: 'land', name: '龙骨断崖', tier: 3, terrain: 'lava' },
    { kind: 'proof', name: '法力之证 · 断崖' },
    { kind: 'land', name: '沉眠王座', tier: 3, terrain: 'tomb' },
    { kind: 'land', name: '雷鸣之巅', tier: 3, terrain: 'lava' },
    { kind: 'chapel', name: '圣堂' },
    { kind: 'land', name: '赤烬荒原', tier: 2, terrain: 'lava' },
    { kind: 'proof', name: '法力之证 · 荒原' },
    { kind: 'tax', name: '贡金哨卡' },
    { kind: 'land', name: '岩心洞窟', tier: 2, terrain: 'tomb' },
    { kind: 'land', name: '浮空遗迹', tier: 2, terrain: 'tomb' },
    { kind: 'wager', name: '风险押注' },
    { kind: 'stair', name: '叠响圣坛' },
    { kind: 'land', name: '苔桥捷径', tier: 1, shortcut: true, terrain: 'marsh' },
    { kind: 'land', name: '溪涧石阶', tier: 1, shortcut: true, terrain: 'marsh' },
    { kind: 'land', name: '岔道口', tier: 1, shortcut: true, terrain: 'town' },
    { kind: 'land', name: '枯井道', tier: 1, shortcut: true, terrain: 'tomb' },
    { kind: 'land', name: '回声廊', tier: 1, shortcut: true, terrain: 'tomb' },
    { kind: 'land', name: '断壁小道', tier: 1, shortcut: true, terrain: 'lava' },
    { kind: 'land', name: '落石坡', tier: 1, shortcut: true, terrain: 'lava' }
  ]
};

function buildNexts(map) {
  const n = map.nodes.length;
  const nexts = map.nodes.map((_, i) => [(i + 1) % n]);
  if (map.id === 'branch') {
    // 外环最后一格必须回到城堡 0
    nexts[23] = [0];
    // 10 = (3,9)，外环继续去 11；捷径从 24 开始
    nexts[10] = [11, 24];
    for (let i = 24; i < 30; i++) nexts[i] = [i + 1];
    nexts[30] = [22];   // 捷径汇入 (3,1)
  }
  return nexts;
}

const MAPS = { single: MAP_SINGLE, branch: MAP_BRANCH };


function tileIconSvg(t, cls) {return '<span class="tile-icon '+cls+'" aria-hidden="true">'+(t.i+1)+'</span>';}

/* 召唤兽：复用「勇者的数学旅程」的角色，每族 3 阶（战斗节奏撑不到 4 阶） */
const CREATURES = [
  { id: 'd1', name: '幼龙',     race: 'dragon', chain: 'dragon', stage: 1, cost: 85,  st: 28, hp: 34,  sheet: 'p-dragon-young' },
  { id: 'd2', name: '火龙',     race: 'dragon', chain: 'dragon', stage: 2, cost: 135, st: 40, hp: 48,  sheet: 'p-dragon-fire' },
  { id: 'd3', name: '巨龙',     race: 'dragon', chain: 'dragon', stage: 3, cost: 195, st: 56, hp: 74,  sheet: 'p-dragon-elder' },

  { id: 'h1', name: '学徒',     race: 'human', chain: 'human', stage: 1, cost: 50,  st: 21, hp: 30,  sheet: 'p-apprentice' },
  { id: 'h2', name: '剑士',     race: 'human', chain: 'human', stage: 2, cost: 100, st: 34, hp: 42,  sheet: 'p-swordsman' },
  { id: 'h3', name: '国王',     race: 'human', chain: 'human', stage: 3, cost: 185, st: 46, hp: 70,  sheet: 'p-king' },

  { id: 'b1', name: '流浪猫',   race: 'beast', chain: 'beast', stage: 1, cost: 45,  st: 25, hp: 27,  sheet: 'p-cat-stray' },
  { id: 'b2', name: '灵猫',     race: 'beast', chain: 'beast', stage: 2, cost: 95,  st: 35, hp: 40,  sheet: 'p-cat-spirit' },
  { id: 'b3', name: '九尾狐',   race: 'beast', chain: 'beast', stage: 3, cost: 190, st: 50, hp: 64,  sheet: 'p-cat-nine' },

  { id: 's1', name: '小史莱姆', race: 'slime', chain: 'slime', stage: 1, cost: 40,  st: 17, hp: 44,  sheet: 'p-slime' },
  { id: 's2', name: '毒液史莱姆', race: 'slime', chain: 'slime', stage: 2, cost: 90, st: 26, hp: 58,  sheet: 'p-slime-poison' },
  { id: 's3', name: '史莱姆之王', race: 'slime', chain: 'slime', stage: 3, cost: 180, st: 38, hp: 84,  sheet: 'p-slime-king' },

  { id: 'e1', name: '小精灵',   race: 'elf',   chain: 'elf',   stage: 1, cost: 45,  st: 19, hp: 32,  sheet: 'p-fairy' },
  { id: 'e2', name: '治愈精灵', race: 'elf',   chain: 'elf',   stage: 2, cost: 88,  st: 25, hp: 54,  sheet: 'p-fairy-heal' },
  { id: 'e3', name: '生命精灵', race: 'elf',   chain: 'elf',   stage: 3, cost: 178, st: 36, hp: 80,  sheet: 'p-fairy-life' },

  { id: 'u1', name: '骷髅兵',   race: 'undead', chain: 'undead', stage: 1, cost: 50, st: 29, hp: 29,  sheet: 'p-skeleton' },
  { id: 'u2', name: '死灵法师', race: 'undead', chain: 'undead', stage: 2, cost: 110, st: 37, hp: 50,  sheet: 'p-necromancer' },
  { id: 'u3', name: '亡灵龙王', race: 'undead', chain: 'undead', stage: 3, cost: 200, st: 54, hp: 72,  sheet: 'p-bonedragon' }
];

const RARITY_BY_STAGE = { 1: 'ordinary', 2: 'advanced', 3: 'legendary' };
const RARITY_LABEL = { ordinary: '普通', advanced: '进阶', rare: '稀有', legendary: '传说' };

function cardBySheet(sheet) { return CREATURES.find((c) => c.sheet === sheet) || null; }
function chainNext(card) { return CREATURES.find((c) => c.chain === card.chain && c.stage === card.stage + 1) || null; }



const ITEM_TYPE_LABEL = { weapon: '武器', armor: '防具', tool: '道具', scroll: '卷轴' };
/* hint = 点开说明卡时那句「克什么 / 怕什么」，让老师不用记克制环也能看懂该挑哪件 */
const ITEMS = [
  { id: 'i1', name: '焰舌剑',   type: 'weapon', desc: '攻击 +20', st: 20,
    hint: '最稳的加成，没有副作用；但打不穿厚甲，也拿反弹盾没办法。' },
  { id: 'i5', name: '巨力护腕', type: 'weapon', desc: '攻击 +34', st: 34,
    hint: '堆攻击的主力，撞上刺盾会被反弹掉一半伤害。' },
  { id: 'i7', name: '钻枪',     type: 'weapon', desc: '攻击 +20 且贯通（破缓冲与装备血）', st: 20, pierce: true,
    hint: '专破「堆血」：跳过地形缓冲和装备血，直接扣本体。' },
  { id: 'i2', name: '荆棘盾',   type: 'armor',  desc: '生命 +25', hp: 25,
    hint: '便宜的生命加成，扛不住贯通。' },
  { id: 'i8', name: '龙鳞甲',   type: 'armor',  desc: '生命 +40（厚本体，克卷轴）', hp: 40,
    hint: '最厚的本体，专门吃卷轴的固定伤害。' },
  { id: 'i6', name: '刺盾',     type: 'armor',  desc: '反弹 50% 受到的伤害', reflect: 0.5,
    hint: '专克堆攻击：反弹一半伤害；卷轴可以绕过反弹。' },
  { id: 'i3', name: '疾风符',   type: 'tool',   desc: '获得先制', first: true,
    hint: '抢得先手——对方没倒下才轮到他反击。' },
  { id: 'i4', name: '星辉披风', type: 'tool',   desc: '生命 +15 且获得先制', hp: 15, first: true,
    hint: '小血 + 先制，攻守都能用一点，属于万金油。' },
  { id: 'i9', name: '气化药剂', type: 'tool',   desc: '无效化对方标准攻击，但自己攻击也归 0（纯保命，怕卷轴）', nullify: true,
    hint: '纯保命：对方的普通攻击归 0，但你也打不出伤害；怕卷轴。' },
  { id: 'i10', name: '火花卷轴', type: 'scroll', desc: '固定伤害 30，无视反弹/无效/地形缓冲', scroll: 30,
    hint: '无视地形缓冲 / 装备血 / 反弹 / 无效化，直接扣本体。' },
  { id: 'i11', name: '烈焰卷轴', type: 'scroll', desc: '固定伤害 45，无视反弹/无效/地形缓冲', scroll: 45,
    hint: '卷轴加强版：45 点固定伤害，堆血也扛不了几发。' }
];

const BASE_VALUE = { 1: 120, 2: 160, 3: 200 };
const LEVEL_MULT = [1, 1.7, 2.6];                // 召唤兽 1→3 阶
const TOLL_RATE = [0.2, 0.35, 0.5];
const CHAIN_MULT = [1, 1.2, 1.5, 1.8];
/* 品阶：普通地 / 优良地 / 珍稀地。越好的地，守卫越硬、越难抢 */
const TIER_LABEL = ['', '普通', '优良', '珍稀'];

const TIER_GUARD = { 1: 1, 2: 1, 3: 1 };
const RACE_COUNTER_WIN = 1.3;
const RACE_COUNTER_LOSE = 0.8;
const CORRECT_BONUS = 30;                        // 先祖回响：每答对一题额外获得的魔力（原本 120，会让现金永不紧张）
const TAX_AMOUNT = 200;
const PROOFS_NEEDED = 2;      // 回城胜利需要集齐的法力之证
/* 2026-11-30 老师口径：
   - 圣堂不再给圣徽，改为「任选一件装备」（圣徽从总魔力里彻底移除）；
   - 城堡不再白给周回魔力，改为花 100 魔力买一件装备或一张咒术；
   - 法证集齐后再落到法证，改为「任选一张咒术」（每处法证本局限 1 次，防传送门刷咒术）；
   - 删掉一处法证，换成风险押注格（57 / 75 / 100 三档）。 */
const CASTLE_SHOP_COST = 100;                   // 城堡商店：装备 / 咒术单价
const WAGER_STAKES = [57, 75, 100];             // 风险押注三档（答对净赚、答错照赔）
const FOG_MANA_REWARD = 40;                     // 净化一张迷雾卡的奖励魔力
/* 两座答题塔都能大幅加魔力，所以数值比大富翁原版（360 / 320）压低一档：
   连珠符阵三题全对共 +210，叠响圣坛登顶 +240（有「继续翻倍」的赌，所以天花板更高） */
const SPRINT_REWARDS = [60, 100, 160];           // 连珠符阵：三题全对的递增奖励（2026-11-27 调高，全对共 320）
const STAIR_POTS = [100, 200, 400];              // 叠响圣坛：收手时的三档奖励（每层翻倍，登顶 400）
const START_CASH = 500;
const MAX_HAND = 5;
const MAX_ITEMS = 3;
const MAX_SPELLS = 3;

const STORAGE_KEYS = {
  config: 'rc-demo.summoner.config.v1',
  profile: 'rc-demo.summoner.profile.v1',
  bank: 'rc-demo.summoner.bank.v1',
  bankId: 'rc-demo.summoner.bankid.v1',
  customBank: 'rc-demo.summoner.custombank.v1',
  save: 'rc-demo.summoner.save.v1'
};

const DEFAULT_CONFIG = {
  mapId: 'single',
  humanCount: 1,
  humanNames: ['玩家1'],
  humanTimes: [60],
  enemyCount: 1,
  target: 800,
  maxTurns: 90,
  quizSeconds: 60,
  aiDifficulty: 'normal',
  showExplain: true,
  sound: false,
  volume: 1,          /* 0 静音 / 1 极低（默认）/ 2 低 / 3 中 —— 见 VOLUME_STEPS */
  studentName: '你',
  cloudUrl: ''
};

/* 同屏多人：真人玩家最多 4 名，加上电脑对手总人数不超过 4。
   每名真人各有自己的颜色、棋子和每题限时（对齐大富翁的「每人可单独设置答题时间」）。 */
const MAX_HUMANS = 4;
const MAX_PLAYERS_TOTAL = 4;
const QUIZ_MIN_SECONDS = 30;
const QUIZ_MAX_SECONDS = 180;
const QUIZ_STEP_SECONDS = 30;   /* 答题时间按 30 秒一格：点一下「＋30 秒」就累加 */
const HUMAN_COLORS = ['#6fd36f', '#f2a33c', '#58c7d6', '#d76fa8'];
const HUMAN_TOKENS = ['hero', 'hero-2', 'hero-3', 'hero-4'];

/* 答题时间统一落在 30 秒的格子上（30 / 60 / 90 / 120 / 150 / 180） */
function snapQuizSeconds(value, fallback) {
  const raw = Number(value);
  const base = Number.isFinite(raw) && raw > 0 ? raw : (Number(fallback) || 60);
  const snapped = Math.round(base / QUIZ_STEP_SECONDS) * QUIZ_STEP_SECONDS;
  return Math.max(QUIZ_MIN_SECONDS, Math.min(QUIZ_MAX_SECONDS, snapped));
}

/* 30 → 「30 秒」，90 → 「1 分 30 秒」，数字给老师看更直观 */
function quizTimeLabel(seconds) {
  const total = Math.max(0, Math.round(Number(seconds) || 0));
  const m = Math.floor(total / 60);
  const r = total % 60;
  if (!m) return r + ' 秒';
  return r ? m + ' 分 ' + r + ' 秒' : m + ' 分';
}

const DEFAULT_DECK = ['h1', 'h2', 's1', 's2', 'b1'];   // 人形链（学徒→剑士）+ 史莱姆链（小史莱姆→毒液）+ 兽

const SPELLS = [
  { id: 'gust', name: '疾风咒', icon: '≫', desc: '下一次掷骰自己指定点数（1–6）', target: 'self' },
  { id: 'gate', name: '传送门', icon: '◎', desc: '移动到任意一格并结算落点，跳过掷骰', target: 'tile' },
  { id: 'drain', name: '魔力虹吸', icon: '◍', desc: '从一名对手夺取 120 魔力', target: 'opponent' },
  { id: 'seal', name: '封印符', icon: '⊘', desc: '一处敌方领地 1 轮内不收过路费', target: 'enemyTile' },
  { id: 'insight', name: '启示', icon: '✧', desc: '答题时指定一个选项，验证它是否正确', target: 'quiz' },
  { id: 'ward', name: '荆棘结界', icon: '❈', desc: '下一次过路费减半', target: 'self' },
  { id: 'quake', name: '裂地术', icon: '✷', desc: '一处敌地守卫 -28 生命', target: 'enemyTile' }
];



function aiProfileOf(p) {
  if (!p || !p.ai) return AI_PROFILES.balanced;
  return AI_PROFILES[p.persona] || AI_PROFILES[AI_ORDER[(p.aiIndex || 0) % AI_ORDER.length]] || AI_PROFILES.balanced;
}

/* 守方选装备：已经看到攻方的生物+装备，目标是「不被击破」。
   能裸装守住就大概率省装备；守不住才花装备；实在守不住就求同归于尽（地荒废也不让攻方拿走）。 */
function aiChooseDefItem(defPlayer, card, tile, atkItem) {
  const items = (defPlayer && Array.isArray(defPlayer.items)) ? defPlayer.items : [];
  const scored = [null].concat(items).map((it) => {
    const r = computeBattle(card, tile, atkItem, it, false);
    const score = (r.winner === 'defender' ? 1000 : r.winner === 'draw' ? 400 : 0) + Math.max(0, r.dHp);
    return { it, score, win: r.winner === 'defender' };
  });
  scored.sort((a, b) => b.score - a.score);
  const bare = scored.find((s) => s.it === null);
  if (bare && bare.win && Math.random() < 0.72) return null;      // 裸装能守，省装备
  const top = scored[0];
  if (top.it) {
    const prof = aiProfileOf(defPlayer);
    const spend = 0.62 + (prof.aggression || 0.5) * 0.28;          // 激进更舍得花装备
    if (Math.random() > spend && bare && bare.score >= 400) return null;
  }
  return top.it;
}

/* 攻方选装备：看不到守方装备，按「守方裸装」和「守方可能堆血」两种假设挑稳健的。 */
function aiChooseAtkItem(atkPlayer, card, tile) {
  const items = (atkPlayer && Array.isArray(atkPlayer.items)) ? atkPlayer.items : [];
  const fakeArmor = { id: 'fake', name: '假想厚甲', hp: 25 };
  let best = null, bestScore = -1;
  [null].concat(items).forEach((it) => {
    const r0 = computeBattle(card, tile, it, null, false);
    const r1 = computeBattle(card, tile, it, fakeArmor, false);
    const s = (r0.winner === 'attacker' ? 2 : 0) + (r1.winner === 'attacker' ? 1 : 0);
    if (s > bestScore) { bestScore = s; best = it; }
  });
  const bare = computeBattle(card, tile, null, null, false);
  if (bare.winner === 'attacker' && Math.random() < 0.6) return null;   // 裸装稳破，省装备
  if (best && Math.random() < 0.82) return best;
  return null;
}

/* 给玩家看的对手风格提示（读心理用） */
function itemStyleHint(p) {
  const prof = aiProfileOf(p);
  const aggr = typeof prof.aggression === 'number' ? prof.aggression : 0.6;
  const name = prof.name || (p && p.name) || '对手';
  if (aggr >= 0.75) return name + ' 性格激进，爱堆攻击抢攻（小心它的武器）';
  if (aggr <= 0.55) return name + ' 性格保守，爱留厚甲/反弹盾守地';
  return name + ' 性格均衡，攻防装备都会用';
}

const AI_DIFFICULTY = {
  /* 65% 基准：标准 65% / 轻松 55% / 困难 78%（以前是 80/62/93，等于「走过去就占」） */
  easy: { skill: 0.85, aggression: -0.18, label: '轻松' },
  normal: { skill: 1, aggression: 0, label: '标准' },
  hard: { skill: 1.2, aggression: 0.14, label: '困难' }
};

const AI_PROFILES = {
  aggressive: { id: 'aggressive', name: '赤烬', title: '炎之召唤师', color: '#d96a5f', aggression: 0.85, upgrade: 0.42 },
  defensive: { id: 'defensive', name: '青澜', title: '潮之召唤师', color: '#6fa8d8', aggression: 0.48, upgrade: 0.7 },
  balanced: { id: 'balanced', name: '紫电', title: '雷之召唤师', color: '#9b83c4', aggression: 0.65, upgrade: 0.55 }
};

const AI_ORDER = ['aggressive', 'defensive', 'balanced'];

/* 不同对手数量下的推荐目标魔力（1=单人练习，2=标准，3=四人混战） */
/* 2026-11-30 老师口径：一局 10–15 分钟（按每题最多 1.5 分钟估）。
   总魔力大约每名玩家每回合涨 50–60，所以目标压到 600–800；
   人越多每人分到的回合越少，目标随之下调，保证同样的墙钟时长。 */
const TARGET_BY_ENEMIES = { 1: 800, 2: 700, 3: 600 };
const MAX_ENEMIES = 3;

/* ── 状态 ───────────────────────────────────────────── */

const state = {
  players: [],
  tiles: [],
  map: null,
  nexts: [],
  current: 0,
  viewerId: 0,
  round: 1,
  turn: 0,
  phase: 'wait',
  busy: false,
  gameOver: false,
  winner: null,
  dice: 1,
  usedQ: new Set(),
  uid: 0,
  started: false,
  startedAt: 0,
  audio: false,
  log: [],
  config: { ...DEFAULT_CONFIG },
  profile: emptyProfile(),
  questions: (window.SUMMONER_QUESTIONS || []).slice(),
  bankName: '内置题库',
  bankId: '',
  customBank: null,
  /* 按学情（BKT）出题：enabled 时真人的题从题库服务来，AI 仍用题包 */
  bkt: { enabled: false, players: {}, warned: false },
  stats: { startAt: 0, attempts: [], spellsCast: 0 },
  targeting: null,
  rollBonus: 0,
  curseTurn: -1,
  reviewTurn: -1,
  /* 起始卡组：每名真人一套（deckChoices[0] 永远有值）。
     同屏多人时各自选自己的 5 张，单人时就只有玩家1 那一份。 */
  deckChoices: [DEFAULT_DECK.slice()],
  deckSeat: 0,
  humanSeats: [],
  resumeData: null,
  pendingStart: false
};

let quizState = null;
let choiceState = null;
let battleState = null;
/* 卡片详情弹窗里当前展示的那张手牌（用来判断能不能弃、弃哪张） */
let cardInfoCard = null;
let audioCtx = null;

const $ = (sel) => document.querySelector(sel);
const $$ = (sel) => Array.from(document.querySelectorAll(sel));
const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
const rand = (n) => Math.floor(Math.random() * n);
const cur = () => state.players[state.current];
/* human() = 界面正在展示的那名真人。单人时就是玩家1；同屏多人时，
   轮到谁行动，界面就切到谁（AI 行动期间保持上一次真人的视角）。 */
const human = () => state.players[state.viewerId] || state.players.find((p) => !p.ai) || state.players[0];
/* actor() = 真正在操作的那名玩家（答题/施法/放咒术时永远是当前回合的人） */
const actor = () => { const p = cur(); return p && !p.ai ? p : human(); };

/* ── 本地存储 / 档案 ─────────────────────────────────── */

function loadJSON(key, fallback) {
  try {
    const raw = sessionStorage.getItem(key);
    return raw ? JSON.parse(raw) : fallback;
  } catch (e) {
    return fallback;
  }
}

function saveJSON(key, value) {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch (e) {
    console.warn('[summoner] 写入本地存储失败', e);
  }
}

function emptyProfile() {
  return {
    correctTotal: 0,
    wrongBook: [],
    games: 0,
    wins: 0
  };
}

function normalizeProfile(raw) {
  const base = emptyProfile();
  if (!raw || typeof raw !== 'object') return base;
  base.games = Number(raw.games) || 0;
  base.wins = Number(raw.wins) || 0;
  base.correctTotal = Math.max(0, Number(raw.correctTotal) || 0);
  if (!raw.correctTotal && raw.proficiency) {
    // 兼容旧档案：把五属性熟练度加总成总题数
    base.correctTotal = Object.keys(raw.proficiency).reduce((sum, k) => sum + (Number(raw.proficiency[k]) || 0), 0);
  }
  if (Array.isArray(raw.wrongBook)) {
    base.wrongBook = raw.wrongBook
      .filter((e) => e && e.qid && e.q)
      .map((e) => ({
        qid: String(e.qid),
        diff: Number(e.diff) || Number(e.q.diff) || 2,
        dueAt: Number(e.dueAt) || Date.now(),
        step: Number(e.step) || 0,
        lapses: Number(e.lapses) || 0,
        q: e.q
      }));
  }
  return base;
}

function saveProfile() {
  saveJSON(STORAGE_KEYS.profile, state.profile);
  updateDueBadge();
}


/* 学识等级已移除：每局从头开始，召唤费就是卡面价格 */
function effectiveCost(card) {
  return card.cost;
}

/* 间隔复习已移除，保留空实现避免调用点报错 */
function updateDueBadge() {
  const badge = $('#dueBadge');
  if (badge) badge.hidden = true;
}
const _unusedDueBadge = function () {
  const n = 0;
  const badge = $('#dueBadge');
  if (!badge) return;
  badge.hidden = n === 0;
  badge.textContent = '';
}

/* ============================================================
   初始化
   ============================================================ */

function init() {
  state.config = { ...DEFAULT_CONFIG, ...loadJSON(STORAGE_KEYS.config, {}) };
  if ([600, 700, 800, 1000, 1200].indexOf(Number(state.config.target)) < 0) state.config.target = DEFAULT_CONFIG.target;
  state.profile = normalizeProfile(loadJSON(STORAGE_KEYS.profile, null));
  initBankSelection();
  state.audio = state.config.sound !== false;
  updateSoundBtn();

  /* 学生版：默认把第一名真人写成学生自己的名字（老师端不动） */
  state.studentMode = isStudentMode();
  if (state.studentMode && studentName()) {
    const names = Array.isArray(state.config.humanNames) ? state.config.humanNames.slice() : [];
    if (!names[0] || names[0] === '玩家1') names[0] = studentName();
    state.config.humanNames = names;
  }

  initDeckChoices();

  applyMap(state.config.mapId || 'single');
  state.players = previewPlayers();
  bindEvents();
  renderAll();
  updateDueBadge();

  if (state.studentMode) {
    /* 上一位同学选的题包不能留给下一位：先把这位同学自己那份套回去 */
    adoptStudentBank();
    if (!studentBankId() || !guideSeen()) {
      openStudentGuide();
      return;
    }
    enterAfterGate(loadJSON(STORAGE_KEYS.save, null));
    return;
  }

  const save = loadJSON(STORAGE_KEYS.save, null);
  if (isValidSave(save)) showResume(save);
  else {
    state.pendingStart = true;
    $('#helpDialog').showModal();
  }
}

/* 「继续上局」弹窗：学生版会额外提醒「这可能不是你的进度」 */
function showResume(save) {
  state.resumeData = save;
  const players = (save.players || []).filter((p) => !p.ai).map((p) => p.name).join('、');
  const head = '第 ' + save.round + ' 轮 · ' + save.turn + ' 回合 · ' +
    (save.players[0] ? save.players[0].cash + ' 可用魔力' : '');
  if (state.studentMode) {
    $('#resumeCopy').textContent = head + '。\n上一局的玩家：' + (players || '—') +
      '。如果这不是你的进度，点「新开一局」，别接着别人的局打。';
  } else {
    $('#resumeCopy').textContent = head + '。继续会从这一回合开始；新开一局会覆盖该进度。';
  }
  $('#resumeDialog').showModal();
}

/* 引导/开场之后：有存档就问继续，没有就进准备页 */
function enterAfterGate(save) {
  if (isValidSave(save)) showResume(save);
  else {
    state.pendingStart = true;
    openPrep();
  }
}

function applyMap(mapId) {
  const map = MAPS[mapId] || MAP_SINGLE;
  state.map = map;
  state.nexts = buildNexts(map);
  state.tiles = map.nodes.map((def, i) => ({
    ...def,
    i,
    owner: null,
    level: 1,
    creature: null,
    sealedUntil: 0
  }));
}

const MOB_TOKENS = ['mob-guardian', 'mob-slime', 'mob-bat', 'mob-soul', 'mob-werewolf', 'mob-griffin'];

function pickMobs(n) {
  const pool = MOB_TOKENS.slice();
  const out = [];
  for (let i = 0; i < n && pool.length; i++) out.push(pool.splice(rand(pool.length), 1)[0]);
  return out;
}

/* 同屏多人：先排 N 名真人（0 号永远是你/玩家1），后面接 M 台电脑。 */
function normalizeHumanSeats(count, names, times) {
  const n = Math.max(1, Math.min(MAX_HUMANS, Number(count) || 1));
  const list = [];
  for (let i = 0; i < n; i += 1) {
    const name = ((names && names[i]) || '').replace(/[<>&"']/g, '').trim().slice(0, 8) || ('玩家' + (i + 1));
    const seconds = snapQuizSeconds(times && times[i], state.config.quizSeconds || 60);
    list.push({ name, seconds });
  }
  return list;
}

function buildRoster(humans, enemies, mobs) {
  const list = [];
  const seats = normalizeHumanSeats(humans.length, humans.map((h) => h.name), humans.map((h) => h.seconds));
  seats.forEach((seat, i) => {
    list.push(createPlayer(i, seat.name, '见习召唤师', HUMAN_COLORS[i], false, seatDeckAt(i), HUMAN_TOKENS[i], seat.seconds));
  });
  const aiCount = Math.max(0, Math.min(MAX_ENEMIES, Number(enemies) || 0));
  for (let i = 0; i < aiCount; i += 1) {
    const prof = AI_PROFILES[AI_ORDER[i]] || AI_PROFILES.balanced;
    list.push(createPlayer(list.length, prof.name, prof.title, prof.color, true, aiDeck(prof.id), mobs[i], state.config.quizSeconds, prof.id, i));
  }
  return list;
}

function previewPlayers() {
  const humans = normalizeHumanSeats(state.config.humanCount, state.config.humanNames, state.config.humanTimes);
  const enemies = Math.max(0, Math.min(MAX_ENEMIES, Number(state.config.enemyCount) || 0));
  return buildRoster(humans, enemies, pickMobs(enemies));
}

function createPlayer(id, name, title, color, ai, deckIds, tokenImg, quizSeconds, persona, aiIndex) {
  return {
    id,
    name,
    title,
    ai,
    color,
    quizSeconds: snapQuizSeconds(quizSeconds, state.config.quizSeconds || 60),
    persona: persona || '',
    aiIndex: aiIndex || 0,
    tokenImg: tokenImg || (ai ? MOB_TOKENS[rand(MOB_TOKENS.length)] : 'hero'),
    cash: START_CASH,
    pos: 0,
    hand: [],
    curses: [],
    spells: [],
    items: [],
    ready: false,
    proofs: 0,
    correct: 0,
    deckIds: deckIds.slice(),
    deck: buildDeck(deckIds),
    ward: false
  };
}

/* 牌库 = 选中 5 张卡覆盖到的种族里的全部召唤兽，每种 3 张（2026-11-30 老师口径）。
   选 3 个族 → 3 族 × 3 阶 = 9 种 × 3 张 = 27 张；选 4–5 个族按实际覆盖到的族算（36 / 45 张）。
   开局 dealStartingHand 会把选中的 5 张各拿 1 张进手牌，剩下的副本留给后续随机抽。 */
function deckPoolOf(ids) {
  const races = [];
  (ids || []).forEach((id) => {
    const c = CREATURES.find((x) => x.id === id);
    if (c && c.stage <= DECK_MAX_STAGE && races.indexOf(c.race) < 0) races.push(c.race);
  });
  const cards = CREATURES.filter((c) => c.stage <= DECK_MAX_STAGE && races.indexOf(c.race) >= 0);
  return { races, kinds: cards.length, total: cards.length * 3, afterDeal: Math.max(0, cards.length * 3 - 5) };
}

function buildDeck(ids) {
  let picks = (ids || []).map((id) => CREATURES.find((c) => c.id === id))
    .filter((c) => c && c.stage <= DECK_MAX_STAGE);
  if (!picks.length) picks = DEFAULT_DECK.map((id) => CREATURES.find((c) => c.id === id)).filter(Boolean);
  const races = picks.map((c) => c.race).filter((r, i, arr) => arr.indexOf(r) === i);
  const pool = CREATURES.filter((c) => c.stage <= DECK_MAX_STAGE && races.indexOf(c.race) >= 0);
  const list = [];
  for (let copy = 0; copy < 3; copy++) pool.forEach((c) => list.push({ ...c }));
  for (let i = list.length - 1; i > 0; i--) {
    const j = rand(i + 1);
    [list[i], list[j]] = [list[j], list[i]];
  }
  return list;
}

/* 开局手牌 = 准备页选的那 5 张，各 1 张（2026-11-30 老师口径）。
   以前开局是从 15 张牌库（5 张 × 3 份）里随机抽 4 张、首回合再抽 1 张，
   结果选好的 5 张不一定都在手上，还可能一手三张同卡。
   现在先把选的 5 张发到手里，牌库剩「这些种族里的全部召唤兽，每种 3 张」再扣掉发出去的 5 张，
   之后每回合照常随机抽——抽到的仍然只在选中的种族里（见 buildDeck / deckPoolOf）。 */
function dealStartingHand(player) {
  if (!player.deck || !player.deck.length) player.deck = buildDeck(player.deckIds || DEFAULT_DECK);
  const picks = (player.deckIds || []).map((id) => CREATURES.find((c) => c.id === id)).filter(Boolean);
  if (picks.length !== 5) return false;
  player.hand = picks.map((c) => ({ ...c, uid: 'u' + (++state.uid) }));
  /* 从牌库里各扣掉被发到手的那 1 张，剩下的副本留给后续抽 */
  player.deck = player.deck.filter((card) => {
    const i = picks.findIndex((c) => c.id === card.id);
    if (i < 0) return true;
    picks.splice(i, 1);
    return false;
  });
  /* 手牌已经 5 张满槽：首个回合不再抽牌，也不用弹「手牌已满」的提示 */
  player.skipFirstDraw = true;
  return true;
}

function aiDeck(profile) {
  /* 和玩家同一套约束：5 张、至少 3 个种族、同族最多 2 张；且都带同族进阶链 */
  const decks = {
    aggressive: ['d1', 'd2', 'b1', 'u1', 'u2'],   // 龙链 · 兽 · 亡灵链
    defensive: ['e1', 'e2', 's1', 's2', 'h1'],    // 精灵链 · 史莱姆链 · 人形
    balanced: ['b1', 'b2', 'h1', 'u1', 's1']      // 兽链 · 人形 · 亡灵 · 史莱姆
  };
  return (decks[profile] || decks.balanced).slice();
}

function drawCard(player, silent) {
  const total = player.hand.length + (player.curses ? player.curses.length : 0);
  if (total >= MAX_HAND) return null;
  if (!player.deck || !player.deck.length) player.deck = buildDeck(player.deckIds || DEFAULT_DECK);
  const base = player.deck.pop();
  const card = { ...base, uid: 'u' + (++state.uid) };
  player.hand.push(card);
  if (!silent) addLog('<b>' + player.name + '</b> 抽到一张生灵卡。');
  return card;
}

function drawItem(player) {
  if (player.items.length >= MAX_ITEMS) return null;
  const item = { ...ITEMS[rand(ITEMS.length)], uid: 'i' + (++state.uid) };
  player.items.push(item);
  addLog('<b>' + player.name + '</b> 获得道具「' + item.name + '」。');
  return item;
}

function drawSpell(player) {
  if (player.spells.length >= MAX_SPELLS) return null;
  const spell = { ...SPELLS[rand(SPELLS.length)], uid: 's' + (++state.uid) };
  player.spells.push(spell);
  addLog('<b>' + player.name + '</b> 获得咒术「' + spell.name + '」。');
  return spell;
}

/* 2026-11-30：圣堂 / 法证 / 城堡都改成「自己挑」——统一走这两个选择器。
   只返回一件新东西（带独立 uid），由调用方决定放进口袋还是算了。 */
async function pickItemForPlayer(p, title) {
  const pick = await showChoice({
    kicker: 'ITEM',
    title: title || '任选一件装备',
    copy: '每件装备只在战斗里用一次；选好后放进你的装备栏（' + (p.items || []).length + ' / ' + MAX_ITEMS + '）。',
    options: ITEMS.map((it, i) => ({
      value: String(i),
      icon: '◇',
      label: it.name,
      detail: (ITEM_TYPE_LABEL[it.type] || '道具') + ' · ' + it.desc
    })),
    cancelText: '先不拿'
  });
  if (pick == null) return null;
  const base = ITEMS[Number(pick)];
  if (!base) return null;
  return { ...base, uid: 'i' + (++state.uid) };
}

async function pickSpellForPlayer(p, title) {
  const pick = await showChoice({
    kicker: 'SPELL',
    title: title || '任选一张咒术',
    copy: '咒术位 ' + (p.spells || []).length + ' / ' + MAX_SPELLS + '。挑一张放进咒术栏，随时可以施放。',
    options: SPELLS.map((sp, i) => ({
      value: String(i),
      icon: sp.icon || '✧',
      label: sp.name,
      detail: sp.desc
    })),
    cancelText: '先不拿'
  });
  if (pick == null) return null;
  const base = SPELLS[Number(pick)];
  if (!base) return null;
  return { ...base, uid: 's' + (++state.uid) };
}

/* 花魔力：城堡商店 / 风险押注共用。金额不会花成负数（调用方先检查过现金）。 */
function spendMagic(p, amount, reason) {
  const paid = Math.min(amount, Math.max(0, p.cash));
  p.cash -= paid;
  addLog('<b>' + p.name + '</b> ' + reason + '，魔力 −' + paid + '。', 'bad');
  if (p && !p.ai && paid > 0) notify('魔力 −' + paid, reason, 'bad', '✦');
  checkReady(p);
  sfx('bad');
  return paid;
}

/* ── 新局 / 存档 / 恢复 ─────────────────────────────── */

function readPrepConfig() {
  const num = (sel, fallback) => {
    const el = $(sel);
    const v = el ? Number(el.value) : NaN;
    return Number.isFinite(v) ? v : fallback;
  };
  const seats = namesFromInputs();
  const times = seats.map((seat, i) => seat.seconds);
  const names = seats.map((seat) => seat.name);
  const humanCount = Math.max(1, Math.min(MAX_HUMANS, Number($('#setHumans') && $('#setHumans').value) || names.length || 1));
  ensureDeckSeats(humanCount);
  const decks = state.deckChoices.slice(0, humanCount).map((deck) => (Array.isArray(deck) ? deck.slice() : seatDeckAt(0).slice()));
  return {
    ...state.config,
    mapId: ($('#setMap') && $('#setMap').value) || state.config.mapId || 'single',
    humanCount,
    decks,
    deck: decks[0],          /* 兼容旧字段 / 老存档 */
    humanNames: names,
    humanTimes: times,
    enemyCount: Math.max(0, Math.min(MAX_ENEMIES, Number($('#setEnemies') && $('#setEnemies').value) || 0)),
    target: num('#setTarget', state.config.target),
    maxTurns: num('#setTurns', state.config.maxTurns),
    quizSeconds: snapQuizSeconds(num('#setQuiz', state.config.quizSeconds), state.config.quizSeconds),
    aiDifficulty: ($('#setAI') && $('#setAI').value) || state.config.aiDifficulty,
    showExplain: $('#setExplain') ? $('#setExplain').checked : state.config.showExplain,
    studentName: names.join(' / ').slice(0, 40) || '你',
    cloudUrl: (($('#setCloud') && $('#setCloud').value) || '').trim()
  };
}

/* 准备页里每名真人的「名字 + 每题限时」输入行（对齐大富翁的学生时间设置） */
function renderHumanConfigs() {
  const box = $('#humanConfigs');
  if (!box) return;
  const count = Math.max(1, Math.min(MAX_HUMANS, Number($('#setHumans') && $('#setHumans').value) || state.config.humanCount || 1));
  ensureHumanSeats(count);
  box.innerHTML = state.humanSeats.slice(0, count).map((seat, i) =>
    '<div class="human-config-row" style="--c:' + HUMAN_COLORS[i] + '">' +
      '<span class="hc-index">' + (i + 1) + '</span>' +
      '<input readonly class="hc-name" data-human-name="' + i + '" maxlength="8" value="' + ('Demo-'+String(i+1).padStart(2,'0')) + '" aria-label="玩家 ' + (i + 1) + ' 的名字">' +
      '<div class="hc-time" role="group" aria-label="玩家 ' + (i + 1) + ' 每题答题时间">' +
        '<span class="hc-time-cap">答题时间</span>' +
        '<button type="button" class="hc-step" data-time-minus="' + i + '" aria-label="玩家 ' + (i + 1) + ' 减少 30 秒"' + (seat.seconds <= QUIZ_MIN_SECONDS ? ' disabled' : '') + '>−30</button>' +
        '<b data-time-value="' + i + '">' + quizTimeLabel(seat.seconds) + '</b>' +
        '<button type="button" class="hc-step" data-time-plus="' + i + '" aria-label="玩家 ' + (i + 1) + ' 增加 30 秒"' + (seat.seconds >= QUIZ_MAX_SECONDS ? ' disabled' : '') + '>＋30</button>' +
      '</div>' +
    '</div>'
  ).join('');
}

function ensureHumanSeats(count) {
  if (!Array.isArray(state.humanSeats)) state.humanSeats = [];
  const base = snapQuizSeconds(state.config.quizSeconds, 60);
  for (let i = 0; i < count; i += 1) {
    if (!state.humanSeats[i]) {
      state.humanSeats[i] = {
        name: (state.config.humanNames && state.config.humanNames[i]) || ('玩家' + (i + 1)),
        seconds: snapQuizSeconds(state.config.humanTimes && state.config.humanTimes[i], base)
      };
    } else {
      state.humanSeats[i].seconds = snapQuizSeconds(state.humanSeats[i].seconds, base);
    }
  }
  state.humanSeats.length = Math.max(state.humanSeats.length, count);
}

function namesFromInputs() {
  const rows = $$('[data-human-name]');
  const seats = [];
  rows.forEach((input, i) => {
    const value = 'Demo-'+String(i+1).padStart(2,'0');
    const seconds = state.humanSeats && state.humanSeats[i] ? state.humanSeats[i].seconds : state.config.quizSeconds;
    seats.push({ name: value || ('玩家' + (i + 1)), seconds });
  });
  return seats.length ? seats : normalizeHumanSeats(state.config.humanCount, state.config.humanNames, state.config.humanTimes);
}

function setHumanTime(index, delta) {
  ensureHumanSeats(Number($('#setHumans') && $('#setHumans').value) || state.humanCount || 1);
  const seat = state.humanSeats[index];
  if (!seat) return;
  seat.seconds = snapQuizSeconds((Number(seat.seconds) || QUIZ_STEP_SECONDS * 2) + delta, 60);
  const valueEl = document.querySelector('[data-time-value="' + index + '"]');
  if (valueEl) valueEl.textContent = quizTimeLabel(seat.seconds);
  const minus = document.querySelector('[data-time-minus="' + index + '"]');
  const plus = document.querySelector('[data-time-plus="' + index + '"]');
  if (minus) minus.disabled = seat.seconds <= QUIZ_MIN_SECONDS;
  if (plus) plus.disabled = seat.seconds >= QUIZ_MAX_SECONDS;
  syncQuizTimeStepper();
}

/* 全体真人的答题时间：准备页那个「＋30 秒」按钮统一设置；也可以单独点某一行微调 */
function setAllHumanTimes(seconds) {
  const snap = snapQuizSeconds(seconds, 60);
  state.config.quizSeconds = snap;
  const count = Math.max(1, Math.min(MAX_HUMANS, Number($('#setHumans') && $('#setHumans').value) || 1));
  ensureHumanSeats(count);
  state.humanSeats.forEach((seat, i) => {
    if (i < count) seat.seconds = snap;
  });
  renderHumanConfigs();
  syncQuizTimeStepper();
}

/* 把「学生答题时间」那个累加器的显示同步成当前值 */
function syncQuizTimeStepper() {
  const value = Number($('#setQuiz') && $('#setQuiz').value) || Number(state.config.quizSeconds) || 60;
  const shown = snapQuizSeconds(value, 60);
  const valueEl = $('#quizTimeValue');
  if (valueEl) valueEl.textContent = quizTimeLabel(shown);
  const hint = $('#quizTimeHint');
  if (hint) hint.textContent = '点「＋30 秒」累加，所有真人同步 · 也可单独调某一行';
  const minus = $('#quizTimeMinus');
  const plus = $('#quizTimePlus');
  if (minus) minus.disabled = shown <= QUIZ_MIN_SECONDS;
  if (plus) plus.disabled = shown >= QUIZ_MAX_SECONDS;
}

/* 点「＋30 / −30」：先改总时长，再把这个值发给所有真人 */
function bumpQuizTime(delta) {
  const current = Number($('#setQuiz') && $('#setQuiz').value) || Number(state.config.quizSeconds) || 60;
  const next = snapQuizSeconds(current + delta, 60);
  const hidden = $('#setQuiz');
  if (hidden) hidden.value = String(next);
  setAllHumanTimes(next);
  updateLineupPreview(false);
}

function syncHumanCountBounds() {
  const humansSel = $('#setHumans');
  const enemiesSel = $('#setEnemies');
  if (!humansSel || !enemiesSel) return;
  const humans = Math.max(1, Math.min(MAX_HUMANS, Number(humansSel.value) || 1));
  const maxEnemies = Math.max(0, MAX_PLAYERS_TOTAL - humans);
  Array.from(enemiesSel.options).forEach((opt) => {
    opt.disabled = Number(opt.value) > maxEnemies;
  });
  if (Number(enemiesSel.value) > maxEnemies) enemiesSel.value = String(maxEnemies);
  const maxHumans = Math.max(1, MAX_PLAYERS_TOTAL - Math.max(0, Number(enemiesSel.value) || 0));
  Array.from(humansSel.options).forEach((opt) => {
    opt.disabled = Number(opt.value) > maxHumans;
  });
}

function fillPrep() {
  const c = state.config;
  if ($('#setTarget')) $('#setTarget').value = String(c.target);
  if ($('#setTurns')) $('#setTurns').value = String(c.maxTurns);
  if ($('#setQuiz')) $('#setQuiz').value = String(snapQuizSeconds(c.quizSeconds, 60));
  syncQuizTimeStepper();
  if ($('#setAI')) $('#setAI').value = c.aiDifficulty || 'normal';
  if ($('#setMap')) $('#setMap').value = c.mapId || 'single';
  if ($('#setHumans')) $('#setHumans').value = String(Math.max(1, Math.min(MAX_HUMANS, Number(c.humanCount) || 1)));
  if ($('#setEnemies')) $('#setEnemies').value = String(Math.max(0, Math.min(MAX_ENEMIES, Number(c.enemyCount) || 0)));
  state.humanSeats = normalizeHumanSeats(Number(c.humanCount) || 1, c.humanNames, c.humanTimes).slice();
  ensureHumanSeats(Number(c.humanCount) || 1);
  renderHumanConfigs();
  syncHumanCountBounds();
  const enemyPreview = $('#enemyPreview');
  if (enemyPreview) enemyPreview.textContent = lineupLine();
  if ($('#setExplain')) $('#setExplain').checked = c.showExplain !== false;
  if ($('#setCloud')) $('#setCloud').value = c.cloudUrl || '';
  const bankNote = $('#studentBankNote');
  if (bankNote) {
    const mine = studentBankId();
    bankNote.hidden = !state.studentMode;
    if (state.studentMode) {
      bankNote.innerHTML = state.bkt.enabled
        ? '按学情出题（BKT）：用「' + esc(studentSeatKey()) + '」的姓名从学情自动选题，不用选题包；' +
          '老师指定练某一份时点上面的「题包管理」换回去。'
        : (mine
          ? '我的题包：<b>' + esc(bankNameOf(mine) || '—') + '</b> · ' + (state.questions ? state.questions.length : 0) + ' 题' +
            '（换错了题目会看不懂 · 想换点上面的「题包管理」）'
          : '还没选你的题包：点右下角「新手引导」先选一份。');
    }
  }
  const prepGuide = $('#prepGuide');
  if (prepGuide) prepGuide.hidden = !state.studentMode;
}

function startNewGame() {
  const cfg = readPrepConfig();
  if (Math.max(1, cfg.humanCount || 1) + Math.max(0, cfg.enemyCount || 0) < 2) {
    toast('至少要有 2 名玩家（真人或电脑）才能开局', 'bad');
    return;
  }
  state.config = cfg;
  state.audio = cfg.sound !== false;
  state.config.deck = seatDeckAt(0).slice();   /* 兼容旧字段：仍存玩家1 的卡组 */
  saveJSON(STORAGE_KEYS.config, state.config);

  applyMap(cfg.mapId || state.config.mapId || 'single');
  const seats = normalizeHumanSeats(cfg.humanCount, cfg.humanNames, cfg.humanTimes);
  ensureDeckSeats(seats.length);   /* 每名真人用自己那套卡组开局 */
  const enemies = Math.max(0, Math.min(MAX_ENEMIES, Number(cfg.enemyCount) || 0));
  state.players = buildRoster(seats, enemies, pickMobs(enemies));
  bktResetPlayers();
  state.viewerId = 0;
  state.current = 0;
  state.round = 1;
  state.turn = 0;
  state.gameOver = false;
  state.winner = null;
  state.usedQ.clear();
  state.log = [];
  state.busy = false;
  state.targeting = null;
  state.rollBonus = 0;
  state.fixedDice = 0;
  state.curseTurn = -1;
  state.reviewTurn = -1;
  state.dice = 1;
  state.stats = { startAt: Date.now(), attempts: [], spellsCast: 0, reviewed: 0, reviewReasons: {} };
  state.startedAt = Date.now();
  state.started = true;

  state.players.forEach((p) => {
    /* 开局手牌就是准备页选的那 5 张（各 1 张），不再随机抽 */
    const dealt = dealStartingHand(p);
    if (!dealt) for (let i = 0; i < 4; i++) drawCard(p, true);
    const spell = { ...SPELLS[rand(SPELLS.length)], uid: 's' + (++state.uid) };
    p.spells.push(spell);
    /* 每人开局带一张战斗道具：攻防两端都有暗牌可打 */
    const item = { ...ITEMS[rand(ITEMS.length)], uid: 'i' + (++state.uid) };
    p.items.push(item);
  });

  const timeText = state.players.filter((p) => !p.ai).map((p) => p.name + ' ' + p.quizSeconds + ' 秒').join(' / ');
  addLog('远征开始。目标总魔力 <b>' + state.config.target + '</b>；真人 ' + state.players.filter((p) => !p.ai).length +
    ' 名、电脑 ' + state.players.filter((p) => p.ai).length + ' 台；答题限时 ' + timeText + '。', 'good');
  state.players.filter((p) => !p.ai).forEach((p) => {
    addLog('<b>' + p.name + '</b> 的开局手牌就是选的那 5 张：' + p.hand.map((c) => c.name).join('、') + '。');
  });
  const proofSites = state.tiles.filter((t) => t.kind === 'proof')
    .map((t) => t.name.replace('法力之证 · ', '')).join('、');
  if (proofSites) {
    addLog('本图 <b>' + state.tiles.filter((t) => t.kind === 'proof').length + ' 处法力之证</b>：' + proofSites +
      '。集齐 ' + PROOFS_NEEDED + ' 枚 + 总魔力达标 + 回到启程之门，才算历练完成。', 'good');
  }
  renderAll();
  playBgm('field');
  startTurn();
  saveGame();
  bktWarmUp();
  maybeShowRotateTip();
}

function serializeGame() {
  return {
    v: 4,
    config: state.config,
    mapId: state.map ? state.map.id : 'single',
    players: state.players,
    tiles: state.tiles,
    usedQ: Array.from(state.usedQ),
    current: state.current,
    viewerId: state.viewerId,
    round: state.round,
    turn: state.turn,
    dice: state.dice,
    log: state.log.slice(0, 40),
    stats: state.stats,
    startedAt: state.startedAt,
    bkt: {
      players: Object.keys(state.bkt.players || {}).reduce((out, key) => {
        const slot = state.bkt.players[key];
        out[key] = { name: slot.name, practiceId: slot.practiceId, asked: slot.asked, correct: slot.correct, failed: slot.failed };
        return out;
      }, {})
    }
  };
}

function saveGame() {
  if (!state.started || state.gameOver) return;
  saveJSON(STORAGE_KEYS.save, serializeGame());
}

function isValidSave(save) {
  const tileCountOk = !!save && Array.isArray(save.tiles) &&
    (save.tiles.length === 24 || save.tiles.length === 31 || save.tiles.length === 29);
  return !!(save && save.v === 4 && Array.isArray(save.players) && save.players.length >= 2 && save.players.length <= 4 &&
    tileCountOk && save.config);
}

function resumeGame() {
  const s = state.resumeData;
  if (!s) return;
  state.config = { ...DEFAULT_CONFIG, ...s.config };
  state.config.mapId = s.mapId || state.config.mapId || 'single';
  initDeckChoices();   /* 续局后准备页仍显示每名真人自己的卡组 */
  applyMap(state.config.mapId);
  if (s.bkt && s.bkt.players && typeof s.bkt.players === 'object') {
    state.bkt.players = s.bkt.players;
    Object.keys(state.bkt.players).forEach((key) => {
      const slot = state.bkt.players[key];
      if (slot && typeof slot === 'object') slot.queue = Array.isArray(slot.queue) ? slot.queue : [];
    });
    setTimeout(bktWarmUp, 600);
  }
  state.players = s.players.map((p) => ({
    ...p,
    hand: p.hand || [],
    curses: p.curses || [],
    spells: p.spells || [],
    items: p.items || [],
    deck: p.deck || buildDeck(p.deckIds || DEFAULT_DECK)
  }));
  /* 存档里的地块覆盖地图模板，但保留当前地图的坐标与后继 */
  const mapDef = state.map;
  state.tiles = s.tiles.map((t, i) => ({
    ...(mapDef.nodes[i] || {}),
    ...t,
    i,
    sealedUntil: t.sealedUntil || 0
  }));
  /* 旧存档没有地形共鸣字段：读档时按当前地形重算一遍（只补不加血，避免读档涨血） */
  state.tiles.forEach((t) => {
    if (!t.creature) return;
    t.creature.terrain = t.terrain || null;
    t.creature.terrainMatch = terrainMatchOf(t.creature.race, t);
    const max = creatureHpMax(t.creature);
    t.creature.hpCur = Math.max(1, Math.min(t.creature.hpCur || max, max));
  });
  state.usedQ = new Set(s.usedQ || []);
  state.current = s.current || 0;
  const savedViewer = Number(s.viewerId);
  const humans = state.players.filter((p) => !p.ai);
  state.viewerId = !cur().ai ? cur().id
    : (humans.some((p) => p.id === savedViewer) ? savedViewer : (humans[0] ? humans[0].id : 0));
  state.round = s.round || 1;
  state.turn = s.turn || 0;
  state.dice = s.dice || 1;
  state.log = s.log || [];
  state.stats = s.stats || { startAt: Date.now(), attempts: [], spellsCast: 0 };
  state.startedAt = s.startedAt || Date.now();
  state.started = true;
  state.gameOver = false;
  state.winner = null;
  state.busy = false;
  state.phase = 'turn';
  state.targeting = null;
  state.audio = state.config.sound !== false;
  state.resumeData = null;
  $('#resumeDialog').close();
  renderAll();
  maybeShowRotateTip();
  if (cur().ai) setTimeout(aiTakeTurn, 600);
  else toast('已继续上一局 · ' + cur().name + ' 先手');
}

function discardSaveAndNew() {
  sessionStorage.removeItem(STORAGE_KEYS.save);
  state.resumeData = null;
  $('#resumeDialog').close();
  state.pendingStart = true;
  /* 学生版直接进准备页（玩法总览是给老师看的）；教师端保持原样 */
  if (state.studentMode) openPrep();
  else $('#helpDialog').showModal();
}

function clearSave() {
  sessionStorage.removeItem(STORAGE_KEYS.save);
}

/* ============================================================
   计算
   ============================================================ */

/* 驻守兽数值 = 召唤兽本身，不随土地品阶/阶位浮动。
   地形共鸣不再折进持久最大生命，而是战斗内的一条「缓冲红条」（见 terrainBufferOf），
   可被卷轴/贯通绕过——这样地形是「可被counter的资源」，而非永久属性膨胀。 */
function creatureSt(c) { return Math.round(c.baseSt); }
function creatureHpMax(c) { return Math.round(c.baseHp || 0); }

/* 地形缓冲：同族守卫守同族地时，战斗中获得 round(基础生命×15%) 的缓冲 HP（仅守方）。
   标准攻击先扣缓冲再扣本体；卷轴/贯通无视缓冲直击本体。 */
function terrainBufferOf(c) {
  return c && c.terrainMatch ? Math.round((c.baseHp || 0) * TERRAIN_HP_RATE) : 0;
}

/* 地形查询：tile.terrain → TERRAINS 配置 */
function terrainOf(tile) {
  return (tile && tile.terrain && TERRAINS[tile.terrain]) || null;
}
function terrainMatchOf(race, tile) {
  const tr = terrainOf(tile);
  return !!(tr && tr.race === race);
}
function terrainLabel(tile) {
  const tr = terrainOf(tile);
  return tr ? tr.label + '（' + (RACES[tr.race] || {}).label + '地形）' : '无';
}

function makeCreature(card, tile) {
  const c = {
    id: card.id,
    uid: card.uid,
    name: card.name,
    race: card.race,
    chain: card.chain,
    stage: card.stage || 1,
    sheet: card.sheet,
    baseSt: card.st,
    baseHp: card.hp,
    terrain: (tile && tile.terrain) || null,
    terrainMatch: terrainMatchOf(card.race, tile),
    xp: 0,
    hpCur: 0
  };
  c.hpCur = creatureHpMax(c);
  return c;
}

/* 升阶：换成进化线上的下一只，图标/边框/数值一起换 */
function evolveCreature(tile) {
  const c = tile.creature;
  if (!c) return null;
  const next = CREATURES.find((x) => x.chain === c.chain && x.stage === (c.stage || 1) + 1);
  if (!next) return null;
  const hpRatio = creatureHpMax(c) ? c.hpCur / creatureHpMax(c) : 1;
  const evolved = makeCreature({ ...next, uid: c.uid }, tile);
  evolved.xp = c.xp || 0;
  evolved.hpCur = Math.max(1, Math.round(creatureHpMax(evolved) * hpRatio));
  tile.creature = evolved;
  return evolved;
}

/* 棋盘上坐标相邻（上下左右）的格子索引 */
function neighborIndices(i) {
  const map = state.map;
  if (!map) return [];
  const [r, c] = map.coords[i] || [];
  const out = [];
  map.coords.forEach((coord, j) => {
    if (j === i) return;
    const [r2, c2] = coord;
    if (Math.abs(r2 - r) + Math.abs(c2 - c) === 1) out.push(j);
  });
  return out;
}

/* 连锁：相邻、同主、同种族的领地连成一片。
   返回整条连锁的格子索引（从 i 出发；i 不合法时返回空数组）。 */
function chainTilesOf(i) {
  const t = state.tiles[i];
  if (!t || t.kind !== 'land' || t.owner == null || !t.creature) return [];
  const seen = new Set([i]);
  const stack = [i];
  let guard = 0;
  while (stack.length && guard++ < 128) {
    const cur = stack.pop();
    neighborIndices(cur).forEach((j) => {
      if (seen.has(j)) return;
      const n = state.tiles[j];
      if (!n || n.kind !== 'land' || n.owner !== t.owner || !n.creature) return;
      if (n.creature.race !== t.creature.race) return;
      seen.add(j);
      stack.push(j);
    });
  }
  return Array.from(seen);
}

function chainLength(i) { return chainTilesOf(i).length; }

/* 人形连锁合兵（2026-11-29）：
   被挑战的人形地块若与同主人形地块连锁，整条链的守军合兵迎战——攻击、生命相加。
   最多 4 块（与连锁过路费上限一致，避免一条超长城链无解）。
   返回 null（不触发）或 { indices, units, atk, hp, maxHp, names }。 */
const CHAIN_COMBAT_MAX = 4;
function humanChainDefenseOf(tile) {
  if (!tile || !tile.creature || tile.creature.race !== 'human') return null;
  const indices = chainTilesOf(tile.i).slice(0, CHAIN_COMBAT_MAX);
  if (indices.length < 2) return null;
  const units = indices.map((idx) => ({
    index: idx,
    tile: state.tiles[idx],
    creature: state.tiles[idx].creature
  }));
  const atk = units.reduce((sum, u) => sum + creatureSt(u.creature), 0);
  const hp = units.reduce((sum, u) => sum + Math.max(0, u.creature.hpCur), 0);
  const maxHp = units.reduce((sum, u) => sum + creatureHpMax(u.creature), 0);
  return { indices, units, atk, hp, maxHp, names: units.map((u) => u.creature.name) };
}

function chainMult(t) {
  const len = Math.min(chainLength(t.i), 4);
  return CHAIN_MULT[Math.max(0, len - 1)];
}

function computeToll(t) {
  if (t.kind !== 'land' || t.owner == null) return 0;
  if (t.sealedUntil && t.sealedUntil > state.turn) return 0;
  const base = BASE_VALUE[t.tier];
  const terrainMult = (t.creature && t.creature.terrainMatch) ? 1 + TERRAIN_TOLL_RATE : 1;
  return Math.round(base * LEVEL_MULT[t.level - 1] * TOLL_RATE[t.level - 1] * chainMult(t) * terrainMult);
}

function territoryValue(t) {
  if (t.kind !== 'land') return 0;
  return Math.round((BASE_VALUE[t.tier] || 0) * LEVEL_MULT[(t.level || 1) - 1]);
}

/* 领地价值：名下所有地块的价值之和（不随战损变化，只看阶位） */
function landValueOf(p) {
  if (!p) return 0;
  return state.tiles.reduce((sum, t) => sum + (t.owner === p.id ? territoryValue(t) : 0), 0);
}

/* 总魔力 = 可用魔力 + 领地价值。胜利判定用的就是这个数。 */
function totalMagic(p) {
  return p.cash + landValueOf(p);
}

function territoryCount(p) {
  return state.tiles.filter((t) => t.kind === 'land' && t.owner === p.id).length;
}

/* ── 部署前提（2026-11-27 改口径）：强卡要先有「同族的召唤兽」 ──
   原来是「要有同族地形的地」，但地图上 6 个种族摊开、还要刚好踩到同族地，
   概率太低，强卡几乎打不出来。现在改成看「名下场上站着的同族召唤兽」：
   - 2 阶：名下已有 ≥1 只同族召唤兽（例：先召唤「学徒」，就能召唤「剑士」）
   - 3 阶：名下已有 ≥2 只同族召唤兽
   这样卡组里带「学徒 → 剑士 → 国王」这种同族进阶链就能一条线打通。 */
function raceCreaturesOf(p, race) {
  if (!p) return [];
  return state.tiles.filter((t) => t.kind === 'land' && t.owner === p.id &&
    t.creature && t.creature.race === race);
}

function summonGateOf(p, card) {
  if (!card || (card.stage || 1) <= 1) return { ok: true, short: '' };
  const race = card.race;
  const pets = raceCreaturesOf(p, race);
  const label = (RACES[race] || RACES.beast).label;
  const need = card.stage === 2 ? 1 : 2;
  const ok = pets.length >= need;
  return {
    ok,
    short: ok ? '' : '需 ' + need + ' 只' + label + '召唤兽（现有 ' + pets.length + ' 只）',
    count: pets.length,
    need
  };
}

/* 进化到下一阶的前提：2→3 与直接召唤 3 阶同口径 —— 名下已有 ≥2 只同族召唤兽 */
function evolveGateOf(p, tile, nextCard) {
  if (!nextCard) return { ok: false, short: '没有下一阶' };
  if ((nextCard.stage || 1) < 3) return { ok: true, short: '' };
  const race = tile && tile.creature ? tile.creature.race : nextCard.race;
  const count = raceCreaturesOf(p, race).length;
  const ok = count >= 2;
  return {
    ok,
    short: ok ? '' : '需 2 只' + (RACES[race] || RACES.beast).label + '召唤兽（现有 ' + count + ' 只）',
    count
  };
}

function checkReady(p) {
  const total = totalMagic(p);
  const enoughProofs = (p.proofs || 0) >= PROOFS_NEEDED;
  if (!p.ready && total >= state.config.target && enoughProofs) {
    p.ready = true;
    addLog('<b>' + p.name + '</b> 的总魔力达到 ' + total + '，进入<b>回城</b>状态！', 'good');
    toast(p.name + ' 进入回城状态，返回启程之门即获胜');
    sfx('win');
    return;
  }
  /* 魔力够了却没凑齐法力之证：明确提示卡在哪个条件上，别让玩家以为「达标就赢」 */
  if (!p.ready && total >= state.config.target && !enoughProofs && !p.proofWarned) {
    p.proofWarned = true;
    const lack = PROOFS_NEEDED - (p.proofs || 0);
    addLog('<b>' + p.name + '</b> 总魔力已经达标，但还差 <b>' + lack + ' 枚法力之证</b>，回城交不了差。', 'bad');
    if (!p.ai) toast('总魔力够了，还差 ' + lack + ' 枚法力之证', 'bad');
  }
}

function gain(p, amount, reason) {
  p.cash += amount;
  addLog('<b>' + p.name + '</b> ' + reason + '，魔力 +' + amount + '。');
  /* 真人拿到魔力时浮一张通知卡（「先祖回响」每次都 +30，太频繁就不弹了） */
  if (p && !p.ai && amount > 0 && reason !== '先祖回响') {
    notify('魔力 +' + amount, reason, 'good', '✦');
  }
  checkReady(p);
  renderAll();
}

/* ============================================================
   渲染
   ============================================================ */

function renderAll() {
  const boardEl = $('#board');
  if (boardEl) boardEl.classList.toggle('is-branch', !!(state.map && state.map.id === 'branch'));
  renderBoard();
  renderSummoners();
  renderMagicRow();
  renderHand();
  renderSpells();
  renderItems();
  renderLog();
  renderCenter();
  renderLabels();
}

/* 棋盘中心的全员魔力条：一眼看全「我还有多少钱、对手还有多少钱」，
   不用再往下拉到召唤师面板去数。 */
function renderMagicRow() {
  const row = $('#magicRow');
  if (!row) return;
  row.innerHTML = state.players.map((p) => {
    const total = totalMagic(p);
    const active = p.id === state.current && !state.gameOver;
    const cls = 'magic-chip' + (active ? ' is-active' : '') + (p.ai ? ' is-ai' : '');
    return '<span class="' + cls + '" style="--c:' + p.color + '" title="' +
      esc(p.name) + '：可用 ' + p.cash + ' + 领地 ' + landValueOf(p) +
      ' = 总魔力 ' + total + ' / ' + state.config.target +
      ' · 法力之证 ' + (p.proofs || 0) + '/' + PROOFS_NEEDED + '">' +
      '<i class="magic-dot" aria-hidden="true"></i>' +
      '<b class="magic-name">' + esc(p.name) + '</b>' +
      '<span class="magic-num">' + total + '</span>' +
      '<small class="magic-cash">可用 <b>' + p.cash + '</b></small>' +
      '<small class="magic-extra">证 ' + (p.proofs || 0) + '/' + PROOFS_NEEDED + '</small>' +
      (p.ready ? '<small class="magic-ready">回城</small>' : '') +
      '</span>';
  }).join('');
}

function renderLabels() {
  const target = state.config.target;
  const h = human();
  const setT = (sel, txt) => { const el = $(sel); if (el) el.textContent = txt; };

  $('#targetLabel').textContent = target;
  $('#roundLabel').textContent = state.round;
  updateTimeBtn();
  $('#goalTarget').textContent = target;

  const total = totalMagic(h);
  const land = landValueOf(h);
  const proofs = h.proofs || 0;
  const enoughProofs = proofs >= PROOFS_NEEDED;
  const enoughMagic = total >= target;
  const sites = state.tiles.filter((t) => t.kind === 'proof').length;

  /* 棋盘中心的目标条 */
  setT('#goalNow', total);
  setT('#goalCash', h.cash);
  setT('#goalLand', land);
  $('#goalFill').style.width = Math.min(100, (total / target) * 100) + '%';

  /* 顶部资源栏：把「可用 / 领地价值 / 总魔力」摆在同一行，别再让人只看到一个总数 */
  setT('#railCash', h.cash);
  setT('#railLand', land);
  setT('#railTotal', total);
  setT('#railTarget', '/ ' + target);
  setT('#railProofNum', proofs + ' / ' + PROOFS_NEEDED);
  setT('#railProofSites', '地图 ' + sites + ' 处');
  setT('#railTotalNow', total + ' / ' + target);

  const proofChip = $('#railProof');
  if (proofChip) {
    proofChip.classList.toggle('is-done', enoughProofs);
    proofChip.classList.toggle('is-block', !enoughProofs && enoughMagic);
    proofChip.classList.toggle('is-pending', !enoughProofs && !enoughMagic);
  }
  const totalChip = $('#railTotalReq');
  if (totalChip) {
    totalChip.classList.toggle('is-done', enoughMagic);
    totalChip.classList.toggle('is-pending', !enoughMagic);
  }
  const homeChip = $('#railHome');
  if (homeChip) {
    homeChip.classList.toggle('is-done', !!h.ready);
    homeChip.classList.toggle('is-pending', !h.ready);
  }

  const pl = $('#proofLabel');
  if (pl) {
    pl.textContent = proofs + ' / ' + PROOFS_NEEDED;
    const chip = $('#proofChip');
    if (chip) {
      chip.classList.toggle('is-done', enoughProofs);
      chip.classList.toggle('is-block', !enoughProofs && enoughMagic);
    }
  }
  setT('#proofSites', '地图 ' + sites + ' 处');
  updateDueBadge();
}

function isTargetable(t) {
  const tg = state.targeting;
  if (!tg) return false;
  if (tg.spell.id === 'gate') return true;
  if (tg.spell.id === 'seal') return t.kind === 'land' && t.owner != null && t.owner !== actor().id;
  if (tg.spell.id === 'quake') return t.kind === 'land' && t.owner != null && t.owner !== actor().id && !!t.creature;
  return false;
}

function petIconHtml(c,cls){return c ? '<span class="pet-icon '+(cls||'')+'" style="color:'+RACES[c.race].color+'">'+esc(c.name.slice(0,1))+'</span>' : ''; }

function renderBoard() {
  const board = $('#boardTiles');
  let html = '';
  state.tiles.forEach((t) => {
    const coord = (state.map && state.map.coords[t.i]) || [1, 1];
    const owner = t.owner != null ? state.players[t.owner] : null;
    const isActive = !state.gameOver && cur().pos === t.i;
    const classes = ['tile'];
    if (isTargetable(t)) classes.push('is-targetable');
    if (t.sealedUntil && t.sealedUntil > state.turn) classes.push('is-sealed');
    if (owner) classes.push('is-owned');
    if (t.shortcut) classes.push('is-shortcut');

    let inner = '';
    if (t.kind === 'castle') {
      classes.push('is-castle');
      inner = tileIconSvg(t, 'is-castle-icon') + '<span class="tile-name">启程之门</span>';
    } else if (t.kind === 'proof') {
      /* 法力之证：金色符文台，必须一眼能认出来 */
      classes.push('is-special', 'is-proof');
      const mine = (human().proofs || 0);
      inner = '<span class="proof-flag">证</span>' +
        tileIconSvg(t, 'is-special-icon') +
        '<span class="tile-name">法力之证</span>' +
        '<span class="proof-note">答对 +1 · 你 ' + mine + '/' + PROOFS_NEEDED + '</span>';
    } else if (t.kind !== 'land') {
      classes.push('is-special');
      inner = tileIconSvg(t, 'is-special-icon') + '<span class="tile-name">' + t.name + '</span>';
    } else {
      const c = t.creature;
      const terr = terrainOf(t);
      if (terr) classes.push('is-terrain');
      if (c && c.terrainMatch) classes.push('is-terrain-match');
      const pips = [1, 2, 3, 4].map((n) => '<i class="' + (c && n <= (c.stage || 1) ? 'on' : '') + '"></i>').join('');
      const toll = computeToll(t);
      const chain = chainLength(t.i);
      const terrainChip = terr
        ? '<span class="tile-terrain" style="--tc:' + terr.color + '" title="' +
            terr.label + ' · ' + (RACES[terr.race] || {}).label + '地形">' +
            terr.mark + terr.label + (c && c.terrainMatch ? '·共鸣' : '') + '</span>'
        : '';
      inner =
        (owner ? '<span class="tile-owner-bar" style="background:' + owner.color + '"></span>' : '') +
        '<span class="tile-head">' +
          (c ? petIconHtml(c, 'tile-pet') : tileIconSvg(t, 'tile-env')) +
          '<span class="pips">' + pips + '</span>' +
        '</span>' +
        '<span class="tile-name">' + t.name + '</span>' +
        '<span class="tile-mini">' + terrainChip +
          (c
            ? '<span class="tile-creature"><b class="tile-pet-name">' + esc(c.name) + '</b><span class="creature-lv">' + c.hpCur + '</span></span>'
            : '<span class="tile-creature" style="opacity:.4">无主</span>') +
        '</span>' +
        (t.sealedUntil && t.sealedUntil > state.turn ? '<span class="seal-mark">⊘</span>' : '') +
        '<span class="tile-foot"><span>' + (owner != null ? '过路' : '价值') + ' <b>' + (owner != null ? toll : territoryValue(t)) + '</b></span>' +
          (chain > 1 ? '<span class="chain-tag" style="color:' + (c ? RACES[c.race].color : 'inherit') + '">连锁 ' + chain + '</span>' : '') +
        '</span>';
    }

    const tokens = state.players
      .filter((p) => p.pos === t.i)
      .map((p) => '<span class="token' + (p.id === state.current && !state.gameOver ? ' is-moving' : '') + '" style="--c:' + p.color + '">' +
        '<b aria-hidden="true">' + (p.id+1) + '</b>' +
      '</span>')
      .join('');

    const terr = terrainOf(t);
    const tileTitle = t.kind === 'land'
      ? t.name + ' · 地形：' + terrainLabel(t) + (t.terrain ? '' : '')
      : t.kind === 'proof'
        ? t.name + ' · 答对可得 1 枚法力之证（集齐 ' + PROOFS_NEEDED + ' 枚才能回城）'
        : t.kind === 'sprint'
          ? t.name + ' · 连答 ' + SPRINT_REWARDS.length + ' 题，符文逐格点亮（+' + SPRINT_REWARDS.join(' / +') + '）；答错只熄阵'
          : t.kind === 'stair'
            ? t.name + ' · 每答对一题回响翻倍（' + STAIR_POTS.join(' → ') + '），可随时收手'
            : t.name;
    html += '<button class="' + classes.join(' ') + '" type="button" data-tile="' + t.i + '"' +
      ' data-kind="' + t.kind + '"' + (owner ? ' data-owned="1"' : '') +
      (t.terrain ? ' data-terrain="' + t.terrain + '"' : '') +
      ' style="grid-row:' + coord[0] + ';grid-column:' + coord[1] + ';--owner:' + (owner ? owner.color : 'transparent') +
        (terr ? ';--tc:' + terr.color : '') +
        ('') + '"' +
      (isActive ? ' data-active="1"' : '') + ' title="' + esc(tileTitle) + '">' +
      inner + '<span class="tokens">' + tokens + '</span></button>';
  });
  board.innerHTML = html;
  renderChainOverlay();
}

/* 连锁可视化（2026-11-29）：
   - 同一条连锁里相邻的地块之间画「锁链」（两节椭圆环）；
   - 人形连锁额外沿整组外沿画城墙（外框 + 城垛），表示这是一座合兵的堡垒。
   SVG 覆盖在棋盘上按格子实际位置绘制，不挡点击；每次重画棋盘都会重算。 */
function renderChainOverlay(){}
function renderSummoners() {
  $('#summonerList').innerHTML = state.players.map((p) => {
    const active = p.id === state.current && !state.gameOver;
    const total = totalMagic(p);
    const land = landValueOf(p);
    return '<div class="summoner' + (active ? ' is-active' : '') + (p.ai ? ' is-ai' : '') + '" style="--c:' + p.color + '">' +
      '<span class="summoner-avatar">' + esc(p.name.slice(0, 1)) + '</span>' +
      '<div><div class="summoner-name">' + esc(p.name) +
        (p.ai ? ' <small>AI</small>' : ' <small>真人</small>') +
        (p.ready ? ' <span class="ready-tag">回城中</span>' : '') +
      '</div><div class="summoner-stats">' +
        '<span class="stat-cash">可用 <b>' + p.cash + '</b></span>' +
        '<span class="stat-land">领地价值 <b>' + land + '</b><small>（' + territoryCount(p) + ' 块）</small></span>' +
        '<span class="stat-total">总魔力 <b>' + total + '</b><em>/' + state.config.target + '</em></span>' +
      '</div></div>' +
      '<span></span></div>';
  }).join('');
}

/* 手牌槽：5 个固定槽位 = 召唤兽 + 迷雾卡的总数上限（2026-11-29）。
   迷雾卡是答错题的惩罚，允许把槽顶爆（最多 2 张）；超上限时槽位与计数变红，
   并写明「下回合抽不到新卡」——要么出牌、要么点手牌「弃掉这张」、要么净化迷雾。 */
function renderHandSlots(p, total, over, full) {
  const box = $('#handSlots');
  if (!box) return;
  const kinds = p.curses.map(() => 'curse').concat(p.hand.map(() => 'creature'));
  const base = kinds.slice(0, MAX_HAND);
  while (base.length < MAX_HAND) base.push('empty');
  const overflow = kinds.slice(MAX_HAND).map(() => 'over');
  box.className = 'hand-slots' + (over ? ' is-over' : full ? ' is-full' : '');
  box.title = '手牌槽 ' + MAX_HAND + ' 格：召唤兽 + 迷雾卡都占位；迷雾卡可以把槽顶爆（最多 2 张），' +
    '超出上限时下回合抽不到新卡。' + (over ? '现在 ' + total + ' / ' + MAX_HAND + '，已超上限。' : '');
  box.innerHTML = base.map((k) => '<i class="hand-slot is-' + k + '"></i>').join('') +
    overflow.map(() => '<i class="hand-slot is-over"></i>').join('');
}

function renderHand() {
  const p = human();
  const owner = $('#handOwner');
  if (owner) owner.textContent = p ? p.name : '';
  const total = p.hand.length + p.curses.length;
  const deckLeft = (p.deck || []).length;
  const over = total > MAX_HAND;
  const full = total === MAX_HAND;
  renderHandSlots(p, total, over, full);
  const handPanel = $('#handPanel');
  if (handPanel) handPanel.classList.toggle('is-over', over);
  const countEl = $('#handCount');
  if (countEl) {
    countEl.className = 'panel-sub' + (over ? ' is-over' : full ? ' is-full' : '');
    countEl.title = over
      ? '迷雾卡把槽顶爆了：现在 ' + total + ' / ' + MAX_HAND + '，下回合抽不到新卡；先弃卡 / 出牌 / 净化迷雾'
      : full
        ? '手牌槽满了：下回合抽不到新卡；点一张手牌可以「弃掉这张」腾位'
        : '点一张手牌看详情；详情里可以「弃掉这张」腾出手牌位';
    countEl.textContent = over
      ? total + ' / ' + MAX_HAND + ' · 超上限 · 下回合抽不到'
      : full
        ? total + ' / ' + MAX_HAND + ' · 已满 · 下回合抽不到'
        : total + ' / ' + MAX_HAND + ' · 牌库 ' + deckLeft +
          (p.curses.length ? ' · 迷雾 ' + p.curses.length : '');
  }
  $('#handList').innerHTML = p.curses.map((c, i) => curseHtml(c, i)).join('') +
    p.hand.map((c) => cardHtml(c, null, true)).join('');
  document.querySelectorAll('#handList .card').forEach((el) => {
    el.addEventListener('click', () => {
      if (el.dataset.curse != null) {
        reviewCurse(Number(el.dataset.curse));
        return;
      }
      const card = p.hand.find((c) => c.uid === el.dataset.uid);
      if (card) showCardInfo(card);
    });
  });
}

function curseHtml(curse, index) {
  const lit = !!curse.lit;
  const left = curse.rollsLeft == null ? 2 : curse.rollsLeft;
  return '<button class="card curse' + (lit ? ' is-lit' : '') + '" type="button" data-curse="' + index + '" style="--el-color:#9a86c6">' +
    '<span class="curse-mark">迷雾</span>' +
    '<span class="card-cost">' + (lit ? '✧ 可净化' : '✧ 还需 ' + left + ' 掷') + '</span>' +
    '<span class="card-art"><span class="curse-glyph">' + (lit ? '✦' : '✧') + '</span></span>' +
    '<span class="card-name">迷雾卡</span>' +
    '<span class="card-ability">' + (lit ? '点击做变式题净化' : '投骰 ' + FOG_ROLLS + ' 次变亮') + '</span>' +
    '<span class="card-stats"><span>错题</span><span>' + ['', '简单', '中等', '困难'][curse.diff] + '</span></span>' +
    '</button>';
}

function renderSpells() {
  const p = human();
  const row = $('#spellRow');
  if (!p || !p.spells.length) {
    row.innerHTML = '';
    return;
  }
  row.innerHTML = p.spells.map((sp) =>
    '<button class="spell-chip" type="button" data-spell="' + sp.uid + '" title="' + esc(sp.name + ' · ' + sp.desc + '（点一下看效果）') + '">' +
      '<span class="spell-ico">' + sp.icon + '</span>' +
      '<span><b>' + esc(sp.name) + '</b><br><small>' + esc(sp.desc) + '</small></span>' +
      '<span class="chip-more" aria-hidden="true">?</span>' +
    '</button>'
  ).join('');
  /* 点一下只是「看效果」，不再直接放出去——施放要在说明卡里再点一次「施放」，
     免得想先看看是什么效果，结果手一碰就用掉了。 */
  row.querySelectorAll('.spell-chip').forEach((el) => {
    el.addEventListener('click', () => {
      const sp = p.spells.find((x) => x.uid === el.dataset.spell);
      if (sp) openSpellPeek(sp, el);
    });
  });
}

function cardHtml(c, tile, showEff, blockedReason) {
  const race = RACES[c.race] || RACES.beast;
  const cost = showEff ? effectiveCost(c) : c.cost;
  const rarity = RARITY_BY_STAGE[c.stage] || 'ordinary';
  return '<button class="card' + (blockedReason ? ' is-blocked' : '') + '" type="button" data-uid="' + c.uid + '"' +
    (blockedReason ? '' : ' data-value="' + c.uid + '"') +
    (blockedReason ? ' disabled' : '') +
    ' data-rarity="' + rarity + '" style="--el-color:' + race.color + '">' +
    '<span class="card-cost">✦ ' + cost + '</span>' +
    '<span class="card-el">' + RACE_ICONS[c.race] + '</span>' +
    '<span class="card-art">' + petIconHtml(c, 'card-pet') + '</span>' +
    '<span class="card-name">' + esc(c.name) + '</span>' +
    '<span class="card-ability" title="' + esc(traitOf(c.race).desc) + '">' + race.label + ' · ' + traitLabel(c.race) + '</span>' +
    '<span class="card-stats"><span class="st">攻 <b>' + c.st + '</b></span><span class="hp">血 <b>' + c.hp + '</b></span></span>' +
    '</button>';
}

function renderItems() {
  const p = human();
  const head = '<span class="item-count">装备 ' + p.items.length + ' / ' + MAX_ITEMS + '</span>';
  const empty = p.items.length ? '' :
    '<span class="item-empty">点装备看效果 · 宝库 / 城堡补给 / 打赢夺地都能拿到</span>';
  $('#itemRow').innerHTML = head + empty + p.items.map((it) =>
    '<button class="item-chip" type="button" data-item="' + it.uid + '" title="' +
      esc(it.name + ' · ' + it.desc + '（点一下看效果）') + '">' +
      '◇ ' + esc(it.name) + '<span class="chip-more" aria-hidden="true">?</span></button>'
  ).join('');
  $$('#itemRow .item-chip').forEach((el) => {
    el.addEventListener('click', () => {
      const it = p.items.find((x) => x.uid === el.dataset.item);
      if (it) openItemPeek(it, el);
    });
  });
}

/* ============================================================
   装备 / 咒术 · 点一下就能看效果
   ------------------------------------------------------------
   装备栏、咒术栏都是一排小 chip，原来只有 title 提示（iPad 上根本看不到），
   要么等开战选装备时才看得到说明。现在点一下（手指按住松开都算）就浮出一张
   说明卡：类型、数值、克制关系、使用时机全写清楚；咒术卡里带「施放」按钮，
   点它才真的用掉——只是瞄一眼不会误放。点空白处 / Esc 关掉。
   ============================================================ */

const SPELL_WHEN = {
  self: '自己的回合，随时可用',
  tile: '自己的回合，点地图选目的地',
  opponent: '自己的回合，选一名对手',
  enemyTile: '自己的回合，点一处敌方领地',
  quiz: '只在答题弹窗里用（点「启示」按钮）'
};

let peekAnchor = null;

function peekCardEl() { return $('#peekCard'); }

function closeItemPeek() {
  const card = peekCardEl();
  if (!card || card.hidden) return;
  card.hidden = true;
  card.innerHTML = '';
  peekAnchor = null;
}

/* 浮卡定位：优先浮在点了的那枚 chip 上方，上方放不下就翻到下方，左右不越界。 */
function placeItemPeek(anchor) {
  const card = peekCardEl();
  if (!card || card.hidden) return;
  const pad = 10;
  const vw = window.innerWidth;
  const vh = window.innerHeight;
  const r = anchor && anchor.getBoundingClientRect ? anchor.getBoundingClientRect() : null;
  const w = card.offsetWidth || Math.min(320, vw - pad * 2);
  const h = card.offsetHeight || 220;
  let left = r ? r.left + r.width / 2 - w / 2 : vw / 2 - w / 2;
  let top = r ? r.top - h - 8 : vh / 2 - h / 2;
  if (top < pad && r) top = r.bottom + 8;
  left = Math.max(pad, Math.min(vw - w - pad, left));
  top = Math.max(pad, Math.min(vh - h - pad, top));
  card.style.left = Math.round(left) + 'px';
  card.style.top = Math.round(top) + 'px';
}

function showItemPeek(anchor, html) {
  const card = peekCardEl();
  if (!card) return;
  card.innerHTML = html + '<button class="peek-x" type="button" aria-label="关闭">×</button>';
  card.hidden = false;
  card.style.visibility = 'hidden';
  placeItemPeek(anchor);            // 先渲染再量尺寸
  card.style.visibility = '';
  peekAnchor = anchor || null;
  const x = card.querySelector('.peek-x');
  if (x) x.addEventListener('click', (ev) => { ev.stopPropagation(); closeItemPeek(); });
}

function toggleItemPeek(anchor, html) {
  const card = peekCardEl();
  if (card && !card.hidden && peekAnchor === anchor) { closeItemPeek(); return; }
  showItemPeek(anchor, html);
}

/* 装备说明：类型 + 每一项数值 + 一句「克什么 / 怕什么」+ 消耗规则 */
function itemPeekHtml(it) {
  const type = ITEM_TYPE_LABEL[it.type] || '道具';
  const rows = [];
  if (it.st) rows.push(['攻击', '+' + it.st]);
  if (it.hp) rows.push(['生命', '+' + it.hp]);
  if (it.scroll) rows.push(['固定伤害', it.scroll + '（无视反弹 / 无效 / 地形缓冲）']);
  if (it.reflect) rows.push(['反弹', Math.round(it.reflect * 100) + '% 受到的伤害']);
  if (it.pierce) rows.push(['贯通', '跳过地形缓冲与装备血，直扣本体']);
  if (it.nullify) rows.push(['无效化', '对方标准攻击归 0（自己也打不出伤害）']);
  if (it.first) rows.push(['先制', '先出手，对方没倒才反击']);
  return '<span class="peek-kicker">装备 · ' + type + '</span>' +
    '<b class="peek-title">' + esc(it.name) + '</b>' +
    '<p class="peek-desc">' + esc(it.desc) + '</p>' +
    (rows.length ? '<dl class="peek-facts">' + rows.map((r) =>
      '<div><dt>' + r[0] + '</dt><dd>' + r[1] + '</dd></div>').join('') + '</dl>' : '') +
    (it.hint ? '<p class="peek-hint">' + esc(it.hint) + '</p>' : '') +
    '<p class="peek-note">一次性：战斗里打出后就用掉了。开战才亮牌——攻方先亮，守方看着攻方的牌再选。</p>';
}

/* 咒术现在能不能放：能放返回空字符串，不能放返回一句原因 */
function spellBlockReason(sp) {
  if (state.gameOver) return '本局已结束';
  if (state.busy) return '正在结算，稍等';
  if (cur() && cur().ai) return '等你的回合再放';
  if (state.phase !== 'turn') return '现在不能施放';
  if (state.targeting) return '先完成当前目标选择';
  if (sp.id === 'insight') return '答题时在弹窗里点「启示」';
  return '';
}

function spellPeekHtml(sp) {
  const why = spellBlockReason(sp);
  const p = human();
  return '<span class="peek-kicker">咒术 · ' + (sp.target === 'quiz' ? '答题用' : '全局卡') + '</span>' +
    '<b class="peek-title"><i class="peek-ico">' + sp.icon + '</i>' + esc(sp.name) + '</b>' +
    '<p class="peek-desc">' + esc(sp.desc) + '</p>' +
    '<dl class="peek-facts">' +
      '<div><dt>使用时机</dt><dd>' + (SPELL_WHEN[sp.target] || '自己的回合') + '</dd></div>' +
      '<div><dt>咒术位</dt><dd>' + p.spells.length + ' / ' + MAX_SPELLS + '，用掉即消失</dd></div>' +
    '</dl>' +
    '<p class="peek-note">来源：开局 1 张 · 经过启程之门补给 · 宝库三选一。</p>' +
    '<div class="peek-actions">' +
      (why ? '<span class="peek-why">' + esc(why) + '</span>' : '') +
      '<button class="primary-btn peek-cast" type="button" data-cast="' + sp.uid + '"' +
        (why ? ' disabled' : '') + '>施放</button>' +
    '</div>';
}

function openItemPeek(it, anchor) {
  toggleItemPeek(anchor, itemPeekHtml(it));
}

function openSpellPeek(sp, anchor) {
  toggleItemPeek(anchor, spellPeekHtml(sp));
  const card = peekCardEl();
  const btn = card && card.querySelector('.peek-cast');
  if (btn) {
    btn.addEventListener('click', (ev) => {
      ev.stopPropagation();
      closeItemPeek();
      castSpell(sp.uid);
    });
  }
}

/* 点浮卡外面 / 按 Esc / 转屏 就收起来 */
document.addEventListener('pointerdown', (ev) => {
  const card = peekCardEl();
  if (!card || card.hidden) return;
  if (card.contains(ev.target)) return;
  if (peekAnchor && peekAnchor.contains && peekAnchor.contains(ev.target)) return;
  closeItemPeek();
}, true);
document.addEventListener('keydown', (ev) => {
  if (ev.key === 'Escape') closeItemPeek();
});
window.addEventListener('resize', closeItemPeek);
window.addEventListener('scroll', closeItemPeek, true);

function renderLog() {
  $('#logList').innerHTML = state.log.slice(0, 14).map((entry) =>
    '<div class="log-item ' + (entry.tone || '') + '">' + entry.text + '</div>'
  ).join('');
  renderFeed();
}

/* 棋盘里的「战讯」窄流：和右侧战报同源（state.log），取最新 14 条窄排。
   最新的一条在最上面，其余依次往下；每行最多 2 行高、超出省略，
   title 里放纯文本，鼠标停一下能看全。 */
let feedTop = null;
function renderFeed() {
  const list = $('#feedList');
  if (!list) return;
  const top = state.log[0] || null;
  /* renderAll 会频繁调到这里，最新一条没变就不重建，免得闪、也别把玩家滚动的位置弹回来 */
  if (top === feedTop && list.children.length) return;
  feedTop = top;
  const items = state.log.slice(0, 14);
  if (!items.length) { list.innerHTML = '<p class="feed-empty">暂无战讯</p>'; return; }
  list.innerHTML = items.map((entry) => {
    const tone = entry.tone ? ' is-' + entry.tone : '';
    const plain = String(entry.text).replace(/<[^>]+>/g, '');
    return '<div class="feed-row' + tone + '" title="' + plain.replace(/"/g, '&quot;') + '">' +
      entry.text + '</div>';
  }).join('');
  list.scrollTop = 0;
}

/* 新事件到达时只闪最新那一条 + 右侧那颗小绿点，别整列一起动 */
function flashFeed() {
  const list = $('#feedList');
  const rail = $('#feedRail');
  if (!list || !rail) return;
  const row = list.firstElementChild;
  if (row && row.classList.contains('feed-row')) {
    row.classList.remove('is-new');
    void row.offsetWidth;
    row.classList.add('is-new');
    list.scrollTop = 0;
  }
  rail.classList.remove('is-live');
  void rail.offsetWidth;
  rail.classList.add('is-live');
}

function renderCenter() {
  const rollBtn = $('#rollBtn');
  const p = cur();
  let kicker = '你的回合';
  let title = '掷骰启程';
  if (state.gameOver) {
    kicker = '远征结束';
    title = state.winner ? state.winner.name + ' 获胜' : '本局结束';
  } else if (p.ai) {
    kicker = '对手行动中';
    title = p.name + ' 正在召唤';
  } else if (state.busy) {
    kicker = '正在结算';
    title = '命运运转中';
  } else if (state.targeting) {
    kicker = '咒术目标';
    title = '选择目标地块';
  } else {
    kicker = state.players.filter((x) => !x.ai).length > 1 ? p.name + ' 的回合' : '你的回合';
    if (human().ready) { kicker = '回城中'; title = '返回启程之门'; }
  }
  $('#centerKicker').textContent = kicker;
  $('#centerTitle').textContent = title;
  $('#diceValue').textContent = state.dice;

  const enabled = !state.gameOver && !p.ai && !state.busy && state.phase === 'turn' && !state.targeting;
  rollBtn.disabled = !enabled;
  rollBtn.textContent = state.targeting ? '请选择目标' :
    (state.gameOver ? '远征结束' : (p.ai ? '对手行动中' : (state.busy ? '结算中…' : (state.rollBonus ? '掷骰 +' + state.rollBonus : '掷骰子'))));
}

/* ============================================================
   日志 / 提示 / 音效
   ============================================================ */

function addLog(text, tone) {
  state.log.unshift({ text, tone: tone || '' });
  if (state.log.length > 60) state.log.pop();
  renderLog();
}

function toast(text, tone) {
  const layer = $('#toastLayer');
  const el = document.createElement('div');
  el.className = 'toast ' + (tone ? 'is-' + tone : '');
  el.textContent = text;
  layer.appendChild(el);
  setTimeout(() => el.remove(), 2500);
}

/* 关键事件：桌面/平板写进棋盘右侧那条「战讯」窄流（闪一下最新一条），
   手机上台内空间不够、窄流被 CSS 收起来了，才退回浮动通知卡，保证不漏消息。 */
function notify(title, body, tone, icon) {
  const rail = $('#feedRail');
  if (rail && rail.getBoundingClientRect().width > 0) flashFeed();
  else showNotifyCard(title, body, tone, icon);
  sfx(tone === 'bad' ? 'bad' : 'coin');
}

/* 浮动通知卡（仅手机端兜底）：比 toast 醒目，用来解释「刚才到底发生了什么」 */
function showNotifyCard(title, body, tone, icon) {
  const layer = $('#notifyLayer');
  if (!layer) { toast(String(title), tone); return; }
  const el = document.createElement('div');
  el.className = 'notify-card' + (tone ? ' is-' + tone : '');
  el.innerHTML = '<span class="notify-ico" aria-hidden="true">' + (icon || '✦') + '</span>' +
    '<div class="notify-text"><b>' + title + '</b>' + (body ? '<small>' + body + '</small>' : '') + '</div>';
  layer.appendChild(el);
  while (layer.children.length > 4) layer.removeChild(layer.firstChild);
  setTimeout(() => {
    el.classList.add('is-out');
    setTimeout(() => el.remove(), 280);
  }, 3800);
}

function sfx(){} function playBgm(){} function stopBgm(){} function ensureAudio(){return false;} function updateSoundBtn(){} function renderVolumeSteps(){} function testVolume(){} function setVolumeStep(){} function applyVolume(){}

/* ============================================================
   通用对话框
   ============================================================ */

/* ── 收起面板看棋盘 ──────────────────────────────────
   弹窗是 modal，会把棋盘整个挡住。这里让玩家把面板收起来，
   先看清楚对方领地上站着什么召唤兽、什么种族、多少血，再展开继续选。
   （关闭 dialog 不会 resolve 掉挂起的 Promise，所以流程不会断。） */
state.peekDialog = null;

function showPeekBar(text) {
  const bar = $('#peekBar');
  if (!bar) return;
  if (text) $('#peekLabel').textContent = text;
  bar.hidden = false;
  document.body.classList.add('is-peeking');
  positionPeekFab();
}

/* 「展开面板」按钮：2026-11-27 起不再塞在角落（原来经常找不到），
   而是**居中压在棋盘正中**：大号发光胶囊 + 提示文字，一眼就能看到、一点就回去。 */
function positionPeekFab() {
  const bar = $('#peekBar'), board = $('#board');
  if (!bar || !board || bar.hidden) return;
  const br = board.getBoundingClientRect();
  bar.style.left = Math.round(br.left + br.width / 2) + 'px';
  bar.style.top = Math.round(br.top + br.height / 2) + 'px';
  bar.style.right = 'auto';
  bar.style.bottom = 'auto';
}
window.addEventListener('resize', positionPeekFab);

function hidePeekBar() {
  const bar = $('#peekBar');
  if (bar) bar.hidden = true;
  document.body.classList.remove('is-peeking');
  state.peekDialog = null;
}

function collapseDialog(dlg) {
  if (!dlg || !dlg.open) return;
  dlg.close();
  state.peekDialog = dlg;
  showPeekBar('面板已收起 · 点棋盘格查看守军的种族 / 攻击 / 生命，看完再展开继续');
}

function expandPeek() {
  const dlg = state.peekDialog;
  hidePeekBar();
  if (dlg && !dlg.open) dlg.showModal();
}

function togglePeek(dlg) {
  if (!dlg) return;
  if (dlg.open) collapseDialog(dlg);
  else if (state.peekDialog === dlg) expandPeek();
  else if (!dlg.open) dlg.showModal();
}

function finishChoice(value) {
  const c = choiceState;
  if (!c) return;
  choiceState = null;
  const dlg = $('#choiceDialog');
  if (dlg.open) dlg.close();
  hidePeekBar();
  c.resolve(value);
}

function showChoice(opts) {
  return new Promise((resolve) => {
    closeItemPeek();          /* 弹窗要来了，先把装备/咒术的说明卡收掉，免得关弹窗后又冒出来 */
    if (choiceState) { const old = choiceState; choiceState = null; old.resolve(null); }
    choiceState = { resolve };

    $('#choiceKicker').textContent = opts.kicker || 'CHOOSE';
    $('#choiceTitle').textContent = opts.title || '请选择';
    $('#choiceCopy').textContent = opts.copy || '';
    $('#choiceCancel').textContent = opts.cancelText || '结束本回合';
    $('#choiceCancel').disabled = !!opts.cancelDisabled;

    const body = $('#choiceBody');
    if (opts.bodyHtml) {
      body.innerHTML = opts.bodyHtml;
      body.querySelectorAll('[data-value]').forEach((el) => {
        el.addEventListener('click', () => finishChoice(el.getAttribute('data-value')));
      });
    } else {
      body.innerHTML = (opts.options || []).map((o, i) =>
        '<button class="choice-row" type="button" data-idx="' + i + '"' + (o.disabled ? ' disabled' : '') + '>' +
          '<span class="choice-icon">' + (o.icon || '✦') + '</span>' +
          '<span class="choice-text"><strong>' + o.label + '</strong>' +
          (o.detail ? '<small>' + o.detail + '</small>' : '') + '</span>' +
          '<span class="choice-arrow">→</span>' +
        '</button>'
      ).join('');
      body.querySelectorAll('.choice-row').forEach((el, i) => {
        el.addEventListener('click', () => {
          const opt = opts.options[i];
          finishChoice(opt.value != null ? opt.value : i);
        });
      });
    }
    const dlg = $('#choiceDialog');
    if (dlg.open) dlg.close();
    hidePeekBar();
    dlg.showModal();
  });
}

$('#choiceCancel') && $('#choiceCancel').addEventListener('click', () => finishChoice(null));

/* 关键弹窗不允许被 Esc 关掉：一旦关掉，等着它的 await 就永远不回来，整局冻结 */
[['choiceDialog'], ['battleDialog'], ['quizDialog']].forEach(function (entry) {
  const dlg = document.getElementById(entry[0]);
  if (!dlg) return;
  dlg.addEventListener('cancel', function (ev) {
    ev.preventDefault();
    if (dlg.id === 'choiceDialog') finishChoice(null);
    else if (dlg.id === 'battleDialog') {
      const bs = battleState;
      if (!bs || bs.phase !== 'atk') return;      // 守地迎击不能按 Esc 躲掉
      battleState = null;
      if (dlg.open) dlg.close();
      bs.resolve(null);
    }
    // quizDialog：只拦截，必须答完或等超时
  });
});

/* ── 题目 ───────────────────────────────────────────── */

function pickQuestion() {
  /* 单一题库：整池随机，不再按属性/难度筛题 */
  const pool0 = state.questions && state.questions.length ? state.questions : [];
  if (!pool0.length) return null;
  let pool = pool0.filter((q) => !state.usedQ.has(q.id));
  if (!pool.length) {
    state.usedQ.clear();
    pool = pool0.slice();
  }
  const q = pool[rand(pool.length)];
  state.usedQ.add(q.id);
  return q;
}

function renderMath(root) {
  if (!window.renderMathInElement || !root) return;
  try {
    window.renderMathInElement(root, {
      delimiters: [
        { left: '$$', right: '$$', display: true },
        { left: '$', right: '$', display: false },
        { left: '\\(', right: '\\)', display: false },
        { left: '\\[', right: '\\]', display: true }
      ],
      throwOnError: false
    });
  } catch (e) { /* 公式渲染失败不影响答题 */ }
}

/* ============================================================
   手机竖屏：推荐横过来玩 + 一键横屏（2026-11-28 / 2026-11-29）
   ------------------------------------------------------------
   召唤师是横版棋盘，手机竖着看棋盘被压得很小、题目选项也窄。
   触屏竖屏时：顶栏出现「⟳ 横屏」按钮，棋盘上再提示一次。
   点按钮 → 先问外层学生入口（/student/）把内嵌 iframe 转成横屏视口；
   不在学生入口里（直接开本页）→ 依次试全屏 + 屏幕方向锁定；
   都不支持（典型是 iPhone）→ 弹说明让学生关掉竖屏锁定、手动横过来。
   ============================================================ */
const ROTATE_TIP_KEY = 'rc-demo.summoner.rotatetip.v1';

function isTouchDevice() {
  try {
    return (navigator.maxTouchPoints || 0) > 0 || 'ontouchstart' in window ||
      window.matchMedia('(pointer: coarse)').matches;
  } catch (e) {
    return false;
  }
}

function portraitNow() {
  try {
    return window.matchMedia('(orientation: portrait)').matches;
  } catch (e) {
    return window.innerHeight >= window.innerWidth;
  }
}

/* 触屏 + 竖着拿 + 没在全屏里：才需要横屏入口（电脑、横屏都不显示） */
function shouldOfferRotate() {
  return isTouchDevice() && portraitNow() && !document.fullscreenElement;
}

function rotateTipDismissed() {
  try { return sessionStorage.getItem(ROTATE_TIP_KEY) === '1'; } catch (e) { return false; }
}

let rotateTipTimer = 0;
/* 父页面（学生入口）是否已经把本页 iframe 转成横屏 */
let parentLandscape = false;

function hideRotateTip(dismiss) {
  const el = $('#rotateTip');
  if (el) {
    el.classList.remove('is-on');
    clearTimeout(rotateTipTimer);
    rotateTipTimer = setTimeout(() => { el.hidden = true; }, 240);
  }
  if (dismiss) {
    try { sessionStorage.setItem(ROTATE_TIP_KEY, '1'); } catch (e) { /* 忽略 */ }
  }
}

/* 父页面（学生入口）是不是正把我们转成横屏视口。
   状态消息可能在本页监听器挂上之前就发出、也可能没送到，所以再兜一层判断：
   「父页面自己是竖屏、我们的视口却是横屏」只可能是父页面转的。 */
function inPseudoLandscape() {
  if (!inIframe()) return false;
  try {
    return window.parent.innerWidth < window.parent.innerHeight && !portraitNow();
  } catch (e) {
    return false;
  }
}

function parentLandscapeNow() {
  return parentLandscape || inPseudoLandscape();
}

/* 自己开的「全屏 + 方向锁」（独立打开、外层没有学生入口时才走这条路）。
   有的手机全屏被拒绝、方向锁却生效了，所以用一个自己的标记兜住。 */
let selfRotate = false;

/* 现在是不是处在横屏模式：父页面转的，或自己全屏 / 方向锁 */
function rotateModeActive() {
  return parentLandscapeNow() || selfRotate || !!document.fullscreenElement;
}

/* 顶栏按钮只在「触屏竖屏」出现；转横屏 / 进全屏后隐藏。
   父页面横屏时改显示「退出横屏」；横屏期间左下角再常驻一个不随滚动消失的退出按钮。 */
function updateRotateAffordance() {
  const btn = $('#rotateBtn');
  if (btn) btn.hidden = !shouldOfferRotate() || parentLandscapeNow();
  const exitBtn = $('#rotateExitBtn');
  if (exitBtn) exitBtn.hidden = !parentLandscapeNow();
  const floatBtn = $('#rotateFloatBtn');
  if (floatBtn) floatBtn.hidden = !rotateModeActive();
}

/* 退出横屏：父页面转的就让父页面还原；自己全屏 + 方向锁的就退全屏、解锁 */
async function exitLandscape() {
  if (parentLandscapeNow()) {
    parentLandscape = false;
    updateRotateAffordance();
    try {
      window.parent.postMessage({ type: 'summoner:landscape', value: false }, location.origin);
    } catch (e) { /* 不在 iframe 里就什么都不用做 */ }
    return;
  }
  selfRotate = false;
  try {
    if (document.fullscreenElement && document.exitFullscreen) await document.exitFullscreen();
  } catch (e) { /* 退全屏失败就继续试解锁 */ }
  try {
    if (screen.orientation && typeof screen.orientation.unlock === 'function') screen.orientation.unlock();
  } catch (e) { /* 不支持就算了 */ }
  updateRotateAffordance();
  maybeShowRotateTip();
}

function maybeShowRotateTip() {
  const el = $('#rotateTip');
  if (!el) return;
  /* 有弹窗（新手引导 / 准备页 / 答题卡）时先不弹：那些弹窗在 top layer，
     提示条会被遮罩盖住，反而像闪烁；等进棋盘（或弹窗关掉）再提醒 */
  if (document.querySelector('dialog[open]')) return;
  if (!shouldOfferRotate() || rotateTipDismissed()) { hideRotateTip(false); return; }
  el.hidden = false;
  requestAnimationFrame(() => el.classList.add('is-on'));
  clearTimeout(rotateTipTimer);
  /* 不常驻：12 秒后自己收起来；顶栏的「⟳ 横屏」一直在 */
  rotateTipTimer = setTimeout(() => hideRotateTip(false), 12000);
}

function inIframe() {
  try { return !!(window.parent && window.parent !== window); } catch (e) { return false; }
}

/* 问外层学生入口能不能把 iframe 转成横屏；父页面收到后回 ack（400ms 没回就当不支持） */
function askParentLandscape() {
  if (!inIframe()) return Promise.resolve(false);
  return new Promise((resolve) => {
    let settled = false;
    let timer = 0;
    function finish(ok) {
      if (settled) return;
      settled = true;
      clearTimeout(timer);
      window.removeEventListener('message', onMessage);
      resolve(!!ok);
    }
    function onMessage(event) {
      if (event.origin !== location.origin) return;
      const data = event.data || {};
      if (data.type === 'summoner:landscape:ack') finish(!!data.ok);
    }
    window.addEventListener('message', onMessage);
    timer = setTimeout(() => finish(false), 400);
    try {
      window.parent.postMessage({ type: 'summoner:landscape' }, location.origin);
    } catch (e) {
      finish(false);
    }
  });
}

function showRotateHelp() {
  const dlg = $('#rotateHelpDialog');
  if (dlg && !dlg.open) dlg.showModal();
}

async function enterLandscape() {
  hideRotateTip(true);
  if (await askParentLandscape()) {
    parentLandscape = true;
    updateRotateAffordance();
    toast('已横屏 · 棋盘和题目都更宽');
    return;
  }
  /* 独立打开（或外层不支持）：先全屏，再锁横屏 */
  selfRotate = true;
  updateRotateAffordance();
  try {
    if (!document.fullscreenElement && document.documentElement.requestFullscreen) {
      await document.documentElement.requestFullscreen({ navigationUI: 'hide' });
    }
  } catch (e) { /* 不允许全屏就继续试转屏 */ }
  let locked = false;
  try {
    if (screen.orientation && typeof screen.orientation.lock === 'function') {
      await screen.orientation.lock('landscape');
      locked = true;
    }
  } catch (e) { /* iPhone / 桌面不支持自动转屏 */ }
  updateRotateAffordance();
  setTimeout(() => {
    if (!portraitNow()) {
      toast(locked ? '已横屏 · 想退出就按手机返回键' : '已横屏全屏 · 想退出就按手机返回键');
    } else {
      showRotateHelp();
    }
  }, 350);
}

/* BKT 题的题干/选项直接来自题库原文，和题包不一样：里面会有 Word 导入留下的
   「数学段之外」的 LaTeX（\textit{x}、\triangle、\fillin、\begin{tabular}…），
   直接 esc 出去学生就会看到一串反斜杠。这里只对 $...$ 之外做一层降级：
   \textit/\textbf 变斜体/加粗、符号命令变真符号、环境与 \item 收干净；
   $...$ 里面原样交给 KaTeX（题包题完全不受影响，它们本来就没有这些命令）。 */
const RICH_SYMBOLS = {
  triangle: '△', angle: '∠', circ: '°', bigcirc: '○', pm: '±', times: '×', div: '÷',
  cdot: '·', le: '≤', leq: '≤', ge: '≥', geq: '≥', neq: '≠', lt: '<', gt: '>',
  quad: ' ', qquad: '  ', hline: '', cdots: '…', ldots: '…', prime: '′'
};

/* LaTeX 表格（\begin{tabular}…）在纯文本里没法排成真表格：降级成「格 ｜ 格」逐行，
   至少比一屏 `&`、`\\`、`\hline` 可读。 */
function tabularToText(segment) {
  return segment.replace(/\\begin\{tabular\}\{[^{}]*\}([\s\S]*?)\\end\{tabular\}/g, function (match, body) {
    return body.replace(/\\hline|\\cline\{[^{}]*\}/g, '')
      .split(/\\\\/)
      .map(function (row) {
        /* 这一段是在 esc() 之后跑的，行内分隔符已经是 &amp;，两种都要能切 */
        var cells = row.split(/&amp;|&/).map(function (cell) {
          return cell.replace(/\\multicolumn\{[^{}]*\}\{[^{}]*\}\{([^{}]*)\}/g, '$1').trim();
        }).filter(function (cell) { return cell.length > 0; });
        return cells.join(' ｜ ');
      })
      .filter(function (row) { return row.trim().length > 0; })
      .join('<br>');
  });
}

function plainLatexSegment(segment) {
  return segment
    .replace(/\\begin\{[^{}]*\}/g, '')
    .replace(/\\end\{[^{}]*\}/g, '')
    .replace(/\\item\s*/g, '· ')
    .replace(/\\textbf\s*\{([^{}]*)\}/g, '<strong>$1</strong>')
    .replace(/\\(?:textit|emph)\s*\{([^{}]*)\}/g, '<em>$1</em>')
    .replace(/\\(?:text|textrm|textsf|texttt|textnormal)\s*\{([^{}]*)\}/g, '$1')
    .replace(/\\fillin(?:cm)?/g, '＿＿')
    .replace(/\\([A-Za-z]+)/g, function (match, name) {
      return Object.prototype.hasOwnProperty.call(RICH_SYMBOLS, name) ? RICH_SYMBOLS[name] : match;
    })
    .replace(/\\\\/g, '<br>');
}

function escRich(value) {
  /* 顺序很重要：先整体转义 → 再把整段 tabular 降级（表格跨 $..$ 单元格，
     拆开数学段就认不全了）→ 最后按 $..$ 拆分，数学段原样交给 KaTeX */
  const escaped = esc(String(value == null ? '' : value));
  const withTables = tabularToText(escaped);
  const prepared = withTables.split(/(\$\$[\s\S]*?\$\$|\$[^$]*\$)/).map(function (part, index) {
    return index % 2 === 1 ? part : plainLatexSegment(part);
  }).join('');
  return prepared.replace(/!\[[^\]]*\]\(([^)]+)\)/g, function (match, url) {
    return '<img class="quiz-img" src="' + url.replace(/&amp;/g, '&') + '" alt="">';
  });
}

/* 每题限时按「正在答题的这名真人」各自的时间算（同屏多人时互不影响） */
function quizSecondsOf(p) {
  const v = Number(p && p.quizSeconds);
  if (Number.isFinite(v) && v >= 10) return v;
  return Math.max(10, Number(state.config.quizSeconds) || 45);
}

async function askQuestion(opts) {
  closeItemPeek();
  const who = cur();
  let q = opts.question || null;
  if (!q && state.bkt.enabled && who && !who.ai && bktNameOfPlayer(who)) {
    q = await bktTakeQuestion(who);
  }
  if (!q) q = pickQuestion();
  if (!q) return { correct: false, timedOut: false, q: null };
  return new Promise((resolve) => {
    const seconds = quizSecondsOf(who);
    quizState = { q, resolve, answered: false, seconds, timer: null, opts, startedAt: Date.now(), insightUsed: false, insightMode: false };

    const badge = $('#quizEl');
    badge.textContent = '题';
    badge.style.setProperty('--qc', '#e0b45c');
    const diffLabel = ['简单', '中等', '困难'][Math.max(0, Math.min(2, (q.diff || 2) - 1))];
    $('#quizContext').textContent = (who && !who.ai ? who.name + ' · ' : '') + (opts.context || '答题');
    $('#quizDiff').textContent = diffLabel + (q.kp ? ' · ' + q.kp : '');
    const qImages = (q.images || []).map((src) => '<img class="quiz-img" src="' + esc(src) + '" alt="">').join('');
    $('#quizStem').innerHTML = escRich(q.stem) + qImages;
    $('#quizFeedback').hidden = true;
    $('#quizFeedback').className = 'quiz-feedback';
    $('#quizContinue').hidden = true;
    $('#quizOptions').innerHTML = q.options.map((opt, i) =>
      '<button class="quiz-option" type="button" data-i="' + i + '">' +
        '<span class="letter">' + String.fromCharCode(65 + i) + '</span><span>' + escRich(opt) + '</span>' +
      '</button>'
    ).join('');
    $('#quizOptions').classList.remove('is-verifying');
    $('#quizOptions').querySelectorAll('.quiz-option').forEach((btn) => {
      btn.addEventListener('click', () => {
        if (quizState && quizState.insightMode && !quizState.answered) {
          verifyOption(Number(btn.dataset.i));
          return;
        }
        submitAnswer(Number(btn.dataset.i));
      });
    });

    $('#quizTimer').textContent = seconds;
    $('#quizTimer').parentElement.classList.remove('is-urgent');
    $('#quizProgress').style.width = '100%';
    $('#quizProgress').parentElement.classList.remove('is-urgent');
    const insightBtn = $('#quizInsight');
    const hasInsight = !!who && !who.ai && who.spells.some((sp) => sp.id === 'insight');
    insightBtn.hidden = !hasInsight;
    insightBtn.disabled = false;
    insightBtn.textContent = '✧ 启示 · 验证一个选项';

    renderMath($('#quizStem'));
    renderMath($('#quizOptions'));
    resetQuizReport();
    const qdlg = $('#quizDialog');
    if (qdlg.open) qdlg.close();
    qdlg.showModal();
    const startedAt = quizState.startedAt;
    quizState.timer = setInterval(() => {
      if (!quizState || quizState.answered) return;
      const left = Math.max(0, seconds - (Date.now() - startedAt) / 1000);
      quizState.seconds = left;
      $('#quizTimer').textContent = Math.ceil(left);
      $('#quizProgress').style.width = (left / seconds) * 100 + '%';
      if (left <= 10) {
        $('#quizTimer').parentElement.classList.add('is-urgent');
        $('#quizProgress').parentElement.classList.add('is-urgent');
      }
      if (left <= 0) submitAnswer(-1);
    }, 100);
  });
}

function submitAnswer(index) {
  const qs = quizState;
  if (!qs || qs.answered) return;
  if (qs.removedIndex != null && index === qs.removedIndex) return;
  /* BKT 题的答案不在浏览器里，交给题库服务判（同时写回学情） */
  if (qs.q && qs.q.bkt) { bktSubmitAnswer(qs, index); return; }
  qs.answered = true;
  qs.chosen = index;
  clearInterval(qs.timer);
  applyAnswerResult(qs, index, index === qs.q.answer);
}

/* 判定结果统一落到界面：两条路径（题包本地判 / BKT 服务端判）共用 */
function applyAnswerResult(qs, index, correct, opts) {
  const options = opts || {};
  qs.correct = correct;
  const who = state.players[state.current];
  if (correct && who) who.correct = (who.correct || 0) + 1;

  const correctIndex = Number(qs.q.answer);
  $('#quizOptions').querySelectorAll('.quiz-option').forEach((btn, i) => {
    btn.disabled = true;
    if (!options.hideCorrect && i === correctIndex) btn.classList.add('is-correct');
    else if (i === index) btn.classList.add('is-wrong');
    else btn.classList.add('is-dim');
  });

  const fb = $('#quizFeedback');
  fb.hidden = false;
  fb.className = 'quiz-feedback' + (correct ? '' : ' is-wrong');
  const answerText = correctIndex >= 0 && correctIndex <= 3 ? String.fromCharCode(65 + correctIndex) : '—';
  const head = correct
    ? '答对了！'
    : (index < 0 ? '时间到，按答错处理。' : '这次没有答对。') +
      ' 正确答案是 <b>' + answerText + '</b>。';
  fb.innerHTML = head + ((state.config.showExplain !== false && qs.q.explain) ? '<br>' + esc(qs.q.explain) : '');
  renderMath(fb);

  const cont = $('#quizContinue');
  cont.hidden = false;
  cont.textContent = correct ? '继续 →' : '收下结果 →';
  cont.focus();

  sfx(correct ? 'ok' : 'bad');
}

/* BKT 题：先把「正在判定」写进答题卡，等服务端返回后再落结果 */
async function bktSubmitAnswer(qs, index) {
  qs.answered = true;
  qs.chosen = index;
  clearInterval(qs.timer);
  $('#quizOptions').querySelectorAll('.quiz-option').forEach((btn) => { btn.disabled = true; });
  const tip = $('#quizFeedback');
  tip.hidden = false;
  tip.className = 'quiz-feedback';
  tip.textContent = '正在按学情判定…';
  const who = state.players[state.current];
  const review = !!(qs.opts && qs.opts.review);
  const feedback = await bktAnswer(who, qs.q, index, review);
  if (!feedback) {
    /* 网络没连上：不能把整局卡死。按没答对继续，不标正确项。 */
    tip.className = 'quiz-feedback is-wrong';
    tip.textContent = '判定没有连上题库服务，这道题先按没答对算。';
    applyAnswerResult(qs, index, false, { hideCorrect: true });
    return;
  }
  const correctIndex = Number(feedback.correctIndex);
  qs.q.answer = Number.isFinite(correctIndex) && correctIndex >= 0 ? correctIndex : -1;
  /* 解析开头的「D\n\n」是答案行，界面已经在上面写了「正确答案是 D」，这里去掉避免重复 */
  if (feedback.explanation) qs.q.explain = String(feedback.explanation).replace(/^[A-DＡ-Ｄ]\s*\n+/, '');
  applyAnswerResult(qs, index, !!feedback.correct);
}

/* ============================================================
   题目报错（2026-11-30）
   ------------------------------------------------------------
   老师口径：圣谱召唤师也要能报错，而且**答前、答后都能点**。
   报错类型固定四种：多图/缺图、乱码、选项不对、其他。
   报名时把当前题的文字/选项/图片快照一起带上，老师端即使之后
   题库改过题，也能看到学生当时看到的那道题。
   ============================================================ */
const QUIZ_REPORT_TYPES = {
  image_missing: '多图 / 缺图',
  garbled: '乱码',
  option_wrong: '选项不对',
  other: '其他'
};

function setReportStatus(text, tone) {
  const el = $('#quizReportStatus');
  if (!el) return;
  el.textContent = text || '';
  el.className = 'quiz-report-status' + (tone ? ' is-' + tone : '');
}

function resetQuizReport() {
  const panel = $('#quizReportPanel');
  const btn = $('#quizReportBtn');
  if (panel) {
    panel.hidden = true;
    panel.classList.remove('is-submitted');
  }
  if (btn) {
    btn.disabled = false;
    btn.textContent = '⚑ 题目报错';
    btn.setAttribute('aria-expanded', 'false');
    btn.classList.remove('is-open');
  }
  document.querySelectorAll('input[name="quizReportType"]').forEach((input) => {
    input.checked = false;
    input.disabled = false;
  });
  const desc = $('#quizReportDesc');
  if (desc) { desc.value = ''; desc.disabled = false; }
  const submit = $('#quizReportSubmit');
  if (submit) { submit.disabled = false; submit.textContent = '提交报错'; }
  setReportStatus('');
  if (quizState) {
    quizState.reportRequestId = '';
    quizState.reportSubmitting = false;
    quizState.reportSubmitted = false;
  }
}

function toggleQuizReport() {
  const panel = $('#quizReportPanel');
  const btn = $('#quizReportBtn');
  if (!panel || !btn || btn.disabled) return;
  const open = panel.hidden;
  panel.hidden = !open;
  btn.setAttribute('aria-expanded', open ? 'true' : 'false');
  btn.classList.toggle('is-open', open);
  if (open) {
    const first = panel.querySelector('input[name="quizReportType"]');
    if (first) first.focus();
  }
}

/* 类型或说明改了，就换一个请求编号：避免上次超时其实已入账时，
   新内容撞上旧编号被服务端判成「同一请求内容不一致」 */
function invalidateReportRequest() {
  if (quizState && !quizState.reportSubmitting && !quizState.reportSubmitted) {
    quizState.reportRequestId = '';
  }
}

async function submitQuizReport(event) {
  if (event) event.preventDefault();
  const qs = quizState;
  const q = qs && qs.q;
  if (!qs || !q || qs.reportSubmitting || qs.reportSubmitted) return;
  const typeInput = document.querySelector('input[name="quizReportType"]:checked');
  if (!typeInput || !QUIZ_REPORT_TYPES[typeInput.value]) {
    setReportStatus('先选一个报错类型', 'bad');
    return;
  }
  const descEl = $('#quizReportDesc');
  const submit = $('#quizReportSubmit');
  const who = state.players[state.current];
  const isBkt = !!(q.bkt && q.bkt.practiceId);
  qs.reportRequestId = qs.reportRequestId ||
    ('sqr-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8));
  const body = {
    clientRequestId: qs.reportRequestId,
    type: typeInput.value,
    description: descEl ? String(descEl.value || '').trim().slice(0, 2000) : '',
    studentName: who && !who.ai ? String(who.name || '').slice(0, 40) : '',
    source: isBkt ? 'bkt' : 'bank',
    practiceId: isBkt ? String(q.bkt.practiceId) : '',
    questionId: isBkt ? String(q.bkt.questionId) : String(q.id == null ? '' : q.id),
    bankId: isBkt ? '' : String(state.bankId || (state.customBank ? 'custom' : '')),
    context: String((qs.opts && qs.opts.context) || '').slice(0, 120),
    stem: String(q.stem == null ? '' : q.stem).slice(0, 6000),
    options: (Array.isArray(q.options) ? q.options : []).slice(0, 8).map((v) => String(v).slice(0, 2000)),
    images: (Array.isArray(q.images) ? q.images : []).slice(0, 20).map((v) => String(v).slice(0, 500))
  };
  qs.reportSubmitting = true;
  if (submit) { submit.disabled = true; submit.textContent = '提交中…'; }
  setReportStatus('正在提交报错…', '');
  try {
    const res = await fetch(BKT_API + '/question-reports', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(body),
      credentials: 'same-origin'
    });
    let data = null;
    try { data = await res.json(); } catch (e) { data = null; }
    if (!res.ok) {
      const detail = data && data.detail;
      const message = detail && (detail.message || detail.code)
        ? (detail.message || detail.code)
        : ('提交失败（HTTP ' + res.status + '）');
      throw new Error(String(message));
    }
    qs.reportSubmitted = true;
    qs.reportSubmitting = false;
    const panel = $('#quizReportPanel');
    if (panel) panel.classList.add('is-submitted');
    document.querySelectorAll('input[name="quizReportType"]').forEach((input) => { input.disabled = true; });
    if (descEl) descEl.disabled = true;
    if (submit) submit.textContent = '已提交 ✓';
    const btn = $('#quizReportBtn');
    if (btn) btn.textContent = '⚑ 已报错';
    setReportStatus('已提交，老师会看到这条报错。', 'good');
    toast('题目报错已提交，谢谢！', 'good');
    sfx('ok');
  } catch (err) {
    qs.reportSubmitting = false;
    if (submit) { submit.disabled = false; submit.textContent = '提交报错'; }
    setReportStatus('提交失败：' + (err && err.message ? err.message : '网络不通，稍后再试'), 'bad');
  }
}

function continueQuiz() {
  const qs = quizState;
  if (!qs || !qs.answered) return;
  quizState = null;
  const dlg = $('#quizDialog');
  if (dlg.open) dlg.close();

  const p = state.players[state.current];
  if (p && !p.ai && qs.q) {
    state.stats.attempts.push({
      qid: qs.q.id,
      diff: qs.q.diff,
      correct: !!qs.correct,
      chosen: typeof qs.chosen === 'number' ? qs.chosen : -1,
      ms: Math.max(0, Date.now() - qs.startedAt),
      context: qs.opts.context || '答题',
      playerId: p ? p.id : 0,
      playerName: p ? p.name : '',
      playerAi: !!(p && p.ai),
      q: qs.q
    });
    if (!qs.correct) { qs.q.__chosen = qs.chosen; addWrong(qs.q); }
    renderLabels();
  }
  qs.resolve({ correct: !!qs.correct, chosen: qs.chosen, q: qs.q });
}

/* 启示（2026-11-30 老师口径）：不再自动排除一个错项，改成「你点哪个选项，
   就告诉你它对不对」——用在没把握的题上，等于一次确认机会。 */
function useInsight() {
  const qs = quizState;
  if (!qs || qs.answered || qs.insightUsed) return;
  const p = actor();
  const idx = p.spells.findIndex((sp) => sp.id === 'insight');
  if (idx < 0) { toast('没有可用的启示'); return; }
  qs.insightMode = true;
  const opts = $('#quizOptions');
  if (opts) opts.classList.add('is-verifying');
  const btn = $('#quizInsight');
  if (btn) {
    btn.disabled = true;
    btn.textContent = '✧ 正在验证：点一个选项';
  }
  toast('启示：点一个选项，告诉你它对不对');
  sfx('click');
}

async function verifyOption(index) {
  const qs = quizState;
  if (!qs || qs.answered || !qs.insightMode || qs.verifying) return;
  const p = actor();
  qs.verifying = true;          /* 防止连点两次把两张启示都吃掉 */
  const idx = p.spells.findIndex((sp) => sp.id === 'insight');
  if (idx < 0) { toast('没有可用的启示'); return; }
  let correct = false;
  if (qs.q.bkt) {
    /* BKT 题的答案不在浏览器里，交给题库服务判「这个选项对不对」 */
    const verdict = await bktVerify(qs.q, index);
    if (verdict == null) { qs.verifying = false; toast('启示没能连上题库服务，稍后再试', 'bad'); return; }
    correct = verdict;
  } else {
    correct = index === Number(qs.q.answer);
  }
  p.spells.splice(idx, 1);
  qs.insightUsed = true;
  qs.insightMode = false;
  state.stats.spellsCast += 1;
  const options = $('#quizOptions').querySelectorAll('.quiz-option');
  const btn = options[index];
  if (btn) {
    btn.classList.add(correct ? 'is-verified-right' : 'is-verified-wrong');
    const tag = document.createElement('span');
    tag.className = 'verify-tag';
    tag.textContent = correct ? '✓ 这个选项正确' : '✗ 这个选项不对';
    btn.appendChild(tag);
    if (!correct) btn.disabled = true;       /* 确认是错的，直接划掉 */
  }
  $('#quizOptions').classList.remove('is-verifying');
  const iBtn = $('#quizInsight');
  if (iBtn) { iBtn.textContent = '✧ 启示已用'; iBtn.disabled = true; }
  toast(correct ? '启示：这个选项是对的' : '启示：这个选项是错的', correct ? 'good' : 'bad');
  sfx(correct ? 'ok' : 'bad');
  renderSpells();
}

/* ============================================================
   回合流程
   ============================================================ */

function startTurn() {
  if (state.gameOver) return;
  state.phase = 'turn';
  state.busy = false;
  state.targeting = null;
  const p = cur();
  /* 同屏多人：轮到谁，界面（手牌/资源/法力之证）就切到谁 */
  if (!p.ai) {
    const switched = state.viewerId !== p.id;
    state.viewerId = p.id;
    if (switched && state.players.filter((x) => !x.ai).length > 1) {
      toast('轮到 ' + p.name + ' · 每题 ' + p.quizSeconds + ' 秒', 'good');
    }
  }
  state.tiles.forEach((t) => {
    if (t.kind === 'land' && t.owner === p.id && t.sealedUntil && t.sealedUntil <= state.turn) t.sealedUntil = 0;
  });
  /* 开局那一回合手上的 5 张就是自己选的卡，不再抽第 6 张（见 dealStartingHand） */
  let drew = null;
  const skippedDraw = !!p.skipFirstDraw;
  if (skippedDraw) p.skipFirstDraw = false;
  else drew = drawCard(p);
  /* 手牌槽（召唤兽 + 迷雾卡）满了 / 被迷雾顶爆时抽不到新卡：当场说清楚怎么救 */
  const handTotal = p.hand.length + ((p.curses && p.curses.length) || 0);
  if (!skippedDraw && !drew && !p.ai && handTotal >= MAX_HAND) {
    setTimeout(() => toast(handTotal > MAX_HAND
      ? '手牌已超上限（' + handTotal + ' / ' + MAX_HAND + '，迷雾卡顶出来的）：这回合抽不到新卡，先弃一张召唤兽或净化迷雾'
      : '手牌槽已满（' + handTotal + ' / ' + MAX_HAND + '）：这回合抽不到新卡，点一张手牌 →「弃掉这张」腾位置', 'bad'), 700);
  }
  renderAll();
  saveGame();
  if (p.ai) {
    setTimeout(aiTakeTurn, 420);
  }
}

async function onRoll() {
  if (state.gameOver || state.busy || cur().ai || state.phase !== 'turn') return;
  state.busy = true;
  state.phase = 'rolling';
  renderCenter();

  const bonus = state.rollBonus || 0;
  state.rollBonus = 0;
  const fixed = Number(state.fixedDice) || 0;
  state.fixedDice = 0;
  const face = fixed || Math.min(8, 1 + rand(6) + bonus);
  if (fixed) addLog('<b>你</b> 的疾风咒生效，这一掷指定为 <b>' + fixed + '</b> 点。');
  else if (bonus) addLog('<b>你</b> 的疾风咒生效，掷骰 +' + bonus + '。');
  await animateDice(face, false);
  tickFogOnRoll(cur());
  await movePlayer(face, false);
  if (state.gameOver) return;

  await playerLanding();
  if (state.gameOver) return;

  await sleep(220);
  endTurn();
}

function diceValueEl() { return $('#diceValue'); }

async function animateDice(face, fast) {
  const dice = $('#dice');
  dice.classList.add('rolling');
  const steps = fast ? 5 : 8;
  for (let i = 0; i < steps; i++) {
    diceValueEl().textContent = 1 + rand(6);
    sfx('dice');
    await sleep(fast ? 45 : 65);
  }
  diceValueEl().textContent = face;
  dice.classList.remove('rolling');
  state.dice = face;
  sfx('dice-settle');
}

async function movePlayer(steps, fast) {
  const p = cur();
  for (let s = 0; s < steps; s++) {
    if (state.gameOver) return;
    const cands = state.nexts[p.pos] || [];
    let next = cands[0];
    if (cands.length > 1) {
      next = await pickBranch(p.pos, cands, p.ai, fast);
      if (next == null) return;
    }
    if (next == null || state.tiles[next] == null) return;
    p.pos = next;
    renderBoard();
    renderSummoners();
    sfx('move');
    await sleep(fast ? 150 : 240);
    if (p.pos === 0 && s < steps - 1) {
      castleBonus(p);
      renderAll();
      if (p.ready) { endGame(p, '历练归来，返回启程之门'); return; }
      await sleep(fast ? 120 : 220);
    }
    /* 经过法力之证就算「解封」——这是历练路上的收获，不需要特意停留 */
    const passTile = state.tiles[p.pos];
    if (passTile && passTile.kind === 'proof' && (p.proofs || 0) < PROOFS_NEEDED) {
      await passProof(p, s < steps - 1);
      if (state.gameOver) return;
    }
  }
  renderAll();
}

/* 途经法力之证：答对即收入囊中 */
async function passProof(p, passing) {
  if (!p || state.gameOver) return;
  if ((p.proofs || 0) >= PROOFS_NEEDED) return;
  if (p.ai) {
    const a = await aiAnswer(p, '途中解封法力之证', 2);
    if (a.correct) {
      p.proofs = (p.proofs || 0) + 1;
      addLog('<b>' + p.name + '</b> 途中解封了法力之证（' + p.proofs + '/' + PROOFS_NEEDED + '）。', 'bad');
      answerBonus(p);
      checkReady(p);
      renderAll();
    }
    return;
  }
  if (!passing) return;   // 停在证上由 proofLanding 处理
  toast('途中遇到法力之证');
  sfx('step');
  const res = await askQuestion({ context: '途中解封法力之证' });
  if (res.correct) {
    p.proofs = (p.proofs || 0) + 1;
    addLog('<b>你</b> 途中解封了法力之证（' + p.proofs + '/' + PROOFS_NEEDED + '）。', 'good');
    toast('法力之证 +1（' + p.proofs + '/' + PROOFS_NEEDED + '）', 'good');
    sfx('evolve');
    answerBonus(p);
    checkReady(p);
    renderAll();
  } else {
    addCurse(res.q);
    addLog('这次没能解封路边的符文。', 'bad');
    renderAll();
  }
}

/* 岔路口：走外环（地厚、路远）还是走捷径（地薄、路近） */
async function pickBranch(from, cands, isAI, fast) {
  /* AI 简化：剩的步数多、或已经进回城状态就走捷径，否则走外环 */
  if (isAI) {
    const ai = cur();
    const iWantFast = ai.ready || Math.random() < 0.45;
    const shortcutIdx = cands.find((i) => state.tiles[i] && state.tiles[i].shortcut);
    if (iWantFast && shortcutIdx != null) {
      addLog('<b>' + ai.name + '</b> 拐进了捷径。');
      await sleep(fast ? 120 : 200);
      return shortcutIdx;
    }
    addLog('<b>' + ai.name + '</b> 沿外环继续。');
    await sleep(fast ? 100 : 180);
    return cands[0];
  }

  const opts = cands.map((idx) => {
    const t = state.tiles[idx];
    const shortcut = !!t.shortcut;
    return {
      value: String(idx),
      icon: shortcut ? '≫' : '◯',
      label: shortcut ? '抄捷径 · ' + t.name : '沿外环 · ' + t.name,
      detail: shortcut
        ? '直插对岸，少走 4 格；但这条路上全是薄地，收不到什么租'
        : '绕外环，地厚、有珍稀地，但要多走 4 格'
    };
  });
  const pick = await showChoice({
    kicker: 'CROSSROAD',
    title: '岔路口',
    copy: '前面的路分开了：抄捷径能快回城，绕外环能占好地。走哪边？',
    options: opts,
    cancelText: '沿外环走'
  });
  if (pick == null) return cands[0];
  return Number(pick);
}

/* 经过启程之门（2026-11-30 老师口径）：
   不再白送周回魔力、也不再白送装备——城堡改成「补给站」：
   经过只抽一张生灵卡；**停在**城堡可以用 100 魔力买一件装备或一张咒术。 */
function castleBonus(p) {
  drawCard(p);
}

/* 城堡商店：踩到启程之门时开，100 魔力换一件装备或一张咒术（自己挑）。 */
async function castleShop(p) {
  const itemsFull = (p.items || []).length >= MAX_ITEMS;
  const spellsFull = (p.spells || []).length >= MAX_SPELLS;
  const canPay = p.cash >= CASTLE_SHOP_COST;
  if (!canPay || (itemsFull && spellsFull)) {
    if (itemsFull && spellsFull) addLog('<b>' + p.name + '</b> 的装备位和咒术位都满了，没在城门买东西。');
    return;
  }
  const pick = await showChoice({
    kicker: 'GATE',
    title: '启程之门 · 补给',
    copy: '城门内的商人只收魔力：' + CASTLE_SHOP_COST + ' 魔力换一件装备或一张咒术。\n你现有 ' +
      p.cash + ' 魔力；装备 ' + p.items.length + ' / ' + MAX_ITEMS + '，咒术 ' + p.spells.length + ' / ' + MAX_SPELLS + '。',
    options: [
      { value: 'item', icon: '◇', label: '买一件装备',
        detail: itemsFull ? '装备位已满' : '花 ' + CASTLE_SHOP_COST + ' 魔力，自己挑一件',
        disabled: itemsFull || !canPay },
      { value: 'spell', icon: '✧', label: '买一张咒术',
        detail: spellsFull ? '咒术位已满' : '花 ' + CASTLE_SHOP_COST + ' 魔力，自己挑一张',
        disabled: spellsFull || !canPay }
    ],
    cancelText: '不买 · 离开'
  });
  if (pick === 'item') {
    const it = await pickItemForPlayer(p, '启程之门 · 买装备');
    if (it) {
      spendMagic(p, CASTLE_SHOP_COST, '在启程之门买下装备「' + it.name + '」');
      p.items.push(it);
      toast('买下装备：' + it.name, 'good');
    }
  } else if (pick === 'spell') {
    const sp = await pickSpellForPlayer(p, '启程之门 · 买咒术');
    if (sp) {
      spendMagic(p, CASTLE_SHOP_COST, '在启程之门买下咒术「' + sp.name + '」');
      p.spells.push(sp);
      toast('买下咒术：' + sp.name, 'good');
    }
  } else {
    addLog('<b>' + p.name + '</b> 没有在启程之门买东西。');
  }
  renderAll();
}

/* 城堡补给：装备没满先给装备，装备满了给咒术，都满了折算成魔力。
   这样「转一圈」就有稳定的装备/咒术来源，不至于整局手上只有一张。 */
function supplyGift(p, label) {
  if (p.items.length < MAX_ITEMS) {
    const it = drawItem(p);
    if (it && !p.ai) toast(label + '：获得装备「' + it.name + '」', 'good');
    return it;
  }
  if (p.spells.length < MAX_SPELLS) {
    const sp = drawSpell(p);
    if (sp && !p.ai) toast(label + '：获得咒术「' + sp.name + '」', 'good');
    return sp;
  }
  gain(p, 120, label + '（装备与咒术已满，折算魔力）');
  return null;
}

/* 秘藏宝库：装备 / 咒术 / 魔力 三选一 */
async function vaultLanding() {
  const p = cur();
  const itemFull = p.items.length >= MAX_ITEMS;
  const spellFull = p.spells.length >= MAX_SPELLS;
  const pick = await showChoice({
    kicker: 'VAULT',
    title: '秘藏宝库 · ' + state.tiles[p.pos].name,
    copy: '宝库里躺着几种东西，只能带走一样。\n装备是战斗里的暗牌（攻守都能用），咒术是改变规则的全局卡。',
    options: [
      { value: 'item', icon: '◇', label: '拿一件装备',
        detail: itemFull ? '装备栏已满（' + MAX_ITEMS + ' / ' + MAX_ITEMS + '），先拿去用掉再来'
          : '随机一件战斗道具 · 装备栏 ' + p.items.length + ' / ' + MAX_ITEMS,
        disabled: itemFull },
      { value: 'spell', icon: '✧', label: '拿一张咒术',
        detail: spellFull ? '咒术位已满（' + MAX_SPELLS + ' / ' + MAX_SPELLS + '）'
          : '随机一张咒术 · 咒术位 ' + p.spells.length + ' / ' + MAX_SPELLS,
        disabled: spellFull },
      { value: 'cash', icon: '◈', label: '换成 120 魔力', detail: '直接进账，最稳，但什么也没得到' }
    ],
    cancelText: '空手离开'
  });
  if (pick === 'item') {
    const it = drawItem(p);
    toast('获得装备「' + it.name + '」', 'good');
    sfx('coin');
  } else if (pick === 'spell') {
    const sp = drawSpell(p);
    toast('获得咒术「' + sp.name + '」', 'good');
    sfx('summon');
  } else if (pick === 'cash') {
    gain(p, 120, '变卖了一件藏品');
  } else {
    addLog('你离开了宝库，什么也没拿。');
  }
  renderAll();
}

function endTurn() {
  if (state.gameOver) return;
  state.busy = false;
  state.current = (state.current + 1) % state.players.length;
  if (state.current === 0) state.round += 1;
  state.turn += 1;

  if (state.turn >= state.config.maxTurns) {
    const best = state.players.slice().sort((a, b) => totalMagic(b) - totalMagic(a))[0];
    endGame(best, '回合耗尽，按总魔力结算');
    return;
  }
  saveGame();
  startTurn();
}

/* ============================================================
   落点结算
   ============================================================ */

async function playerLanding() {
  const p = cur();
  const tile = state.tiles[p.pos];
  if (tile.kind === 'castle') {
    castleBonus(p);
    addLog('你回到启程之门，休整完毕。');
    if (p.ready) { endGame(p, '历练归来，返回启程之门'); return; }
    if (totalMagic(p) >= state.config.target && (p.proofs || 0) < PROOFS_NEEDED) {
      toast('总魔力够了，但还差 ' + (PROOFS_NEEDED - (p.proofs || 0)) + ' 枚法力之证', 'bad');
    }
    await castleShop(p);
    return;
  }
  if (tile.kind === 'spring') { gain(p, 120, '饮下魔力泉水'); return; }
  if (tile.kind === 'vault') { await vaultLanding(); return; }
  if (tile.kind === 'tax') { await taxLanding(); return; }
  if (tile.kind === 'stair') { await stairLanding(); return; }
  if (tile.kind === 'sprint') { await sprintLanding(); return; }
  if (tile.kind === 'proof') { await proofLanding(); return; }
  if (tile.kind === 'chapel') { await chapelLanding(); return; }
  if (tile.kind === 'wager') { await wagerLanding(); return; }
  if (tile.kind === 'land') {
    if (tile.owner == null) await summonLanding(tile);
    else if (tile.owner === p.id) await ownLanding(tile);
    else await enemyLanding(tile);
  }
}

/* 法力之证：历练的凭证，集齐才能回城交差 */
async function proofLanding() {
  const p = cur();
  if ((p.proofs || 0) >= PROOFS_NEEDED) { await proofSpellLanding(p); return; }
  const pick = await showChoice({
    kicker: 'PROOF',
    title: '法力之证',
    copy: '石台上的符文仍在发光。答对这道题，就能把它收进囊中。\n你已持有 ' + (p.proofs || 0) + ' / ' + PROOFS_NEEDED + ' 枚。',
    options: [
      { value: 'accept', icon: '◈', label: '触碰符文', detail: '答对得 1 枚法力之证（回城交差用）' },
      { value: 'skip', icon: '·', label: '不解封', detail: '直接离开' }
    ],
    cancelText: '离开'
  });
  if (pick !== 'accept') { addLog('<b>' + p.name + '</b> 没有解开符文。'); return; }
  const res = await askQuestion({ context: '收取法力之证' });
  if (res.correct) {
    p.proofs = (p.proofs || 0) + 1;
    addLog('<b>' + p.name + '</b> 收取了法力之证（' + p.proofs + '/' + PROOFS_NEEDED + '）。', 'good');
    toast('法力之证 +1（' + p.proofs + '/' + PROOFS_NEEDED + '）', 'good');
    sfx('evolve');
    answerBonus(p);
    checkReady(p);
    renderAll();
  } else {
    addCurse(res.q);
    addLog('符文没有回应，这次没能拿到法力之证。', 'bad');
    renderAll();
  }
}

/* 法证集齐后再落到法证（2026-11-30 老师口径）：不再白给 200 魔力，
   改为答对一道题、任选一张咒术带走。每处符文本局只能取一次，
   取过 / 咒术位已满就折算 80 魔力——既保留这块地的价值，也不会被
   「传送门 → 法证 → 再选传送门」刷成无限咒术。 */
async function proofSpellLanding(p) {
  const tile = state.tiles[p.pos];
  if (tile.proofSpellGiven) {
    addLog('<b>' + p.name + '</b> 这处法证的咒文已经被取走，符文化作 80 魔力。');
    gain(p, 80, '沉静的法力之证');
    return;
  }
  if ((p.spells || []).length >= MAX_SPELLS) {
    addLog('<b>' + p.name + '</b> 咒术位已满，这处法证化作 80 魔力。');
    gain(p, 80, '多余的法力之证');
    return;
  }
  const pick = await showChoice({
    kicker: 'PROOF',
    title: '法力之证 · 解封咒文',
    copy: '你已经集齐 ' + PROOFS_NEEDED + ' 枚法证，回城交差不需要它了。\n这处符文还压着一段咒文：答对这道题，就能任选一张咒术带走（每处符文本局只解封一次）。',
    options: [
      { value: 'accept', icon: '✧', label: '解封咒文', detail: '答对后任选一张咒术 · 咒术位 ' + p.spells.length + ' / ' + MAX_SPELLS },
      { value: 'skip', icon: '·', label: '先不动它', detail: '直接离开' }
    ],
    cancelText: '离开'
  });
  if (pick !== 'accept') { addLog('<b>' + p.name + '</b> 没有解封法证上的咒文。'); return; }
  const res = await askQuestion({ context: '法证 · 解封咒文' });
  if (res.correct) {
    const spell = await pickSpellForPlayer(p, '法证 · 任选一张咒术');
    if (spell) {
      tile.proofSpellGiven = true;
      p.spells.push(spell);
      addLog('<b>' + p.name + '</b> 解开了法证上的咒文，获得咒术「' + spell.name + '」。', 'good');
      toast('获得咒术：' + spell.name, 'good');
      sfx('summon');
    }
    answerBonus(p);
    checkReady(p);
    renderAll();
  } else {
    addCurse(res.q);
    addLog('咒文没有回应，这次没能取走咒术。', 'bad');
    renderAll();
  }
}

/* 圣堂：远路上的试炼。2026-11-30 老师口径：不再给圣徽，通过后可从全部装备里
   任选一件带走（装备位满了就折算 120 魔力，不让这块地变成死格）。 */
async function chapelLanding() {
  const p = cur();
  if ((p.items || []).length >= MAX_ITEMS) {
    addLog('<b>' + p.name + '</b> 的装备位满了（' + MAX_ITEMS + ' 件），圣堂的祝福化作 120 魔力。');
    gain(p, 120, '圣堂的祝福');
    return;
  }
  const pick = await showChoice({
    kicker: 'CHAPEL',
    title: '圣堂',
    copy: '守殿人打开宝库：答对经文，就能从全部装备里任选一件带走。\n装备位 ' +
      (p.items || []).length + ' / ' + MAX_ITEMS + '。',
    options: [
      { value: 'accept', icon: '❈', label: '接受试炼', detail: '答对后任选一件装备' },
      { value: 'skip', icon: '·', label: '暂不参拜', detail: '直接离开' }
    ],
    cancelText: '离开'
  });
  if (pick !== 'accept') { addLog('<b>' + p.name + '</b> 没有参拜圣堂。'); return; }
  const res = await askQuestion({ context: '圣堂试炼' });
  if (res.correct) {
    const item = await pickItemForPlayer(p, '圣堂 · 任选一件装备');
    if (item) {
      p.items.push(item);
      addLog('<b>' + p.name + '</b> 通过圣堂试炼，获得装备「' + item.name + '」。', 'good');
      toast('获得装备：' + item.name, 'good');
      sfx('summon');
    } else {
      addLog('<b>' + p.name + '</b> 通过圣堂试炼，但没有挑装备。');
    }
    answerBonus(p);
    checkReady(p);
    renderAll();
  } else {
    addCurse(res.q);
    addLog('圣堂试炼未通过，装备没有授予。', 'bad');
    renderAll();
  }
}

/* 风险押注（2026-11-30）：从大富翁的「风险押注」格搬过来。
   三档押注金先交出去：答对拿回双倍（净赚押注额），答错押金不退。
   押注金额限制在现金之内，不让人押到破产。 */
async function wagerLanding() {
  const p = cur();
  const stakes = WAGER_STAKES.filter((v) => v <= p.cash);
  if (!stakes.length) {
    addLog('<b>' + p.name + '</b> 想押注，但连 ' + WAGER_STAKES[0] + ' 魔力都拿不出来。');
    toast('魔力不足 ' + WAGER_STAKES[0] + '，押不了注', 'bad');
    return;
  }
  const pick = await showChoice({
    kicker: 'WAGER',
    title: '风险押注 · 先押注再答题',
    copy: '押注金先交出去：答对拿回双倍（净赚押注额），答错押注金不退。\n你现有 ' + p.cash + ' 魔力。',
    options: stakes.map((v) => ({
      value: String(v), icon: '◈',
      label: '押 ' + v + ' 魔力',
      detail: '答对净赚 ' + v + ' · 答错损失 ' + v
    })),
    cancelText: '不押注 · 离开'
  });
  if (pick == null) { addLog('<b>' + p.name + '</b> 没有押注。'); return; }
  const stake = Number(pick);
  if (!(stake > 0) || stake > p.cash) return;
  spendMagic(p, stake, '押注 ' + stake + ' 魔力');
  const res = await askQuestion({ context: '风险押注 · 押 ' + stake });
  if (res.correct) {
    gain(p, stake * 2, '押注命中（押 ' + stake + ' 赢 ' + stake + '）');
    answerBonus(p);
    checkReady(p);
  } else {
    addCurse(res.q);
    addLog('<b>' + p.name + '</b> 押注失败，' + stake + ' 魔力没有拿回来。', 'bad');
    toast('押注失败 · 损失 ' + stake + ' 魔力', 'bad');
  }
  renderAll();
}

/* 贡金哨卡：答对免贡，答错缴贡金 */
async function taxLanding() {
  const p = cur();
  const pick = await showChoice({
    kicker: 'TRIBUTE',
    title: '贡金哨卡 · 盘查',
    copy: '哨兵把你的行囊拦下：答对这道题就放行，不用交贡金；答错或放弃，都得留下 ' + TAX_AMOUNT + ' 魔力。',
    options: [
      { value: 'accept', icon: '⌁', label: '接受盘查', detail: '答对免贡 · 答错 -' + TAX_AMOUNT + ' 魔力' },
      { value: 'decline', icon: '·', label: '直接交贡金', detail: '放弃答题，支付 ' + TAX_AMOUNT + ' 魔力' }
    ],
    cancelText: '交贡金离开'
  });
  if (pick !== 'accept') {
    payTax(p, TAX_AMOUNT, '放弃盘查');
    return;
  }
  const res = await askQuestion({ context: '贡金盘查' });
  if (res.correct) {
    addLog('<b>你</b> 答出了哨兵的题，免交贡金。', 'good');
    answerBonus(p);
  } else {
    addCurse(res.q);
    payTax(p, TAX_AMOUNT, '盘查未通过');
  }
  renderAll();
}

function payTax(p, amount, reason) {
  const due = Math.min(amount, Math.max(0, p.cash));
  p.cash -= due;
  addLog('<b>' + p.name + '</b> ' + reason + '，交出贡金 ' + due + ' 魔力。', 'bad');
  if (p && !p.ai && due > 0) notify('贡金 −' + due, reason + '：向贡金哨卡交出 ' + due + ' 魔力', 'bad', '⌁');
  checkReady(p);
  sfx('bad');
  renderAll();
}

/* 连珠符阵：连答最多三题，符文逐格点亮、奖励递增；答错只熄阵，已点亮的魔力全部保留 */
async function sprintLanding() {
  const p = cur();
  const total = SPRINT_REWARDS.reduce((a, b) => a + b, 0);
  const pick = await showChoice({
    kicker: 'COMBO',
    title: '连珠符阵',
    copy: '一圈符文随吟诵依次亮起：连续答对最多 ' + SPRINT_REWARDS.length + ' 题，奖励依次 +' +
      SPRINT_REWARDS.join(' / +') + ' 魔力，全对共 +' + total + '。中途答错，符阵熄灭、这次到此为止，但已经点亮的魔力全部保留，不会倒扣。',
    options: [
      { value: 'accept', icon: '✶', label: '踏入符阵', detail: '连答 ' + SPRINT_REWARDS.length + ' 题，最多 +' + total + ' 魔力' },
      { value: 'decline', icon: '·', label: '绕开符阵', detail: '直接离开' }
    ],
    cancelText: '离开'
  });
  if (pick !== 'accept') { addLog('你绕开了连珠符阵。'); return; }

  let pot = 0;
  let lit = 0;
  for (let step = 0; step < SPRINT_REWARDS.length; step++) {
    const res = await askQuestion({ context: '连珠符阵 · 第 ' + (step + 1) + ' 题' });
    if (!res.correct) {
      addCurse(res.q);
      addLog('<b>你</b> 在第 ' + (step + 1) + ' 题答错，连珠符阵熄灭了（已点亮 ' + lit + ' / ' + SPRINT_REWARDS.length + ' 格）。', 'bad');
      toast('符阵熄灭，已点亮的 ' + pot + ' 魔力仍然保留', 'bad');
      break;
    }
    pot += SPRINT_REWARDS[step];
    lit = step + 1;
    answerBonus(p);
    sfx('summon');
    toast('第 ' + lit + ' 格符文亮起：+' + SPRINT_REWARDS[step] + ' 魔力', 'good');
    renderAll();
  }
  if (pot > 0) gain(p, pot, '连珠符阵 · 点亮 ' + lit + ' 格');
  renderAll();
}

/* 叠响圣坛：每答对一题回响叠一层，奖励翻倍；随时可以收手。
   机制与课堂大富翁的「翻倍阶梯」一致，数值按本作的经济压低了一档。 */
async function stairLanding() {
  const p = cur();
  const pick = await showChoice({
    kicker: 'ECHO',
    title: '叠响圣坛',
    copy: '圣坛上的回响晶壁一层层叠起来：第 1 题 +' + STAIR_POTS[0] + ' 魔力，之后每答对一题回响加倍 ' +
      STAIR_POTS.join(' → ') + '。每题之后你可以「收手」拿走已叠的回响，或继续叠；继续后答错，本次回响散尽（不扣已有魔力）。',
    options: [
      { value: 'accept', icon: '◈', label: '开始叠响', detail: '最高 +' + STAIR_POTS[STAIR_POTS.length - 1] + ' 魔力' },
      { value: 'decline', icon: '·', label: '不碰圣坛', detail: '直接离开' }
    ],
    cancelText: '离开'
  });
  if (pick !== 'accept') { addLog('你绕开了叠响圣坛。'); return; }

  let pot = 0;
  for (let step = 0; step < STAIR_POTS.length; step++) {
    const res = await askQuestion({ context: '叠响圣坛 · 第 ' + (step + 1) + ' 层' });
    if (!res.correct) {
      addCurse(res.q);
      addLog('<b>你</b> 在第 ' + (step + 1) + ' 层答错，圣坛的回响散尽了。', 'bad');
      toast('回响散去，本次没有奖励', 'bad');
      renderAll();
      return;
    }
    pot = STAIR_POTS[step];
    answerBonus(p);
    if (step === STAIR_POTS.length - 1) break;
    const next = await showChoice({
      kicker: 'ECHO',
      title: '回响已叠 ' + pot + ' 魔力',
      copy: '现在收手，' + pot + ' 魔力到手；继续叠响，答对可拿到 ' + STAIR_POTS[step + 1] + '，答错则本次回响全部散尽。',
      options: [
        { value: 'stop', icon: '✔', label: '收手，拿走 ' + pot, detail: '稳稳落袋 ' + pot + ' 魔力' },
        { value: 'go', icon: '◈', label: '继续叠响', detail: '答对可拿 ' + STAIR_POTS[step + 1] + ' 魔力' }
      ],
      cancelText: '收手'
    });
    if (next !== 'go') break;
  }
  if (pot > 0) gain(p, pot, '叠响圣坛奖励');
  addLog('<b>你</b> 在叠响圣坛上共得到 ' + pot + ' 魔力。', 'good');
  renderAll();
}

/* 先祖回响：每答对一题，先祖的记忆回响一次，赐下魔力 */
function answerBonus(p) {
  gain(p, CORRECT_BONUS, '先祖回响');
}

/* 守军情报卡：把对方守卫的种族 / 攻 / 血 / 特性摊开给玩家看，
   这是「先看情报、再选卡」的关键——以前这些信息只能从棋盘小字里瞟一眼。 */
function defenderIntelHtml(tile) {
  const c = tile && tile.creature;
  if (!c) return '';
  const race = RACES[c.race] || RACES.beast;
  const beats = RACE_BEATS[c.race];
  const beatenBy = Object.keys(RACE_BEATS).find((k) => RACE_BEATS[k] === c.race);
  const chain = humanChainDefenseOf(tile);
  const shownName = chain ? chain.names.join(' + ') : c.name;
  const shownAtk = chain ? chain.atk : creatureSt(c);
  const shownHp = chain ? chain.hp : c.hpCur;
  const heavy = traitOf(c.race).key === 'heavy';
  const atkText = heavy
    ? shownAtk + '（' + heavyFormulaText(shownAtk, 0) + '）'
    : String(shownAtk);
  return '<div class="intel">' +
      petIconHtml(c, 'intel-pet') +
      '<div class="intel-title">守军 · ' + esc(shownName) +
        '<small>' + (TIER_LABEL[tile.tier] || '普通') + '领地 · Lv.' + (c.stage || 1) + '</small></div>' +
      '<div class="intel-stats">' +
        '<span>种族 <b style="color:' + race.color + '">' + race.label + '</b></span>' +
        '<span>攻击 <b>' + atkText + '</b></span>' +
        '<span>生命 <b>' + shownHp + '</b></span>' +
        '<span title="' + esc(traitOf(c.race).desc) + '">特性 <b>' + traitLabel(c.race) + '</b></span>' +
      '</div>' +
      (chain ? '<div class="intel-chain">⚔ 人形连锁 ' + chain.indices.length + ' 块：' + esc(chain.names.join(' + ')) +
        ' 合兵守土（攻击、生命相加）</div>' : '') +
      '<div class="intel-race">' + race.label +
        (beats ? ' 克 <span class="up">' + RACES[beats].label + '</span>' : '') +
        (beatenBy ? '，被 <span class="down">' + RACES[beatenBy].label + '</span> 克' : '') +
        ' · 守方主人还握着暗牌道具，开战才揭晓</div>' +
      '<div class="intel-terrain' + (c.terrainMatch ? ' is-match' : '') + '">地形：' +
        (terrainOf(tile) ? terrainOf(tile).label : '无') +
        (c.terrainMatch ? ' · 同族共鸣，战斗缓冲 +15%、过路费 +15%' : ' · 非同族，无地形加成') +
      '</div>' +
    '</div>';
}

/* 裸装预判（含种族特性 强打/先制/复生/黏体/连锁/回复，但不算双方装备）。
   装备是开战中才亮的暗牌，可能翻盘，所以这里只给「裸装基准」。 */
function outlookFor(card, tile) {
  try {
    return computeBattle(card, tile, null, null, false);
  } catch (e) {
    return null;
  }
}

function cardPickerHtml(cards, tile, opts) {
  opts = opts || {};
  const isInvasion = !!(tile && tile.creature) && opts.intel !== false;
  const tr = terrainOf(tile);
  const owner = opts.player || actor();
  const rows = cards.map((c) => {
    const hitTerrain = terrainMatchOf(c.race, tile);
    const gate = summonGateOf(owner, c);
    let verdict = '';
    if (!gate.ok) {
      verdict = '<span class="pick-verdict is-block">部署前提未满足：' + gate.short + '</span>';
    } else if (isInvasion) {
      const r = outlookFor(c, tile);
      if (r) {
        if (r.winner === 'attacker') verdict = '<span class="pick-verdict is-win">裸装可破 · 剩 ' + r.aHp + ' 血</span>';
        else if (r.winner === 'draw') verdict = '<span class="pick-verdict is-even">裸装同归于尽</span>';
        else verdict = '<span class="pick-verdict is-lose">裸装打不过 · 对方剩 ' + Math.max(1, r.dHp) + ' 血</span>';
      }
    } else {
      verdict = hitTerrain
        ? '<span class="pick-verdict is-terrain">地形缓冲 +15%</span>'
        : '<span class="pick-verdict is-plain">无地形加成</span>';
    }
    return '<div class="pick-item' + (gate.ok ? '' : ' is-blocked') + '">' +
      cardHtml(c, tile, true, gate.ok ? '' : gate.short) + verdict + '</div>';
  }).join('');
  const terrainNote = tr
    ? '此地地形「' + tr.label + '」，是 ' + RACES[tr.race].label + '的地形：同族守卫在此获得地形缓冲（战斗 +15% 生命、该地过路费 +15%；卷轴/贯通可绕过缓冲）。' +
      (isInvasion ? '攻方同族也吃这 15% 生命加成。' : '')
    : '';
  const gateNote = '部署前提：2 阶需名下已有 1 只同族召唤兽；3 阶需已有 2 只同族召唤兽（例：先召唤「学徒」，才能召唤「剑士」）。灰掉的卡就是还没满足前提。';
  const hint = isInvasion
    ? '预判是「双方都不装装备」的基准（已算地形共鸣与种族特性）。开战时攻方先亮装备、守方看着应对——武器/厚甲/反弹盾都可能翻盘，这就是博弈。' + gateNote
    : '点一张召唤兽卡 · 答对一题即可占领。' + terrainNote + gateNote;
  return (isInvasion ? defenderIntelHtml(tile) : '') +
    '<div class="pick-cards">' + rows + '</div>' +
    (isInvasion && terrainNote ? '<p class="pick-hint">' + terrainNote + '</p>' : '') +
    '<p class="pick-hint">' + hint + '</p>';
}

async function summonLanding(tile) {
  const p = cur();
  const affordable = p.hand.filter((c) => effectiveCost(c) <= p.cash);
  if (!affordable.length) {
    addLog('手牌中没有付得起的召唤兽，只能结束回合。', 'bad');
    toast('没有可召唤的召唤兽');
    return;
  }
  const summonable = affordable.filter((c) => summonGateOf(p, c).ok);
  const value = await showChoice({
    kicker: 'SUMMON',
    title: '召唤 · ' + tile.name,
    copy: '无主之地在等待它的守护者。选一只召唤兽、答对一道题就能占领。\n' +
      '答对：扣召唤费 + 这张卡离手（它变成地上的守卫了）。答错：卡回手牌、不扣钱，只是白跑一趟。' +
      (summonable.length ? '' : '\n⚠ 手牌里没有满足部署前提的卡：2 阶要先有 1 只同族召唤兽，3 阶要先有 2 只同族召唤兽。'),
    bodyHtml: cardPickerHtml(affordable, tile, { player: p }),
    cancelText: '放弃召唤'
  });
  if (!value) { addLog('你放弃了这次召唤。'); return; }

  const card = p.hand.find((c) => c.uid === value);
  if (!card) return;

  const res = await askQuestion({ context: '召唤 · ' + tile.name });
  if (!res.correct) {
    addLog('召唤失败，<b>' + card.name + '</b> 回到了手牌。', 'bad');
    toast('召唤失败，答错了', 'bad');
    addCurse(res.q);
    return;
  }

  p.cash -= effectiveCost(card);
  removeCard(p, card.uid);
  tile.owner = p.id;
  tile.level = card.stage;
  tile.creature = makeCreature(card, tile);
  addLog('<b>你</b> 在「' + tile.name + '」召唤了 <b>' + card.name + '</b>，领地建立。', 'good');
  sfx('summon');
  toast('召唤成功：' + card.name, 'good');
  answerBonus(p);
  checkReady(p);
  renderAll();
}

async function ownLanding(tile) {
  const p = cur();
  const upCost = Math.round(BASE_VALUE[tile.tier] * 0.5);
  const c = tile.creature;
  const canEvolve = c && !!CREATURES.find((x) => x.chain === c.chain && x.stage === (c.stage || 1) + 1);
  const nextCard = canEvolve ? CREATURES.find((x) => x.chain === c.chain && x.stage === (c.stage || 1) + 1) : null;
  const evolveGate = canEvolve ? evolveGateOf(p, tile, nextCard) : { ok: false, short: '' };
  const options = [];
  if (canEvolve) {
    options.push({
      value: 'upgrade',
      icon: '▲',
      label: '进化召唤兽（' + upCost + ' 魔力）',
      detail: !evolveGate.ok ? '部署前提：' + evolveGate.short
        : '答对一题，' + c.name + ' → ' + nextCard.name + '，过路费提高',
      disabled: p.cash < upCost || !evolveGate.ok
    });
  }
  if (c && c.hpCur < creatureHpMax(c)) {
    options.push({
      value: 'rest',
      icon: '✚',
      label: '让召唤兽休整',
      detail: '恢复 40% 最大 HP（当前 ' + c.hpCur + ' / ' + creatureHpMax(c) + '）'
    });
  }
  options.push({ value: 'leave', icon: '·', label: '结束本回合', detail: '不做任何事' });

  const pick = await showChoice({
    kicker: 'DOMAIN',
    title: '我的领地 · ' + tile.name,
    copy: '进化的召唤兽更强、过路费更高；被打伤的召唤兽会一直带着伤守地。',
    options,
    cancelText: '结束'
  });

  if (pick === 'rest' && c) {
    c.hpCur = Math.min(creatureHpMax(c), c.hpCur + Math.round(creatureHpMax(c) * 0.4));
    addLog('<b>你</b> 让「' + c.name + '」休整，HP 恢复到 ' + c.hpCur + '。');
    sfx('ok');
    renderAll();
    return;
  }
  if (pick === 'upgrade' && canEvolve) {
    const res = await askQuestion({ context: '进化 · ' + tile.name });
    if (res.correct) {
      p.cash -= upCost;
      const evolved = evolveCreature(tile);
      tile.level = evolved.stage;
      addLog('<b>你</b> 把「' + tile.name + '」的召唤兽进化成 <b>' + evolved.name + '</b>（' + (RARITY_LABEL[RARITY_BY_STAGE[evolved.stage]] || '') + '）。', 'good');
      toast('进化成功：' + evolved.name, 'good');
      sfx('summon');
      answerBonus(p);
      checkReady(p);
      renderAll();
    } else {
      addLog('进化失败，召唤兽保持原样。', 'bad');
      addCurse(res.q);
    }
  }
}

async function enemyLanding(tile) {
  const p = cur();
  const owner = state.players[tile.owner];
  const toll = computeToll(tile);
  const def = tile.creature;
  const invadable = p.hand.filter((c) => effectiveCost(c) <= p.cash);
  const options = [
    {
      value: 'pay',
      icon: '◈',
      label: '支付过路费 ' + toll + ' 魔力',
      detail: '把钱付给 ' + owner.name + '，结束本回合'
    }
  ];
  if (invadable.length) {
    options.push({
      value: 'invade',
      icon: '⚑',
      label: '挑战守卫',
      detail: '答对一题后与「' + (def ? def.name : '守卫') + '」交战，胜利即可夺地'
    });
  }
  const options2 = options.slice();
  const pick = await showChoice({
    kicker: 'INVASION',
    title: '敌方领地 · ' + tile.name,
    copy: '守卫：' + (def ? def.name + ' · 生命 ' + def.hpCur + ' / 攻击 ' + creatureSt(def) + ' · ' + (RACES[def.race] || {}).label : '无') +
      ' · 过路费 ' + toll + '（连锁 ' + chainLength(tile.i) + '）',
    options: options2,
    cancelText: '支付过路费离开'
  });

  if (pick === 'invade') {
    const value = await showChoice({
      kicker: 'INVASION',
      title: '派出侵略的召唤兽',
      copy: '答对一题才能进入战斗；答错仍要支付过路费、但卡不消耗。\n' +
        '打赢：卡离手、地归你。打输：卡留下、付过路费。种族共鸣：占优 ×1.3，吃亏 ×0.8。',
      bodyHtml: cardPickerHtml(invadable, tile),
      cancelText: '取消侵略'
    });
    if (value) {
      const card = p.hand.find((c) => c.uid === value);
      const res = await askQuestion({ context: '侵略 · ' + tile.name });
      if (!res.correct) {
        addLog('侵略失败 —— 答题未通过，仍需支付过路费。', 'bad');
        addCurse(res.q);
        payToll(p, owner, toll, tile);
        renderAll();
        return;
      }
      answerBonus(p);
      const invCost = effectiveCost(card);
      p.cash -= invCost;
      addLog('<b>你</b> 消耗 ' + invCost + ' 魔力，派出「' + card.name + '」发动侵略。');
      const battle = await showBattle({ card, tile, toll });
      if (!battle) { p.cash += invCost; payToll(p, owner, toll, tile); renderAll(); return; }
      applyBattle(tile, p, card, battle.result);
      renderAll();
      return;
    }
  }

  payToll(p, owner, toll, tile);
  renderAll();
}

function payToll(p, owner, toll, tile) {
  let due = toll;
  if (tile && tile.sealedUntil && tile.sealedUntil > state.turn) due = 0;
  if (p.ward) {
    due = Math.ceil(due / 2);
    p.ward = false;
    addLog('<b>' + p.name + '</b> 的荆棘结界生效，过路费减半。');
  }
  const amount = Math.min(due, Math.max(0, p.cash));
  p.cash -= amount;
  if (owner) owner.cash += amount;
  if (due === 0) {
    addLog('<b>' + (owner ? owner.name : '城堡') + '</b> 的领地处于封印中，本次不收取过路费。');
    if (owner && !owner.ai) notify('领地封印生效', '「' + tile.name + '」本轮不收过路费', 'good', '⊘');
  } else {
    addLog('<b>' + p.name + '</b> 向 <b>' + (owner ? owner.name : '城堡') + '</b> 支付「' + tile.name + '」过路费 ' + amount + '。', 'bad');
    /* 通知卡：把「为什么扣钱 / 为什么进账」讲清楚，不用再下滚看战报 */
    if (owner && !owner.ai && amount > 0) {
      notify('收到过路费 +' + amount,
        p.ai
          ? p.name + ' 答错了题，向你支付「' + tile.name + '」的过路费 ' + amount + ' 魔力'
          : p.name + ' 经过你的「' + tile.name + '」，付给你 ' + amount + ' 魔力',
        'good', '⌁');
    } else if (!p.ai && amount > 0) {
      notify('支付过路费 −' + amount,
        '「' + tile.name + '」是 ' + (owner ? owner.name : '城堡') + ' 的领地，交给对方 ' + amount + ' 魔力',
        'bad', '⌁');
    }
  }
  checkReady(owner);
  checkReady(p);
  sfx('bad');
}

/* ============================================================
   战斗
   ============================================================ */

function raceCounter(aRace, dRace) {
  if (RACE_BEATS[aRace] === dRace) return RACE_COUNTER_WIN;
  if (RACE_BEATS[dRace] === aRace) return RACE_COUNTER_LOSE;
  return 1;
}

/* 分层 HP 扣血：L={buf,armor,core}。
   standard 先扣缓冲→装备血→本体；scroll 跳过缓冲、扣装备血→本体；pierce 跳过缓冲+装备血、直扣本体。 */
function applyLayers(L, dmg, kind) {
  if (dmg <= 0) return;
  if (kind === 'standard') {
    const b = Math.min(L.buf, dmg); L.buf -= b; dmg -= b;
    const a = Math.min(L.armor, dmg); L.armor -= a; dmg -= a;
    L.core -= dmg;
  } else if (kind === 'scroll') {
    const a = Math.min(L.armor, dmg); L.armor -= a; dmg -= a;
    L.core -= dmg;
  } else {
    L.core -= dmg;
  }
}

/* 强打算式（UI 用）：20 → 「20×1.5=30」；装了 +30 武器 → 「(20+30)×1.5=75」 */
function heavyFormulaText(base, bonus) {
  const b = Math.round(base) || 0;
  const add = Math.round(bonus || 0);
  const total = b + add;
  const left = add ? '(' + b + '+' + add + ')' : String(b);
  return left + '×1.5=' + Math.round(total * 1.5);
}


function computeBattle(card, tile, item, defItem, defenderHadItems) {
  const def = tile.creature;
  const aItemHp = (item && item.hp) ? item.hp : 0;
  if (!def) {
    const aMax0 = card.hp + aItemHp;
    return { winner: 'attacker', aHp: aMax0, aMax: aMax0, aCoreMax: card.hp, dCoreMax: 1,
      dHp: 0, dMax: 0, dBuf: 0, lines: ['领地无人防守。'], steps: [], trace: [], order: 'none',
      aFirst: false, dFirst: false, chain: null, chainCount: 0, chainNames: '' };
  }

  const chainDef = humanChainDefenseOf(tile);
  const dName = chainDef ? chainDef.names.join(' + ') : def.name;
  const aScroll = (item && item.scroll) ? item.scroll : 0;
  const dScroll = (defItem && defItem.scroll) ? defItem.scroll : 0;
  const aNull = !!(item && item.nullify);
  const dNull = !!(defItem && defItem.nullify);
  const aTrait = traitOf(card.race);
  const dTrait = traitOf(def.race);
  const aPierce = !!(item && item.pierce);
  const dPierce = !!(defItem && defItem.pierce);
  const aReflect = (item && item.reflect) ? item.reflect : 0;
  const dReflect = (defItem && defItem.reflect) ? defItem.reflect : 0;
  const aFirst = aTrait.key === 'first' || !!(item && item.first);
  const dFirst = dTrait.key === 'first' || !!(defItem && defItem.first);
  const aHeavy = aTrait.key === 'heavy';
  const dHeavy = dTrait.key === 'heavy';
  const aSticky = dTrait.key === 'sticky';   // 守方黏体：攻方打过来的伤害打折
  const dSticky = aTrait.key === 'sticky';   // 攻方黏体：守方反击的伤害打折
  const counterA = raceCounter(card.race, def.race);
  const counterD = raceCounter(def.race, card.race);

  const aItemSt = (item && item.st) ? item.st : 0;
  const dItemSt = (defItem && defItem.st) ? defItem.st : 0;
  const aBaseSt = card.st;
  const dBaseSt = chainDef ? chainDef.atk : Math.round(def.baseSt);
  const aStRaw = aScroll ? aScroll : (aNull ? 0 : aBaseSt + aItemSt);
  const dStRaw = dScroll ? dScroll : (dNull ? 0 : dBaseSt + dItemSt);
  const dmgA = aScroll ? aScroll : Math.round(Math.round(aStRaw * counterA) * (aHeavy ? 1.5 : 1));
  const dmgD = dScroll ? dScroll : Math.round(Math.round(dStRaw * counterD) * (dHeavy ? 1.5 : 1));
  const aKind = aScroll ? 'scroll' : (aPierce ? 'pierce' : 'standard');
  const dKind = dScroll ? 'scroll' : (dPierce ? 'pierce' : 'standard');

  const dBuf = terrainBufferOf(def);
  const dItemHp = (defItem && defItem.hp) ? defItem.hp : 0;
  const dHpCurStart = chainDef ? chainDef.hp : def.hpCur;
  const dMaxHpBase = chainDef ? chainDef.maxHp : creatureHpMax(def);
  const aLayers = { buf: 0, armor: aItemHp, core: card.hp };
  const dLayers = { buf: dBuf, armor: dItemHp, core: dHpCurStart };
  const aMax = card.hp + aItemHp;
  const dMax = dMaxHpBase + dItemHp + dBuf;
  const aCoreMax = card.hp;
  const dCoreMax = dMaxHpBase + dItemHp;

  const atkLine = (who, base, itemSt, dmg, heavy, scroll, counter, aNullified) => {
    if (scroll) return who + '：攻击 ' + dmg + '（卷轴固定）';
    if (aNullified) return who + '：攻击 0（气化药剂）';
    let s = who + '：攻击 ';
    if (heavy) {
      s += heavyFormulaText(base, itemSt);
    } else {
      s += (base + itemSt);
    }
    if (counter !== 1) s += '（共鸣×' + counter + ' → ' + dmg + '）';
    return s;
  };
  const traitSuffix = (trait) => ' · 特性 ' + trait.label;

  const lines = [];
  lines.push(atkLine('攻方 ' + card.name, aBaseSt, aItemSt, dmgA, aHeavy, !!aScroll, counterA, aNull) +
    ' · 生命 ' + (card.hp + aItemHp) + traitSuffix(aTrait));
  lines.push(atkLine('守方 ' + dName, dBaseSt, dItemSt, dmgD, dHeavy, !!dScroll, counterD, dNull) +
    ' · 生命 ' + (dHpCurStart + dItemHp) + (dBuf ? '（地形缓冲+' + dBuf + '）' : '') + traitSuffix(dTrait));
  if (chainDef) {
    lines.push('人形连锁：' + chainDef.names.join(' + ') + ' 合兵守土（攻击合计 ' + chainDef.atk +
      '，生命合计 ' + chainDef.hp + '，共 ' + chainDef.indices.length + ' 块）。');
  }
  if (dBuf) lines.push('地形共鸣：守方与「' + ((TERRAINS[def.terrain] || {}).label || '') + '」同源，缓冲 +' + dBuf + '（卷轴/贯通可绕过）。');
  if (counterA === RACE_COUNTER_WIN) lines.push('种族共鸣：' + RACES[card.race].label + ' 对 ' + RACES[def.race].label + ' 占优（×1.3）。');
  if (counterD === RACE_COUNTER_WIN) lines.push('种族共鸣：' + RACES[def.race].label + ' 对 ' + RACES[card.race].label + ' 占优（×1.3）。');
  if (item) lines.push('攻方亮出装备「' + item.name + '」：' + item.desc + '。');
  if (defItem) lines.push('守方亮出装备「' + defItem.name + '」：' + defItem.desc + '。');
  else if (defenderHadItems) lines.push('守方没有打出任何装备。');

  const trace = [];
  const num = (v) => Math.max(0, Math.round(v));
  const snap = (L) => ({ buf: L.buf, armor: L.armor, core: L.core });
  const poolOf = (L) => num(L.buf) + num(L.armor) + num(L.core);
  const layerText = (before, after) => {
    const parts = [];
    if (num(before.buf) !== num(after.buf)) parts.push('缓冲 ' + num(before.buf) + '→' + num(after.buf));
    if (num(before.armor) !== num(after.armor)) parts.push('装备血 ' + num(before.armor) + '→' + num(after.armor));
    parts.push('本体 ' + num(before.core) + '→' + num(after.core));
    return parts.join('，');
  };

  const steps = [];
  let aRevived = false, dRevived = false;
  function attack(rawDmg, kind, reflectFrac, nullify, targetLayers, sourceLayers, side) {
    if (kind !== 'scroll' && nullify) return { toY: 0, toX: 0, nullified: true, stickyCut: 0 };
    const isA = side === 'a';
    const targetSticky = isA ? aSticky : dSticky;
    let landed = rawDmg, reflected = 0;
    if (kind !== 'scroll' && reflectFrac > 0) {
      reflected = Math.round(rawDmg * reflectFrac);
      landed = Math.round(rawDmg * (1 - reflectFrac));
    }
    const beforeSticky = landed;
    if (targetSticky) landed = Math.round(landed * 0.75);
    applyLayers(targetLayers, landed, kind);
    if (reflected > 0) applyLayers(sourceLayers, reflected, 'standard');
    return { toY: landed, toX: reflected, nullified: false, stickyCut: beforeSticky - landed };
  }
  function attackBy(side) {
    const isA = side === 'a';
    const atkName = isA ? card.name : dName;
    const tgtName = isA ? dName : card.name;
    const targetLayers = isA ? dLayers : aLayers;
    const sourceLayers = isA ? aLayers : dLayers;
    const raw = isA ? dmgA : dmgD;
    const kind = isA ? aKind : dKind;
    const reflectFrac = isA ? dReflect : aReflect;
    const nullify = isA ? dNull : aNull;

    const tb = snap(targetLayers), sb = snap(sourceLayers);
    const r = attack(raw, kind, reflectFrac, nullify, targetLayers, sourceLayers, side);
    let revived = false;
    const tgtTrait = isA ? dTrait : aTrait;
    const alreadyRevived = isA ? dRevived : aRevived;
    if (!r.nullified && targetLayers.core <= 0 && tgtTrait.key === 'revive' && !alreadyRevived) {
      const cap = isA ? dCoreMax : aCoreMax;
      targetLayers.core = Math.max(1, Math.round(cap * 0.35));
      if (isA) dRevived = true; else aRevived = true;
      revived = true;
    }
    const ta = snap(targetLayers), sa = snap(sourceLayers);

    let text;
    if (r.nullified) {
      text = (isA ? '攻方 ' : '守方 ') + atkName + ' 出手，但被「气化药剂」无效化（伤害 0）。';
    } else {
      const tags = [];
      if (kind === 'scroll') tags.push('卷轴直击，跳过反弹/无效/缓冲');
      if (kind === 'pierce') tags.push('贯通，跳过缓冲与装备血');
      if (r.stickyCut > 0) tags.push('黏体 −25%');
      text = (isA ? '攻方 ' : '守方 ') + atkName + ' 出手：' + num(r.toY) + ' 伤害' +
        (tags.length ? '（' + tags.join('，') + '）' : '') +
        ' → ' + (isA ? '守方 ' : '攻方 ') + tgtName + '：' + layerText(tb, ta) + '。';
    }
    if (revived) {
      const revText = '亡灵复生：' + tgtName + ' 被击破的瞬间以 ' + num(targetLayers.core) + ' 生命复活（本场一次）！';
      text += ' ' + revText;
      lines.push(revText);
    }
    if (r.toX > 0) {
      text += ' ' + (isA ? '守方 ' : '攻方 ') + tgtName + ' 的装备反弹 ' + num(r.toX) +
        ' → ' + atkName + '：' + layerText(sb, sa) + '。';
      lines.push((isA ? '守方「' + defItem.name : '攻方「' + item.name) + '」反弹了 ' + num(r.toX) + ' 点伤害给对方！');
    }
    if (r.nullified) {
      lines.push((isA ? (dNull ? '守方「气化药剂」' : '') : (aNull ? '攻方「气化药剂」' : '')) + '无效化了这次攻击！');
    }
    if (!r.nullified && kind === 'scroll') lines.push((isA ? '攻方' : '守方') + '卷轴无视防御，直击对方本体 ' + num(r.toY) + ' 点。');
    if (!r.nullified && kind === 'pierce') lines.push((isA ? '攻方' : '守方') + '贯通，无视缓冲与装备血直击本体。');

    trace.push({
      attacker: side,
      toA: isA ? num(r.toX) : num(r.toY),
      toD: isA ? num(r.toY) : num(r.toX),
      aCore: num(aLayers.core), dCore: num(dLayers.core),
      aPool: poolOf(aLayers), dPool: poolOf(dLayers),
      text
    });
    steps.push({ kind: isA ? 'a' : 'd', toA: isA ? num(r.toX) : num(r.toY), toD: isA ? num(r.toY) : num(r.toX) });
  }
  const aAlive = () => aLayers.core > 0;
  const dAlive = () => dLayers.core > 0;

  let order = 'both';
  if (aFirst && !dFirst) {
    order = 'a';
    lines.push('攻方先制，抢在守方之前出手。');
    attackBy('a');
    if (dAlive() && aAlive()) attackBy('d');
    else if (!dAlive()) lines.push('守方被一击击破，没能反击。');
  } else if (dFirst && !aFirst) {
    order = 'd';
    lines.push('守方先制，抢在攻方之前出手。');
    attackBy('d');
    if (aAlive() && dAlive()) attackBy('a');
    else if (!aAlive()) lines.push('攻方被一击击破，没能反击。');
  } else {
    order = 'both';
    lines.push(aFirst && dFirst ? '双方都有先制，同时出手。' : '双方同时出手。');
    attackBy('a');
    attackBy('d');
  }

  const aDead = aLayers.core <= 0, dDead = dLayers.core <= 0;
  let winner;
  if (dDead && !aDead) winner = 'attacker';
  else if (aDead && !dDead) winner = 'defender';
  else if (aDead && dDead) winner = 'draw';
  else winner = 'defender';

  /* 精灵回复：把对方打死之后才回血——攻方回满，守方回 50%。 */
  if (winner === 'attacker' && aTrait.key === 'heal') {
    aLayers.core = aCoreMax;
    lines.push('精灵回复：攻方 ' + card.name + ' 击破守军，生命直接回满（' + num(aLayers.core) + '）。');
  } else if (winner === 'defender' && dTrait.key === 'heal') {
    const healed = Math.round(dCoreMax * 0.5);
    dLayers.core = Math.min(dCoreMax, dLayers.core + healed);
    lines.push('精灵回复：守方 ' + dName + ' 守住领地，回复 50% 生命（+' + healed + ' → ' + num(dLayers.core) + '）。');
  }

  lines.push('结算：攻方本体剩 ' + num(aLayers.core) + '，守方本体剩 ' + num(dLayers.core) + '。');
  return { winner, aHp: num(aLayers.core), aMax, dHp: num(dLayers.core), dMax, aCoreMax, dCoreMax, dBuf, lines, steps, trace, order,
    aFirst: aFirst && !dFirst, dFirst: dFirst && !aFirst,
    chain: chainDef ? chainDef.indices : null, chainCount: chainDef ? chainDef.indices.length : 0,
    chainNames: chainDef ? chainDef.names.join(' + ') : '' };
}


/* 种族六边形：六个种族围一圈，箭头指向被克制方 */
const RACE_RING = ['dragon', 'human', 'beast', 'slime', 'elf', 'undead'];

function raceWheelHtml(a,d){return esc(RACES[a]?.label||'')+' / '+esc(RACES[d]?.label||'');}

function fighterHtml(card, side, buffer, opts) {
  opts = opts || {};
  const race = RACES[card.race] || RACES.beast;
  const rarity = RARITY_BY_STAGE[card.stage || 1] || 'ordinary';
  const buf = buffer || 0;
  const total = Math.round(card.hp) + buf;
  const bufPct = buf > 0 ? (buf / total * 100) : 0;
  const atkMain = opts.atkMain != null ? opts.atkMain : Math.round(card.st);
  const atkNote = opts.atkNote || '';
  return '<div class="fighter-art" data-rarity="' + rarity + '">' +
      petIconHtml(card,'fighter-pet') +
    '</div>' +
    '<div class="fighter-tag">' + (side === 'a' ? '攻方 · 侵略者' : '守方 · 领地守卫') + '</div>' +
    '<div class="fighter-name">' + esc(card.name) + '</div>' +
    '<div class="fighter-el"><span style="color:' + race.color + '">' + race.label + '</span> · ' + (RARITY_LABEL[rarity] || '') + '</div>' +
    '<div class="fighter-stats">' +
      '<div class="fighter-stat st">攻击<b>' + atkMain + '</b>' +
        (atkNote ? '<small class="st-formula">' + atkNote + '</small>' : '') + '</div>' +
      '<div class="fighter-stat hp">生命<b class="hp-num">' + total + '</b></div>' +
    '</div>' +
    (opts.chainCount > 1 ? '<div class="fighter-chain">⚔ 连锁合兵 ×' + opts.chainCount + '</div>' : '') +
    '<div class="hp-bar"><i class="hp-fill" style="width:100%"></i>' +
      (buf > 0 ? '<i class="hp-buffer" style="width:' + bufPct.toFixed(1) + '%"></i>' : '') + '</div>' +
    '<div class="fighter-ability" title="' + esc(traitOf(card.race).desc) + '">' + traitLabel(card.race) + ' · ' + traitOf(card.race).short + '</div>' +
    (buf > 0 ? '<div class="fighter-terrain">地形缓冲 +' + buf + '（卷轴/贯通可绕过）</div>' : '');
}

/* 装备选择区：攻方先亮装备；守方看着攻方的牌再选。
   同屏多人且守方也是真人时，先把设备交给守方（phase 从 'atk' 切到 'def'）。
   每件装备标了类型（武器/防具/道具），点选即装上，再点一次或点「裸装」卸下。 */
function renderItemSelect() {
  const bs = battleState;
  const box = $('#itemSelect');
  if (!bs || !box) return;
  const defensePhase = bs.phase === 'def';
  const owner = defensePhase ? bs.defPlayer : bs.atkPlayer;
  const items = (owner && Array.isArray(owner.items)) ? owner.items : [];
  const selected = defensePhase ? bs.defItemId : bs.atkItemId;
  const label = defensePhase
    ? ((owner ? owner.name : '守方') + ' 的防守装备（看着攻方的牌来选）')
    : '你的出战装备（先亮给守方看）';
  let html = '<span class="label">' + label + '</span>';
  html += '<button class="item-choice is-none' + (selected == null ? ' is-on' : '') + '" type="button" data-item="">裸装上阵</button>';
  html += items.map((it) =>
    '<button class="item-choice' + (selected === it.uid ? ' is-on' : '') + '" type="button" data-item="' + it.uid + '">' +
      '<em class="item-type">' + (ITEM_TYPE_LABEL[it.type] || '道具') + '</em>' + it.name +
      '<small> · ' + it.desc + '</small></button>'
  ).join('');
  if (!items.length) {
    html += '<span class="item-empty-inline">（' + (defensePhase ? (owner ? owner.name : '守方') : '你') + '手上没有装备，只能裸装）</span>';
  }
  box.innerHTML = html;
  box.querySelectorAll('.item-choice').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (!battleState || battleState.started) return;
      const id = btn.dataset.item || null;
      const current = battleState.phase === 'def' ? battleState.defItemId : battleState.atkItemId;
      const next = (id === current) ? null : id;
      if (battleState.phase === 'def') battleState.defItemId = next; else battleState.atkItemId = next;
      renderItemSelect();
      refreshFighterPreview();
      sfx('click');
    });
  });
}

/* 按当前选中的装备刷新双方卡面数值（预览） */
/* 攻击显示：龙族强打把算式摊开——20×1.5=30；装了 +30 就是 (20+30)×1.5=75。
   若还有种族共鸣，主数字用算完共鸣的最终伤害，算式后面补共鸣倍率。 */
function attackDisplayOf(base, itemSt, race, foeRace) {
  const add = itemSt || 0;
  const raw = base + add;
  const heavy = traitOf(race).key === 'heavy';
  const counter = raceCounter(race, foeRace);
  if (!heavy) {
    const val = Math.round(Math.round(raw * counter));
    return { main: val, note: counter !== 1 ? raw + ' · 共鸣×' + counter : '' };
  }
  const final = Math.round(Math.round(raw * counter) * 1.5);
  let note = heavyFormulaText(base, add);
  if (counter !== 1) note += ' · 共鸣×' + counter + '→' + final;
  return { main: final, note };
}

function refreshFighterPreview() {
  const bs = battleState;
  if (!bs) return;
  const card = bs.atkCard, def = bs.tile.creature;
  const defensePhase = bs.phase === 'def';
  const atkItem = defensePhase
    ? (bs.atkItem || null)
    : (bs.atkPlayer && bs.atkItemId ? (bs.atkPlayer.items.find((x) => x.uid === bs.atkItemId) || null) : null);
  const defItem = defensePhase && bs.defPlayer && bs.defItemId
    ? (bs.defPlayer.items.find((x) => x.uid === bs.defItemId) || null) : null;
  const aDisp = attackDisplayOf(card.st, atkItem && atkItem.st, card.race, def.race);
  $('#fighterA').innerHTML = fighterHtml({
    name: card.name, race: card.race, stage: card.stage, sheet: card.sheet,
    st: card.st + (atkItem && atkItem.st ? atkItem.st : 0),
    hp: card.hp + (atkItem && atkItem.hp ? atkItem.hp : 0)
  }, 'a', 0, { atkMain: aDisp.main, atkNote: aDisp.note });
  const dChain = humanChainDefenseOf(bs.tile);
  const dBaseSt = dChain ? dChain.atk : creatureSt(def);
  const dHp = dChain ? dChain.hp : Math.min(creatureHpMax(def), def.hpCur);
  const dDisp = attackDisplayOf(dBaseSt, defItem && defItem.st, def.race, card.race);
  $('#fighterD').innerHTML = fighterHtml({
    name: dChain ? dChain.names.join(' + ') : def.name, race: def.race, stage: def.stage, sheet: def.sheet,
    st: dBaseSt + (defItem && defItem.st ? defItem.st : 0),
    hp: dHp + (defItem && defItem.hp ? defItem.hp : 0)
  }, 'd', terrainBufferOf(def), {
    atkMain: dDisp.main, atkNote: dDisp.note,
    chainCount: dChain ? dChain.indices.length : 0
  });
}

function battleIntroText(bs) {
  const card = bs.atkCard;
  const chain = humanChainDefenseOf(bs.tile);
  const chainNote = chain
    ? ' 这是人形连锁合兵（' + chain.names.join(' + ') + '，攻 ' + chain.atk + ' / 血 ' + chain.hp + '）。'
    : '';
  if (bs.phase === 'def') {
    return (bs.defPlayer ? bs.defPlayer.name : '守方') + '，请迎击 ' + bs.atkPlayer.name + ' 的「' + card.name + '」' +
      (bs.atkItem ? '，已亮出装备「' + bs.atkItem.name + '」（' + bs.atkItem.desc + '）' : '，没有亮装备') +
      '。过路费 ' + bs.toll + '。' + chainNote + '看着攻方的牌选防守装备——守方有信息优势，选对就能守住。';
  }
  return '过路费 ' + bs.toll + '。先亮出你的装备（或不亮），' +
    (bs.defenderIsHuman && bs.defPlayer ? '守方 ' + bs.defPlayer.name + ' 会看着你的牌应对。' : '守方会看着你的牌来应对。') +
    (bs.defenderHadItems ? ' 守卫主人手上握着装备，你看不到是哪一张。' : ' 守卫主人手上没有装备。') +
    chainNote + ' ' + itemStyleHint(bs.defPlayer);
}


function showBattle(opts) {
  return new Promise((resolve) => {
    closeItemPeek();
    if (battleState) { const old = battleState; battleState = null; old.resolve(null); }
    const card = opts.card;
    const tile = opts.tile;
    const toll = opts.toll;
    const defense = !!opts.defense;
    const atkPlayer = defense ? opts.atkPlayer : cur();
    const defPlayer = tile.owner != null ? state.players[tile.owner] : null;
    const def = tile.creature;
    const defenderItems = (defPlayer && Array.isArray(defPlayer.items)) ? defPlayer.items : [];
    const atkItem = defense ? (opts.atkItem || null) : null;   // 迎击时攻方装备已揭晓
    const defenderIsHuman = !!(defPlayer && !defPlayer.ai && atkPlayer && defPlayer.id !== atkPlayer.id);

    battleState = {
      resolve, opts, defense, phase: defense ? 'def' : 'atk', defenderIsHuman,
      atkPlayer, defPlayer, atkCard: card, tile, toll,
      atkItemId: null, defItemId: null, atkItem,
      defenderHadItems: defenderItems.length > 0,
      started: false, result: null
    };

    const terr = terrainOf(tile);
    const terrText = terr
      ? ' 地形「' + terr.label + '」（' + RACES[terr.race].label + '地形）：同族守卫在此获得战斗缓冲 +15%（卷轴/贯通可绕过），这块地过路费也 +15%。'
      : '';
    $('#battleTitle').textContent = (defense ? '迎击 · ' : '争夺 · ') + tile.name;
    $('#battleCopy').textContent = battleIntroText(battleState) + terrText;

    $('#fighterA').className = 'fighter is-attacker';
    $('#fighterD').className = 'fighter is-defender';
    refreshFighterPreview();

    $('#racePanel').innerHTML = raceWheelHtml(card.race, def.race) +
      '<p class="race-note">' + RACES[card.race].label + ' → ' + RACES[RACE_BEATS[card.race]].label +
      ' 占优 ×1.3；反向吃亏 ×0.8。外侧箭头是完整循环。</p>';

    renderItemSelect();
    const note = $('#revealNote');
    if (note) {
      note.textContent = defense
        ? '攻方装备已亮 · 轮到 ' + (defPlayer ? defPlayer.name : '你') + ' 选防守装备'
        : (defenderIsHuman && defPlayer
          ? '第一步：选你的出战装备 → 点「亮牌开战」→ 把设备交给 ' + defPlayer.name
          : '第一步：选你的出战装备 → 点「亮牌开战」→ 守方应对');
    }

    $('#battleResult').hidden = true;
    $('#battleResult').className = 'battle-result';
    $('#battleStart').hidden = false;
    $('#battleStart').disabled = false;
    $('#battleStart').textContent = defense
      ? '开战（' + (defPlayer ? defPlayer.name : '守方') + '）'
      : '亮牌开战';
    $('#battleDone').hidden = true;
    $('#battleCancel').hidden = defense;   // 守地没得躲，必须迎击
    const bdlg = $('#battleDialog');
    if (bdlg.open) bdlg.close();
    const logEl = $('#battleLog');
    if (logEl) logEl.innerHTML = '';
    bdlg.classList.remove('is-fighting');
    hidePeekBar();
    bdlg.showModal();
    playBgm('battle');
    sfx('vs');
  });
}

/* 战斗动画：分步演示，不再瞬间出结果 */
const sleepMs = (ms) => new Promise((r) => setTimeout(r, ms));

function setHpBar(sel, hp, max) {
  const el = document.querySelector(sel + ' .hp-fill');
  if (!el || !max) return;
  const pct = Math.max(0, Math.min(100, (hp / max) * 100));
  el.style.width = pct + '%';
  el.classList.toggle('is-low', pct <= 34);
  const num = document.querySelector(sel + ' .hp-num');
  if (num) num.textContent = Math.max(0, Math.round(hp));
}

function floatDamage(sel, amount) {
  const host = document.querySelector(sel);
  if (!host) return;
  const el = document.createElement('span');
  el.className = 'dmg-float';
  el.textContent = '-' + amount;
  host.appendChild(el);
  setTimeout(() => { if (el.parentNode) el.parentNode.removeChild(el); }, 1000);
}

/* 战斗演示：逐步亮出「谁先出手、打了多少、扣在哪一层、剩多少本体」，
   让玩家能看懂装备/缓冲/反弹到底起没起作用，以及为什么会同归于尽。 */
async function playBattleAnimation(result) {
  const aEl = document.querySelector('#fighterA');
  const dEl = document.querySelector('#fighterD');
  const logEl = $('#battleLog');
  if (logEl) logEl.innerHTML = '';
  if (!aEl || !dEl) return;

  const addTrace = (text, tone) => {
    if (!logEl) return;
    const li = document.createElement('li');
    li.className = 'is-' + (tone || 'neutral');
    li.textContent = text;
    logEl.appendChild(li);
    logEl.scrollTop = logEl.scrollHeight;
    const dlg = $('#battleDialog');
    if (dlg) dlg.scrollTop = dlg.scrollHeight;
  };

  const orderText = result.order === 'a'
    ? '出手顺序：攻方先制 → 攻方先打，守方没倒才反击（双方各只出手一次）'
    : result.order === 'd'
      ? '出手顺序：守方先制 → 守方先打，攻方没倒才反击（双方各只出手一次）'
      : '出手顺序：双方同时出手 → 各打一次，可能同归于尽';
  addTrace(orderText, 'order');

  const maxA = result.aCoreMax || 1;
  const maxD = result.dCoreMax || 1;
  let curA = maxA, curD = maxD;
  setHpBar('#fighterA', curA, maxA);
  setHpBar('#fighterD', curD, maxD);
  await sleepMs(450);

  const trace = result.trace || [];
  for (let i = 0; i < trace.length; i++) {
    const t = trace[i];
    const atkEl = t.attacker === 'a' ? aEl : dEl;
    const tgtEl = t.attacker === 'a' ? dEl : aEl;
    atkEl.classList.add('is-attacking');
    if (t.attacker === 'd') dEl.classList.add('is-defender');
    sfx('hit');
    await sleepMs(220);

    if (t.toD > 0) { tgtEl.classList.add('is-hit'); floatDamage('#fighterD', t.toD); }
    if (t.toA > 0) { aEl.classList.add('is-hit'); floatDamage('#fighterA', t.toA); }
    if (t.toD > 0 || t.toA > 0) sfx('hit-heavy');

    /* 血条按「本体」走：缓冲/装备血被吃掉的过程写在文字里，避免血条看着没掉其实已经死了 */
    curA = t.aCore;
    curD = t.dCore;
    setHpBar('#fighterA', curA, maxA);
    setHpBar('#fighterD', curD, maxD);
    addTrace(t.text, t.attacker === 'a' ? 'atk' : 'def');

    await sleepMs(620);
    aEl.classList.remove('is-attacking', 'is-hit');
    dEl.classList.remove('is-attacking', 'is-defender', 'is-hit');
    await sleepMs(120);
  }

  addTrace('结算：攻方本体剩 ' + result.aHp + '，守方本体剩 ' + result.dHp +
    (result.winner === 'draw' ? ' —— 双方都归零，同归于尽' : ''), 'final');
  await sleepMs(260);
  const dlg = $('#battleDialog');
  if (dlg) dlg.scrollTop = dlg.scrollHeight;
}

function selectedItemOf(player, uid) {
  if (!player || !uid) return null;
  return player.items.find((x) => x.uid === uid) || null;
}

/* 战斗按钮分两阶段：'atk' 攻方亮装备（+人类守方交接），'def' 守方选装备并开战 */
async function confirmBattle() {
  const bs = battleState;
  if (!bs || bs.started) return;
  const card = bs.atkCard;
  const tile = bs.tile;

  if (bs.phase === 'atk') {
    const atkItem = selectedItemOf(bs.atkPlayer, bs.atkItemId);
    bs.atkItem = atkItem;
    if (bs.defenderIsHuman) {
      /* 守方也是真人：把设备交给守方，TA 看着攻方已亮的牌选防守装备 */
      bs.phase = 'def';
      bs.defItemId = null;
      bs.started = false;
      $('#battleTitle').textContent = '迎击 · ' + tile.name;
      $('#battleCopy').textContent = battleIntroText(bs);
      $('#battleStart').textContent = '开战（' + bs.defPlayer.name + '）';
      $('#battleStart').disabled = false;
      $('#battleCancel').hidden = true;
      const note = $('#revealNote');
      if (note) note.textContent = '攻方已亮牌 · 请把设备交给 ' + bs.defPlayer.name + ' 选防守装备';
      renderItemSelect();
      refreshFighterPreview();
      toast('请把设备交给 ' + bs.defPlayer.name + ' 迎击', 'good');
      sfx('vs');
      return;
    }
    bs.started = true;
    const note = $('#revealNote');
    if (note) note.textContent = '你的装备已亮出 · 守方正在看着你的牌应对…';
    $('#battleStart').disabled = true;
    await sleepMs(650);
    const defItem = aiChooseDefItem(bs.defPlayer, card, tile, atkItem);
    return finalizeBattle(bs, atkItem, defItem);
  }

  /* phase 'def'：守方选装备后开战（AI 来抢地 → 人类守方；人打人 → 交接后的守方） */
  bs.started = true;
  const atkItem = bs.atkItem || null;
  const defItem = selectedItemOf(bs.defPlayer, bs.defItemId);
  return finalizeBattle(bs, atkItem, defItem);
}

async function finalizeBattle(bs, atkItem, defItem) {
  const card = bs.atkCard;
  const tile = bs.tile;
  const bdlg = $('#battleDialog');
  if (bdlg) bdlg.classList.add('is-fighting');   // 收起六边形与规则，给过程记录让位置
  const result = computeBattle(card, tile, atkItem, defItem, bs.defenderHadItems);
  bs.result = result;

  if (atkItem && bs.atkPlayer) {
    bs.atkPlayer.items = bs.atkPlayer.items.filter((x) => x.uid !== atkItem.uid);
    addLog('<b>' + bs.atkPlayer.name + '</b> 使用了「' + atkItem.name + '」。');
  }
  if (defItem && bs.defPlayer) {
    bs.defPlayer.items = bs.defPlayer.items.filter((x) => x.uid !== defItem.uid);
    addLog('<b>' + bs.defPlayer.name + '</b> 亮出装备「' + defItem.name + '」。', 'bad');
  }

  const note = $('#revealNote');
  if (note) note.textContent = '装备揭晓：攻方「' + (atkItem ? atkItem.name : '裸装') + '」 vs 守方「' + (defItem ? defItem.name : '裸装') + '」';
  renderItemSelect();
  refreshFighterPreview();

  $('#battleStart').hidden = true;
  $('#battleStart').disabled = true;
  $('#battleCancel').hidden = true;
  $('#battleResult').hidden = true;

  await playBattleAnimation(result);

  const box = $('#battleResult');
  box.hidden = false;
  box.className = 'battle-result ' + (result.winner === 'attacker' ? 'is-win' : result.winner === 'defender' ? 'is-lose' : '');
  const verdict = result.winner === 'attacker'
    ? bs.atkPlayer.name + ' 攻破守卫，夺走「' + tile.name + '」'
    : result.winner === 'defender'
      ? bs.defPlayer.name + ' 守住「' + tile.name + '」，攻方照付过路费'
      : '同归于尽，「' + tile.name + '」化为无主之地';
  box.innerHTML = '<b>' + verdict + '</b><br>' + result.lines.join('<br>');
  renderMath(box);
  sfx(result.winner === 'attacker' ? 'win' : 'lose');
  $('#battleDone').hidden = false;
  $('#battleDone').textContent = result.winner === 'attacker' ? '收下领地' : '继续';
  sfx('battle');
}

$('#battleStart') && $('#battleStart').addEventListener('click', () => { confirmBattle(); });

$('#battleDone') && $('#battleDone').addEventListener('click', () => {
  const bs = battleState;
  if (!bs) return;
  battleState = null;
  $('#battleDialog').close();
  playBgm('field');
  bs.resolve({ itemId: bs.atkItemId, result: bs.result });
});

$('#battleCancel') && $('#battleCancel').addEventListener('click', () => {
  const bs = battleState;
  if (!bs || bs.phase !== 'atk') return;
  battleState = null;
  $('#battleDialog').close();
  playBgm('field');
  bs.resolve(null);
});

function applyBattle(tile, attacker, card, result) {
  const defenderId = tile.owner;
  const defender = defenderId != null ? state.players[defenderId] : null;
  const def = tile.creature;
  /* 人形连锁：被挑战地块以外的连锁格子（战斗时合兵算进来过） */
  const chainOthers = (Array.isArray(result.chain) ? result.chain : []).filter((idx) => idx !== tile.i);

  if (result.winner === 'attacker') {
    const ratio = result.aMax ? result.aHp / result.aMax : 1;
    const conquered = makeCreature({ ...card, stage: Math.max(1, (card.stage || 1) - 1) }, tile);
    tile.owner = attacker.id;
    tile.level = conquered.stage;
    conquered.hpCur = Math.max(1, Math.round(creatureHpMax(conquered) * ratio));
    tile.creature = conquered;
    removeCard(attacker, card.uid);
    addLog('<b>' + attacker.name + '</b> 击破守卫，夺下「' + tile.name + '」！', 'good');
    toast(attacker.name + ' 夺下了 ' + tile.name, 'good');
    if (chainOthers.length) {
      chainOthers.forEach((idx) => {
        const t = state.tiles[idx];
        if (t && t.creature) t.creature = null;
      });
      addLog('人形连锁被一并击溃：另 <b>' + chainOthers.length + '</b> 块连锁地失去守军，锁链断裂。', 'bad');
    }
  } else if (result.winner === 'defender') {
    if (def) {
      if (result.chainCount > 1 && Array.isArray(result.chain) && result.chain.length) {
        /* 合兵的血量按各兽最大生命比例分回去，每只至少留 1 */
        const units = result.chain.map((idx) => state.tiles[idx]).filter((t) => t && t.creature);
        const totalMax = units.reduce((sum, t) => sum + creatureHpMax(t.creature), 0) || 1;
        let assigned = 0;
        units.forEach((t, i) => {
          const isLast = i === units.length - 1;
          const share = isLast ? Math.max(1, result.dHp - assigned)
            : Math.max(1, Math.round(result.dHp * creatureHpMax(t.creature) / totalMax));
          t.creature.hpCur = Math.min(creatureHpMax(t.creature), share);
          assigned += t.creature.hpCur;
        });
      } else {
        def.hpCur = Math.max(1, result.dHp);
      }
      def.xp = (def.xp || 0) + 1;
      if (def.xp >= 3) {
        def.xp = 0;
        const evolved = evolveCreature(tile);
        if (evolved) {
          tile.level = evolved.stage;
          addLog('守卫「' + def.name + '」在防守中进化成 <b>' + evolved.name + '</b>！', 'good');
          toast(evolved.name + ' 进化了', 'good');
        }
      }
      if (result.chainCount > 1) {
        addLog('人形连锁守住了：' + result.chainNames + ' 的合兵按比例分摊剩余 ' + result.dHp + ' 生命。', 'good');
      }
    }
    const toll = computeToll(tile);
    payToll(attacker, defender, toll, tile);
  } else {
    tile.owner = null;
    tile.level = 1;
    tile.creature = null;
    chainOthers.forEach((idx) => {
      const t = state.tiles[idx];
      if (t && t.creature) t.creature = null;
    });
    addLog('双方同归于尽，「' + tile.name + '」变回无主之地' +
      (chainOthers.length ? '，连锁守军也一并覆灭' : '') + '。', 'bad');
    toast('同归于尽，领地荒废', 'bad');
  }

  checkReady(attacker);
  if (defender) checkReady(defender);
}

function removeCard(p, uid) {
  p.hand = p.hand.filter((c) => c.uid !== uid);
}

/* ============================================================
   AI
   ============================================================ */

function aiSkill(diff) {
  const d = Math.max(1, Math.min(3, Number(diff) || 1));
  const base = [0.65, 0.5, 0.4][d - 1];
  const mult = (AI_DIFFICULTY[state.config.aiDifficulty] || AI_DIFFICULTY.normal).skill;
  return Math.min(0.9, base * mult);
}

/* AI 答题不再「偷偷掷概率」：抽一道真题，把题干和对错浮给玩家看，再决定成败。
   skillLevel 1 = 召唤/侵略这类主动作（65% 基准），2 = 圣堂/法证/贡金/进化（50% 基准）。 */
async function aiAnswer(p, context, skillLevel) {
  const q = pickQuestion();
  const correct = Math.random() < aiSkill(skillLevel || 1);
  flashAiQuiz(p, context, correct, q);
  addLog('<b>' + p.name + '</b>「' + context + '」' + (correct ? '答对' : '答错') +
    (q ? '：' + esc(q.stem).slice(0, 46) : ''), correct ? '' : 'bad');
  await sleep(920);
  return { correct, q };
}

let aiFlashTimer = 0;
function flashAiQuiz(p, context, correct, q) {
  const box = $('#aiQuizFlash');
  if (!box) return;
  box.innerHTML =
    '<div class="aqf-top"><b style="color:' + p.color + '">' + esc(p.name) + '</b><span>' + esc(context) + '</span></div>' +
    '<p class="aqf-stem">' + esc(q ? q.stem : '（题库为空，跳过）') + '</p>' +
    '<div class="aqf-verdict ' + (correct ? 'is-ok' : 'is-bad') + '">' + (correct ? '答对 ✓' : '答错 ✗') + '</div>';
  renderMath(box);
  box.hidden = false;
  requestAnimationFrame(() => box.classList.add('is-on'));
  clearTimeout(aiFlashTimer);
  aiFlashTimer = setTimeout(() => {
    box.classList.remove('is-on');
    box.hidden = true;
  }, 1500);
}

function aiPersonality(p) {
  return aiProfileOf(p);
}

/* AI 同款弃卡（2026-11-29）：手牌被高阶卡占满、手上没有一张能打出来时弃掉最贵的那张，
   否则它会永远抽不到新卡、整局干等（规则与人类玩家的「弃掉这张」一致）。 */
function aiDiscardIfStuck(p) {
  if (!p || !p.ai) return null;
  const total = (p.hand || []).length + ((p.curses && p.curses.length) || 0);
  if (total < MAX_HAND) return null;
  const playable = (p.hand || []).some((c) => {
    const gate = summonGateOf(p, c);
    return gate && gate.ok && effectiveCost(c) <= p.cash;
  });
  if (playable) return null;
  const pool = (p.hand || []).slice().sort((a, b) => b.cost - a.cost);
  const dump = pool[0];
  if (!dump) return null;
  p.hand = p.hand.filter((c) => c.uid !== dump.uid);
  addLog('<b>' + p.name + '</b> 手牌满了、一张都打不出来，弃掉「' + dump.name + '」等下一张。', 'bad');
  return dump;
}

async function aiTakeTurn() {
  if (state.gameOver) return;
  const p = cur();
  state.busy = true;
  state.aiTurnAt = Date.now();
  renderAll();
  try {
    await sleep(260);
    const dumped = aiDiscardIfStuck(p);
    if (dumped) {
      renderAll();
      saveGame();
      await sleep(240);
    }
    await aiCastSpells();
    if (state.gameOver) return;

    const bonus = state.rollBonus || 0;
    state.rollBonus = 0;
    const fixed = Number(state.fixedDice) || 0;
    state.fixedDice = 0;
    const face = fixed || Math.min(8, 1 + rand(6) + bonus);
    await animateDice(face, true);
    await movePlayer(face, true);
    if (state.gameOver || state.current !== p.id) return;

    await sleep(160);
    await aiLanding();
    if (state.gameOver) return;

    await sleep(240);
  } catch (err) {
    // AI 回合里任何异常都不能把牌局挂死：记一笔，然后照常把回合交出去
    console.error('[AI] 回合出错，已跳过：', err);
    addLog('<b>' + p.name + '</b> 的回合出了点岔子，直接跳过。', 'bad');
  } finally {
    if (!state.gameOver && state.current === p.id) {
      state.busy = false;
      endTurn();
    }
  }
}

/* 看门狗：AI 回合卡住超过 20 秒就强制推进，避免整局冻结 */
setInterval(function () {
  if (state.gameOver || !state.busy) return;
  const p = state.players[state.current];
  if (!p || !p.ai) return;
  /* 玩家正在弹窗里答题 / 选卡 / 迎击时，不算 AI 卡住（重新计时） */
  if (quizState || choiceState || battleState) { state.aiTurnAt = Date.now(); return; }
  if (!state.aiTurnAt || Date.now() - state.aiTurnAt < 20000) return;
  console.warn('[AI] 回合超时，强制结束该回合');
  addLog('<b>' + p.name + '</b> 思考超时，回合自动结束。', 'bad');
  state.busy = false;
  state.aiTurnAt = 0;
  endTurn();
}, 3000);

/* AI 城堡补给：有闲钱才买，买不起下一次召唤就先攒着。 */
function aiCastleShop(p) {
  if (p.cash < CASTLE_SHOP_COST) return;
  const wantItem = (p.items || []).length < MAX_ITEMS;
  const wantSpell = (p.spells || []).length < MAX_SPELLS;
  if (!wantItem && !wantSpell) return;
  if (p.cash < CASTLE_SHOP_COST * 2 && Math.random() < 0.35) return;
  const buyItem = wantItem && (!wantSpell || Math.random() < 0.55);
  if (buyItem) {
    p.cash -= CASTLE_SHOP_COST;
    const it = { ...ITEMS[rand(ITEMS.length)], uid: 'i' + (++state.uid) };
    p.items.push(it);
    addLog('<b>' + p.name + '</b> 在启程之门花 ' + CASTLE_SHOP_COST + ' 魔力买下装备「' + it.name + '」。', 'bad');
  } else {
    p.cash -= CASTLE_SHOP_COST;
    const sp = { ...SPELLS[rand(SPELLS.length)], uid: 's' + (++state.uid) };
    p.spells.push(sp);
    addLog('<b>' + p.name + '</b> 在启程之门花 ' + CASTLE_SHOP_COST + ' 魔力买下咒术「' + sp.name + '」。', 'bad');
  }
  checkReady(p);
  renderAll();
}

/* AI 的疾风咒：把 1–6 每个落点都看一遍，挑最想去的那格（法证 / 空地 / 城堡）。 */
function aiChooseDice(p) {
  let best = 6;
  let bestScore = -1e9;
  for (let f = 1; f <= 6; f++) {
    let pos = p.pos;
    for (let s = 0; s < f; s++) {
      const cands = state.nexts[pos] || [];
      pos = cands[0];
      if (pos == null) break;
    }
    const t = state.tiles[pos];
    let score = 0;
    if (!t) score = -50;
    else if (t.kind === 'castle') score = p.ready ? 1000 : 40;
    else if (t.kind === 'proof') score = (p.proofs || 0) < PROOFS_NEEDED ? 120 : (t.proofSpellGiven ? 5 : 70);
    else if (t.kind === 'chapel') score = (p.items || []).length < MAX_ITEMS ? 60 : 10;
    else if (t.kind === 'wager') score = 20;
    else if (t.kind === 'land') {
      score = t.owner == null ? 80 : (t.owner === p.id ? 30 : (t.creature && t.creature.stage >= 3 ? -60 : 10));
    } else score = 20;
    if (score > bestScore) { bestScore = score; best = f; }
  }
  return best;
}

async function aiCastSpells() {
  /* AI 不做判断：每张咒术 50% 概率随手放一张，目标随机挑 */
  const p = cur();
  const opponents = state.players.filter((x) => x.id !== p.id);
  const humanP = opponents.length ? opponents[rand(opponents.length)] : p;
  for (const sp of p.spells.slice()) {
    if (Math.random() >= 0.5) continue;
    if (sp.id === 'drain') {
      const take = Math.min(120, Math.max(0, humanP.cash));
      if (take <= 0) continue;
      humanP.cash -= take;
      p.cash += take;
      p.spells = p.spells.filter((x) => x.uid !== sp.uid);
      addLog('<b>' + p.name + '</b> 施放「魔力虹吸」，从 <b>' + humanP.name + '</b> 身上夺走 ' + take + ' 魔力。', 'bad');
      checkReady(p);
      checkReady(humanP);
      renderAll();
      await sleep(220);
    } else if (sp.id === 'ward') {
      p.ward = true;
      p.spells = p.spells.filter((x) => x.uid !== sp.uid);
      addLog('<b>' + p.name + '</b> 施放「荆棘结界」。');
      await sleep(160);
    } else if (sp.id === 'gust') {
      const face = aiChooseDice(p);
      state.fixedDice = face;
      p.spells = p.spells.filter((x) => x.uid !== sp.uid);
      addLog('<b>' + p.name + '</b> 施放「疾风咒」，下一次掷骰指定为 ' + face + ' 点。');
      await sleep(160);
    } else if (sp.id === 'seal') {
      const targets = state.tiles.filter((t) => t.kind === 'land' && t.owner != null && t.owner !== p.id && computeToll(t) > 0);
      if (!targets.length) continue;
      const target = targets[rand(targets.length)];
      target.sealedUntil = state.turn + 3;
      p.spells = p.spells.filter((x) => x.uid !== sp.uid);
      addLog('<b>' + p.name + '</b> 对「' + target.name + '」施放封印符。', 'bad');
      renderAll();
      await sleep(200);
    }
    if (state.gameOver) return;
  }
}

async function aiLanding() {
  /* 简化后的 AI：落到格子后只在"合法动作"里随机挑一个，出一张随机手牌，
     不评估强弱、不算伤害、不挑最贵的卡。 */
  const p = cur();
  if (state.gameOver || state.current !== p.id) return;
  const tile = state.tiles[p.pos];
  if (tile.kind === 'castle') {
    castleBonus(p);
    addLog('<b>' + p.name + '</b> 回到启程之门。');
    if (p.ready) { endGame(p, '历练归来，返回启程之门'); return; }
    aiCastleShop(p);
    return;
  }
  if (tile.kind === 'spring') { gain(p, 120, '饮下魔力泉水'); return; }
  if (tile.kind === 'vault') {
    const got = Math.random() < 0.5 ? drawSpell(p) : drawItem(p);
    if (!got) gain(p, 120, '宝库已满，化作魔力');
    renderAll();
    return;
  }
  if (tile.kind === 'tax') {
    const a = await aiAnswer(p, '贡金盘查', 2);
    if (a.correct) {
      addLog('<b>' + p.name + '</b> 答出了哨兵的题，免交贡金。');
      answerBonus(p);
    } else {
      payTax(p, TAX_AMOUNT, '贡金盘查未通过');
    }
    return;
  }
  if (tile.kind === 'proof') {
    if ((p.proofs || 0) >= PROOFS_NEEDED) {
      if (tile.proofSpellGiven || p.spells.length >= MAX_SPELLS || Math.random() < 0.3) {
        gain(p, 80, '多余的法力之证');
        return;
      }
      const a = await aiAnswer(p, '法证 · 解封咒文', 2);
      if (a.correct) {
        tile.proofSpellGiven = true;
        const sp = { ...SPELLS[rand(SPELLS.length)], uid: 's' + (++state.uid) };
        p.spells.push(sp);
        addLog('<b>' + p.name + '</b> 解开了法证上的咒文，获得咒术「' + sp.name + '」。', 'bad');
        answerBonus(p);
      } else {
        addLog('<b>' + p.name + '</b> 没解开法证上的咒文。', 'bad');
      }
      renderAll();
      return;
    }
    const a = await aiAnswer(p, '法力之证', 2);
    if (a.correct) {
      p.proofs = (p.proofs || 0) + 1;
      addLog('<b>' + p.name + '</b> 收取了法力之证（' + p.proofs + '/' + PROOFS_NEEDED + '）。', 'bad');
      answerBonus(p);
      checkReady(p);
    } else {
      addLog('<b>' + p.name + '</b> 没解开法力之证。', 'bad');
    }
    renderAll();
    return;
  }
  if (tile.kind === 'chapel') {
    if ((p.items || []).length >= MAX_ITEMS) { gain(p, 120, '圣堂的祝福'); return; }
    const a = await aiAnswer(p, '圣堂试炼', 2);
    if (a.correct) {
      const it = { ...ITEMS[rand(ITEMS.length)], uid: 'i' + (++state.uid) };
      p.items.push(it);
      addLog('<b>' + p.name + '</b> 通过圣堂试炼，获得装备「' + it.name + '」。', 'bad');
      answerBonus(p);
      checkReady(p);
    } else {
      addLog('<b>' + p.name + '</b> 圣堂试炼未通过。', 'bad');
    }
    renderAll();
    return;
  }
  if (tile.kind === 'stair') {
    let pot = 0;
    for (let step = 0; step < STAIR_POTS.length; step++) {
      const a = await aiAnswer(p, '叠响圣坛 · 第 ' + (step + 1) + ' 层', 1);
      if (!a.correct) { pot = 0; addLog('<b>' + p.name + '</b> 在叠响圣坛上断了回响。', 'bad'); break; }
      pot = STAIR_POTS[step];
      answerBonus(p);
      if (Math.random() < 0.5) break;   // 见好就收
    }
    if (pot > 0) gain(p, pot, '叠响圣坛奖励');
    return;
  }
  if (tile.kind === 'sprint') {
    /* AI 没有「该不该继续」的判断：能连几题就连几题，答错直接断 */
    let pot = 0;
    for (let step = 0; step < SPRINT_REWARDS.length; step++) {
      const a = await aiAnswer(p, '连珠符阵 · 第 ' + (step + 1) + ' 题', 1);
      if (!a.correct) { addLog('<b>' + p.name + '</b> 的连珠符阵熄灭了。', 'bad'); break; }
      pot += SPRINT_REWARDS[step];
      answerBonus(p);
    }
    if (pot > 0) gain(p, pot, '连珠符阵');
    return;
  }
  if (tile.kind === 'wager') {
    const affordable = WAGER_STAKES.filter((v) => v <= p.cash);
    if (!affordable.length) return;
    const stake = affordable[rand(affordable.length)];
    p.cash -= stake;
    addLog('<b>' + p.name + '</b> 在风险押注压上 ' + stake + ' 魔力。', 'bad');
    const a = await aiAnswer(p, '风险押注 · 押 ' + stake, 1);
    if (a.correct) {
      gain(p, stake * 2, '押注命中');
      answerBonus(p);
    } else {
      addLog('<b>' + p.name + '</b> 押注失败，' + stake + ' 魔力没有拿回来。', 'bad');
    }
    renderAll();
    return;
  }
  if (tile.kind !== 'land') return;

  /* 无主地：随手抽一张买得起的卡去召唤 */
  if (tile.owner == null) {
    const card = aiPickCard(p);
    if (!card) {
      addLog('<b>' + p.name + '</b> 手牌里没有买得起的卡，只能路过。', 'bad');
      return;
    }
    addLog('<b>' + p.name + '</b> 派出 <b>' + card.name + '</b> 挑战「' + tile.name + '」。');
    const a = await aiAnswer(p, '召唤 · ' + tile.name, 1);
    if (a.correct) {
      p.cash -= card.cost;
      removeCard(p, card.uid);
      tile.owner = p.id;
      tile.level = card.stage;
      tile.creature = makeCreature(card, tile);
      addLog('<b>' + p.name + '</b> 在「' + tile.name + '」召唤成功。');
      answerBonus(p);
      checkReady(p);
      renderAll();
    } else {
      addLog('<b>' + p.name + '</b> 的召唤失败了。', 'bad');
    }
    return;
  }

  /* 自己的地：进化 / 休整 / 什么都不做，随机 */
  if (tile.owner === p.id) {
    const upCost = Math.round(BASE_VALUE[tile.tier] * 0.5);
    const c = tile.creature;
    const canEvolve = c && CREATURES.some((x) => x.chain === c.chain && x.stage === (c.stage || 1) + 1);
    const nextEvo = canEvolve ? CREATURES.find((x) => x.chain === c.chain && x.stage === (c.stage || 1) + 1) : null;
    const evoGate = nextEvo ? evolveGateOf(p, tile, nextEvo) : { ok: false };
    const acts = [];
    if (canEvolve && p.cash >= upCost && evoGate.ok) acts.push('upgrade');
    if (c && c.hpCur < creatureHpMax(c)) acts.push('rest');
    if (!acts.length) {
      addLog('<b>' + p.name + '</b> 在自己的领地上停了停。');
      return;
    }
    const act = acts[rand(acts.length)];
    if (act === 'rest') {
      c.hpCur = Math.min(creatureHpMax(c), c.hpCur + Math.round(creatureHpMax(c) * 0.4));
      addLog('<b>' + p.name + '</b> 让守卫休整。');
      renderAll();
      return;
    }
    const ev = await aiAnswer(p, '进化 · ' + tile.name, 2);
    if (ev.correct) {
      p.cash -= upCost;
      const evolved = evolveCreature(tile);
      tile.level = evolved ? evolved.stage : tile.level;
      addLog('<b>' + p.name + '</b> 把「' + tile.name + '」的守卫进化成 <b>' + (evolved ? evolved.name : '') + '</b>。');
      answerBonus(p);
      checkReady(p);
      renderAll();
    } else {
      addLog('<b>' + p.name + '</b> 进化失败了。', 'bad');
    }
    return;
  }

  /* 敌方领地：掷硬币，侵略 or 交过路费；侵略就用随机一张卡 */
  const owner = state.players[tile.owner];
  const toll = computeToll(tile);
  const card = aiPickCard(p);
  if (card && Math.random() < 0.5) {
    addLog('<b>' + p.name + '</b> 派出 <b>' + card.name + '</b> 侵略「' + tile.name + '」。');
    const inv = await aiAnswer(p, '侵略 · ' + tile.name, 1);
    if (inv.correct) {
      p.cash -= card.cost;
      answerBonus(p);
      
      const atkItem = aiChooseAtkItem(p, card, tile);
      let result = null;
      let viaDialog = false;
      if (owner && !owner.ai) {
        /* 玩家守地：攻方生物+装备已亮，玩家看着选防守装备 */
        const battle = await showBattle({ card, tile, toll, defense: true, atkPlayer: p, atkItem });
        viaDialog = true;
        result = battle && battle.result ? battle.result : null;
      }
      if (!result) {
        /* AI 打 AI：守方 AI 看着攻方的装备来应对 */
        const defHad = !!(owner && owner.items && owner.items.length);
        const defItem = aiChooseDefItem(owner, card, tile, atkItem);
        if (!viaDialog) {
          if (atkItem) p.items = p.items.filter((x) => x.uid !== atkItem.uid);
          if (defItem && owner) owner.items = owner.items.filter((x) => x.uid !== defItem.uid);
        }
        result = computeBattle(card, tile, atkItem, defItem, defHad);
      }
      applyBattle(tile, p, card, result);
      renderAll();
      return;
    }
    addLog('<b>' + p.name + '</b> 答题失败，侵略作罢。', 'bad');
  }
  payToll(p, owner, toll, tile);
  renderAll();
}

function aiPickCard(p) {
  /* 只在「付得起 + 满足部署前提」的手牌里随机抽一张 */
  const playable = p.hand.filter((c) => effectiveCost(c) <= p.cash && summonGateOf(p, c).ok);
  if (!playable.length) return null;
  return playable[rand(playable.length)];
}

/* ============================================================
   结算
   ============================================================ */

function endGame(winner, reason) {
  if (state.gameOver) return;
  state.gameOver = true;
  state.winner = winner;
  state.busy = false;
  // 先了结未完成的交互，避免 await 永远挂起
  if (quizState) { try { clearInterval(quizState.timer); } catch (e) {} try { quizState.resolve({ correct: false, chosen: -1, q: null }); } catch (e) {} quizState = null; }
  if (choiceState) { try { choiceState.resolve(null); } catch (e) {} choiceState = null; }
  if (battleState) { try { battleState.resolve(null); } catch (e) {} battleState = null; }
  ['quizDialog', 'choiceDialog', 'battleDialog', 'reviewDialog', 'profileDialog', 'importDialog'].forEach((id) => {
    const dlg = document.getElementById(id);
    if (dlg && dlg.open) dlg.close();
  });
  battleState = null;
  cancelTargeting(true);
  hidePeekBar();
  clearSave();

  const ranking = state.players.slice().sort((a, b) => {
    if (a.id === winner.id) return -1;
    if (b.id === winner.id) return 1;
    return totalMagic(b) - totalMagic(a);
  });

  const winnerIsHuman = !winner.ai;
  $('#overTitle').textContent = winnerIsHuman ? '远征成功' : winner.name + ' 赢得了远征';
  $('#overCopy').textContent = (winnerIsHuman
    ? winner.name + ' 带着 ' + totalMagic(winner) + ' 总魔力（可用 ' + winner.cash + ' + 领地 ' + landValueOf(winner) +
      '）返回启程之门，圣谱翻开了新的一页。'
    : winner.name + ' 集齐法力之证、总魔力达标后率先回到启程之门。再试一次，夺回属于你的知域。') + '（' + reason + '）';

  $('#ranking').innerHTML = ranking.map((p, i) =>
    '<div class="rank-row' + (i === 0 ? ' is-first' : '') + '">' +
      '<span class="rank-no">' + (i + 1) + '</span>' +
      '<span class="rank-name">' + esc(p.name) +
        '<small>' + p.title + ' · 可用 ' + p.cash + ' + 领地 ' + landValueOf(p) +
        ' · 领地 ' + territoryCount(p) + ' 块 · 证 ' + (p.proofs || 0) + '/' + PROOFS_NEEDED +
        ' · 答对 ' + (p.correct || 0) + '</small></span>' +
      '<span class="rank-score">' + totalMagic(p) + '</span>' +
    '</div>'
  ).join('');

  const report = buildReport(winner, reason, ranking);
  state.lastReport = report;
  fillReport(report);
  state.profile.games += 1;
  if (!winner.ai) state.profile.wins += 1;
  saveProfile();

  addLog('<b>' + winner.name + '</b> 返回启程之门，远征结束。', 'good');
  const humanWon = !winner.ai;
  playBgm(humanWon ? 'victory' : 'lose');
  sfx(humanWon ? 'win' : 'lose');
  renderAll();
  setTimeout(() => $('#overDialog').showModal(), 260);
  syncReport(report);
  reportSummonerCompletion(report);
}

function buildReport(winner, reason, ranking) {
  const attempts = state.stats.attempts.slice();
  const players = state.players.map((p) => {
    const mine = attempts.filter((a) => a.playerId === p.id);
    const right = mine.filter((a) => a.correct).length;
    return {
      id: p.id,
      name: p.name,
      ai: !!p.ai,
      quizSeconds: p.quizSeconds || 0,
      answered: mine.length,
      correct: right,
      accuracy: mine.length ? Math.round((right / mine.length) * 100) : 0
    };
  });
  const answered = attempts.length;
  const correct = attempts.filter((a) => a.correct).length;
  const totalMs = attempts.reduce((sum, a) => sum + (a.ms || 0), 0);
  const perDiff = { 1: { answered: 0, correct: 0 }, 2: { answered: 0, correct: 0 }, 3: { answered: 0, correct: 0 } };
  attempts.forEach((a) => {
    const d = Math.max(1, Math.min(3, a.diff || 2));
    perDiff[d].answered += 1;
    if (a.correct) perDiff[d].correct += 1;
  });
  const wrongMap = new Map();
  attempts.filter((a) => !a.correct).forEach((a) => {
    if (!wrongMap.has(a.qid)) wrongMap.set(a.qid, a);
  });
  const wrong = Array.from(wrongMap.values()).map((a) => {
    const q = a.q || {};
    const opts = q.options || [];
    const chosenIdx = typeof a.chosen === 'number' ? a.chosen : -1;
    return {
      qid: a.qid,
      diff: a.diff,
      stem: q.stem || '',
      options: opts.slice(),
      answerIndex: typeof q.answer === 'number' ? q.answer : -1,
      answer: q.answer != null ? opts[q.answer] : '',
      chosenIndex: chosenIdx,
      chosen: chosenIdx >= 0 ? (opts[chosenIdx] || '') : '',
      player: a.playerName || '',
      explain: q.explain || '',
      images: (q.images || []).slice()
    };
  });
  return {
    version: 3,
    date: new Date().toISOString(),
    student: state.players.filter((p) => !p.ai).map((p) => p.name).join(' / ') || state.config.studentName || '你',
    players: players.filter((p) => !p.ai),
    seats: players,
    target: state.config.target,
    aiDifficulty: state.config.aiDifficulty,
    reason,
    winner: winner.name,
    ranking: ranking.map((p) => ({
      name: p.name, magic: totalMagic(p), lands: territoryCount(p),
      cash: p.cash, landValue: landValueOf(p), proofs: p.proofs || 0
    })),
    turns: state.turn,
    durationSec: Math.max(0, Math.round((Date.now() - (state.stats.startAt || Date.now())) / 1000)),
    reviewed: state.stats.reviewed || 0,
    reviewReasons: state.stats.reviewReasons || {},
    answered,
    correct,
    accuracy: answered ? Math.round((correct / answered) * 100) : 0,
    avgSeconds: answered ? Math.round(totalMs / answered / 100) / 10 : 0,
    perDiff,
    wrong,
    attempts
  };
}

function fillReport(report) {
  const grid = $('#reportGrid');
  if (grid) {
    grid.innerHTML =
      statTile('答题数', report.answered) +
      statTile('正确率', report.accuracy + '%') +
      statTile('平均用时', report.avgSeconds + ' 秒') +
      statTile('用时', Math.floor(report.durationSec / 60) + ' 分 ' + (report.durationSec % 60) + ' 秒') +
      (report.reviewed ? statTile('变式复习', report.reviewed + ' 题') : '');
  }
  const wrongBox = $('#reportWrong');
  if (wrongBox) {
    wrongBox.innerHTML = report.wrong.length
      ? '<p class="report-wrong-hint">错题 ' + report.wrong.length + ' 道 · 点「错题回顾」逐题看，或「导出错题 Word」直接下载。</p>' +
        report.wrong.slice(0, 8).map((w) =>
          '<div class="wrong-row"><b>' + esc(w.stem) +
          '</b><small>正确答案：' + esc(w.answer || '—') +
          (w.explain ? ' · ' + esc(String(w.explain).replace(/\n+/g, ' ').slice(0, 70)) + (String(w.explain).length > 70 ? '…' : '') : '') +
          '</small></div>'
        ).join('') + (report.wrong.length > 8 ? '<p class="report-wrong-hint">…… 还有 ' + (report.wrong.length - 8) + ' 道，回顾里能翻页看完。</p>' : '')
      : '<p class="prof-wrong">本局没有答错的题。</p>';
    renderMath(wrongBox);
  }
  const rwBtn = $('#reviewWrongBtn');
  if (rwBtn) {
    rwBtn.disabled = !report.wrong.length;
    rwBtn.textContent = report.wrong.length ? '错题回顾 · ' + report.wrong.length : '暂无错题';
  }
  const exBtn = $('#reportExport');
  if (exBtn) exBtn.disabled = !report.wrong.length;
  updateDueBadge();
}

function statTile(label, value) {
  return '<div class="report-stat"><span>' + label + '</span><b>' + value + '</b></div>';
}

async function syncReport(){toast('私人候选不外发报告');}

function reportSummonerCompletion(report) {
  if (!window.rcMainEnabled) return;
  try {
    const players = (report.players || []).filter((p) => p && !p.ai && String(p.name || '').trim());
    if (!players.length) return;
    const day = new Date().toISOString().slice(0, 10);
    const payload = {
      clientRequestId: 'game:' + day + ':' + players.map((p) => String(p.name).trim()).join('|') + ':' + Date.now(),
      reason: String(report.reason || '').slice(0, 60),
      durationSec: Number(report.durationSec) || 0,
      players: players.map((p) => {
        const slot = state.bkt && state.bkt.players ? state.bkt.players[String(p.id)] : null;
        return {
          studentName: String(p.name || '').trim().slice(0, 40),
          practiceId: slot && slot.practiceId ? String(slot.practiceId) : '',
          answered: Number(p.answered) || 0,
          correct: Number(p.correct) || 0
        };
      })
    };
    fetch(BKT_API + '/game-completed', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload),
      credentials: 'same-origin',
      keepalive: true
    }).catch(() => {});
  } catch (e) { /* 上报只是通知老师，失败不能影响结算 */ }
}

function downloadBlobFile(blob, name) {
  const a = document.createElement('a');
  a.href = URL.createObjectURL(blob);
  a.download = name;
  document.body.appendChild(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(a.href), 1500);
}

function plainMath(text){return String(text||'');} function exportWrongDocx(){toast('演示版未附 Word 组件');}
/* ── 错题回顾：逐题翻页看「题干 / 四个选项 / 正确答案 / 学生作答 / 解析」── */
function openReview() {
  const report = state.lastReport;
  if (!report || !report.wrong.length) { toast('本局没有错题'); return; }
  state.reviewIndex = 0;
  state.reviewReturn = $('#overDialog').open;
  if (state.reviewReturn) $('#overDialog').close();
  renderReview();
  const dlg = $('#reviewDialog');
  if (!dlg.open) dlg.showModal();
}

function closeReview() {
  const back = state.reviewReturn;
  state.reviewReturn = false;
  const dlg = $('#reviewDialog');
  if (dlg.open) dlg.close();
  if (back && state.gameOver) $('#overDialog').showModal();
}

function renderReview() {
  const report = state.lastReport;
  if (!report) return;
  const list = report.wrong || [];
  if (!list.length) return;
  const i = Math.max(0, Math.min(list.length - 1, state.reviewIndex || 0));
  state.reviewIndex = i;
  const w = list[i];
  const diag = ['', '简单', '中等', '困难'];
  $('#reviewCopy').textContent = '本局共 ' + list.length + ' 道错题 · 学生：' + (report.student || '—') +
    ' · 正确率 ' + report.accuracy + '%';
  $('#reviewPos').textContent = (i + 1) + ' / ' + list.length;
  $('#reviewPrev').disabled = i <= 0;
  $('#reviewNext').disabled = i >= list.length - 1;
  const imgs = (w.images || []).map((src) => '<img class="review-img" src="' + esc(src) + '" alt="">').join('');
  const opts = (w.options || []).map((opt, k) => {
    const isRight = k === w.answerIndex;
    const isChosen = k === w.chosenIndex && !isRight;
    return '<li class="review-opt' + (isRight ? ' is-right' : '') + (isChosen ? ' is-wrong' : '') + '">' +
      '<span class="letter">' + String.fromCharCode(65 + k) + '</span>' +
      '<span class="opt-text">' + esc(opt) + '</span>' +
      (isRight ? '<b class="opt-tag is-right">正确答案</b>' : '') +
      (isChosen ? '<b class="opt-tag is-wrong">学生作答</b>' : '') +
      '</li>';
  }).join('');
  $('#reviewList').innerHTML = '<article class="review-card">' +
    '<div class="review-meta"><span>' + (diag[w.diff] || '中等') + '</span>' +
      (w.player ? '<span>' + esc(w.player) + '</span>' : '') +
      (i === 0 ? '<span>第一道错题</span>' : '') + '</div>' +
    '<p class="review-stem">' + esc(w.stem || '') + '</p>' + imgs +
    '<ol class="review-opts">' + opts + '</ol>' +
    (w.chosen ? '<p class="review-answer">学生作答：<b>' + esc(w.chosen) + '</b></p>'
      : '<p class="review-answer">学生作答：<b>未作答 / 超时</b></p>') +
    (w.explain ? '<p class="review-explain"><b>解析</b>' + esc(w.explain) + '</p>' : '') +
    '</article>';
  renderMath($('#reviewList'));
}

function stepReview(delta) {
  const list = (state.lastReport && state.lastReport.wrong) || [];
  if (!list.length) return;
  state.reviewIndex = Math.max(0, Math.min(list.length - 1, (state.reviewIndex || 0) + delta));
  renderReview();
}

/* ── 提前结束：课堂时间不够时按当前总魔力结算 ─────────────── */
async function endGameEarly() {
  if (state.gameOver) return;
  const pick = await showChoice({
    kicker: 'END EARLY',
    title: '提前结束本局',
    copy: '课堂时间不够时可以直接收工：按当前总魔力排名结算，总魔力最高者获胜。\n结束后仍可「错题回顾」和「导出错题 Word」。',
    options: [
      { value: 'yes', icon: '⏹', label: '按当前魔力结算', detail: '总魔力最高者获胜' },
      { value: 'no', icon: '·', label: '继续游戏', detail: '取消，回到棋盘' }
    ],
    cancelText: '继续游戏'
  });
  if (pick !== 'yes') return;
  const rank = state.players.slice().sort((a, b) => totalMagic(b) - totalMagic(a));
  endGame(rank[0], '提前结束');
}

async function copyReport() {
  const report = state.lastReport;
  if (!report) return;
  const text = [
    '圣谱召唤师 · 远征报告',
    '学生：' + report.student,
    '结果：' + report.winner + ' 获胜（' + report.reason + '）',
    '答题：' + report.answered + ' 题，正确率 ' + report.accuracy + '%，平均 ' + report.avgSeconds + ' 秒',
    '用时：' + report.durationSec + ' 秒，回合 ' + report.turns,
    '难度分布：' + [1, 2, 3].map((d) =>
      ['简单', '中等', '困难'][d - 1] + ' ' + report.perDiff[d].correct + '/' + report.perDiff[d].answered).join('，'),
    '错题：' + (report.wrong.length ? report.wrong.map((w) => w.stem).join('；') : '无')
  ].join('\n');
  try {
    await navigator.clipboard.writeText(text);
    toast('报告已复制');
  } catch (e) {
    toast('复制失败，请手动选择文本', 'bad');
  }
}

/* ============================================================
   卡片详情 / 地块详情
   ============================================================ */

/* 现在能不能弃卡：自己的回合、没有动画 / 目标选择 / 结算 */
function canDiscardNow(p) {
  if (!p || p.ai) return false;
  if (state.gameOver || state.busy || state.targeting) return false;
  if (state.phase !== 'turn') return false;
  const who = cur();
  return !!(who && !who.ai && who.id === p.id);
}

function showCardInfo(card) {
  cardInfoCard = card;
  const race = RACES[card.race] || RACES.beast;
  const rarity = RARITY_BY_STAGE[card.stage] || 'ordinary';
  const p = human();
  const inHand = !!(p && p.hand && p.hand.some((c) => c.uid === card.uid));
  const copiesLeft = p && Array.isArray(p.deck) ? p.deck.filter((c) => c.id === card.id).length : 0;
  $('#tileKicker').textContent = 'CREATURE';
  $('#tileTitle').textContent = card.name;
  $('#tileCopy').textContent = race.label + ' · ' + (RARITY_LABEL[rarity] || '') + ' · ' + traitLabel(card.race);
  const gate = summonGateOf(human(), card);
  $('#tileBody').innerHTML =
    fact('召唤消耗', card.cost + ' 魔力') +
    fact('攻击力（打出多少伤害）', card.st) +
    fact('生命值（能挨多少伤害）', card.hp) +
    fact('特性', '<span title="' + esc(traitOf(card.race).desc) + '">' + traitLabel(card.race) + ' · ' + traitOf(card.race).short + '</span>') +
    fact('种族', race.label + (RACE_BEATS[card.race] ? '（对 ' + RACES[RACE_BEATS[card.race]].label + ' 占优）' : '')) +
    fact('部署前提', gate.ok ? '已满足' : '<span style="color:#e8a06f">' + gate.short + '</span>') +
    (inHand ? '<p class="discard-note">手牌 ' + (p.hand.length + ((p.curses && p.curses.length) || 0)) + ' / ' + MAX_HAND +
      '（迷雾卡也占位）。打不出的高费卡可以弃掉腾位置：弃掉后这张离开手牌，本局牌库抽空重洗前不会再回来（当前牌库还有 ' +
      copiesLeft + ' 张同名）。</p>' : '');
  const btn = $('#tileDiscard');
  if (btn) {
    const can = inHand && canDiscardNow(p);
    btn.hidden = !can;
    btn.textContent = '弃掉「' + card.name + '」';
    btn.title = can ? '弃掉这张手牌，腾出一个手牌位（牌库重洗前不会再回来）' : '只能在自己的回合、没有弹窗时弃卡';
  }
  $('#tileDialog').showModal();
}

/* 弃掉当前详情里那张手牌（2026-11-29）：
   抽到高阶卡但场上还没有同族兽、开局又付不起时会占满手牌、抽不到新卡。 */
function discardHandCard() {
  const card = cardInfoCard;
  const p = human();
  if (!card || !p) return;
  if (!canDiscardNow(p)) {
    toast('现在不能弃卡：等自己的回合、没有弹窗时再试');
    return;
  }
  const idx = (p.hand || []).findIndex((c) => c.uid === card.uid);
  if (idx < 0) {
    toast('这张卡已经不在手牌里了');
    return;
  }
  p.hand.splice(idx, 1);
  cardInfoCard = null;
  const dlg = $('#tileDialog');
  if (dlg && dlg.open) dlg.close();
  addLog('<b>' + esc(p.name) + '</b> 弃掉「' + esc(card.name) + '」，腾出一个手牌位。');
  toast('已弃掉「' + card.name + '」· 下回合可以抽新卡了', 'good');
  sfx('click');
  renderAll();
  saveGame();
}

function showTileInfo(i) {
  cardInfoCard = null;
  const discardBtn = $('#tileDiscard');
  if (discardBtn) discardBtn.hidden = true;
  const t = state.tiles[i];
  const p = human();
  const proofTiles = state.tiles.filter((x) => x.kind === 'proof');
  const proofNames = proofTiles.map((x) => x.name.replace('法力之证 · ', ''));
  const proofs = p.proofs || 0;
  if (t.kind === 'castle') {
    const total = totalMagic(p);
    $('#tileKicker').textContent = 'GATE';
    $('#tileTitle').textContent = '启程之门';
    $('#tileCopy').textContent = '远征的起点与终点。胜利三条件缺一不可：集齐 ' + PROOFS_NEEDED +
      ' 枚法力之证 + 总魔力达标 + 回到这里。';
    $('#tileBody').innerHTML =
      fact('城堡补给', '停在城门可花 ' + CASTLE_SHOP_COST + ' 魔力买装备或咒术（经过只抽卡）') +
      fact('目标总魔力', state.config.target) +
      fact('你的总魔力', total + '（可用 ' + p.cash + ' + 领地 ' + landValueOf(p) + '）') +
      fact('法力之证', proofs + ' / ' + PROOFS_NEEDED + '（本图 ' + proofTiles.length + ' 处：' + proofNames.join('、') + '）') +
      fact('当前状态', p.ready ? '已可回城交差'
        : (total >= state.config.target ? '魔力够了，但还差 ' + (PROOFS_NEEDED - proofs) + ' 枚法力之证'
        : '继续历练：总魔力还差 ' + (state.config.target - total)));
  } else if (t.kind === 'proof') {
    $('#tileKicker').textContent = 'PROOF';
    $('#tileTitle').textContent = '法力之证';
    $('#tileCopy').textContent = '法力之证：停在这块符文石台上答对题得 1 枚；路过时也会触发答题。集齐 ' +
      PROOFS_NEEDED + ' 枚才能回城交差。';
    $('#tileBody').innerHTML =
      fact('本图共有', proofTiles.length + ' 处') +
      fact('全部位置', proofNames.join('、')) +
      fact('你已持有', proofs + ' / ' + PROOFS_NEEDED) +
      fact('额外', '集齐后再落到法证：答对可任选一张咒术（每处符文只解封一次）');
  } else if (t.kind !== 'land') {
    const desc = t.kind === 'spring' ? '饮下泉水，获得 120 魔力。'
      : t.kind === 'vault' ? '打开宝库，装备 / 咒术 / 120 魔力 三选一。'
      : t.kind === 'tax' ? '哨兵盘查：答对放行、不交贡金；答错或放弃，留下 ' + TAX_AMOUNT + ' 魔力。'
      : t.kind === 'chapel' ? '圣堂试炼：答对可从全部装备里任选一件带走（装备位满了折算 120 魔力）。'
      : t.kind === 'wager' ? '风险押注：先押 ' + WAGER_STAKES.join(' / ') + ' 魔力，答对拿回双倍（净赚押注额），答错押注金不退。'
      : t.kind === 'sprint' ? '连珠符阵：连答最多 ' + SPRINT_REWARDS.length + ' 题，符文逐格点亮（' +
          SPRINT_REWARDS.join(' → ') + '，全对共 +' + SPRINT_REWARDS.reduce((a, b) => a + b, 0) +
          '）；答错只熄阵，已点亮的魔力保留，不倒扣。'
      : '叠响圣坛：每答对一题回响叠一层（' + STAIR_POTS.join(' → ') + '），可随时收手；继续后答错则本次回响散尽。';
    $('#tileKicker').textContent = 'SPECIAL';
    $('#tileTitle').textContent = t.name;
    $('#tileCopy').textContent = desc;
    $('#tileBody').innerHTML = fact('类型', '特殊地点');
  } else {
    const owner = t.owner != null ? state.players[t.owner] : null;
    const c = t.creature;
    const terr = terrainOf(t);
    $('#tileKicker').textContent = 'DOMAIN';
    $('#tileTitle').textContent = t.name;
    $('#tileCopy').textContent = (TIER_LABEL[t.tier] || '普通') + '领地 · 地形「' +
      (terr ? terr.label : '无') + '」' + (terr ? '（' + RACES[terr.race].label + '地形）' : '');
    $('#tileBody').innerHTML =
      fact('归属', owner ? owner.name : '无主') +
      fact('阶位', 'Lv.' + t.level + ' / 3') +
      fact('地形', terr ? terr.label + '（' + RACES[terr.race].label + '地形）' : '无') +
      fact('地形共鸣', c ? (c.terrainMatch ? '生效：战斗缓冲 +15%、过路费 +15%' : '未生效（守卫非同族）') : '无守卫') +
      fact('过路费', computeToll(t)) +
      fact('领地价值', territoryValue(t)) +
      (c
        ? fact('守卫', c.name + ' · ' + (RACES[c.race] || {}).label + ' · HP ' + c.hpCur + ' / ' + creatureHpMax(c)) +
          fact('守卫攻击', creatureSt(c)) +
          fact('守卫特性', '<span title="' + esc(traitOf(c.race).desc) + '">' + traitLabel(c.race) + ' · ' + traitOf(c.race).short + '</span>') +
          fact('种族关系', (RACE_BEATS[c.race] ? '克 ' + RACES[RACE_BEATS[c.race]].label : '') +
            (Object.keys(RACE_BEATS).find((k) => RACE_BEATS[k] === c.race)
              ? ' · 被 ' + RACES[Object.keys(RACE_BEATS).find((k) => RACE_BEATS[k] === c.race)].label + ' 克' : ''))
        : fact('守卫', '无')) +
      (t.sealedUntil && t.sealedUntil > state.turn ? fact('状态', '封印中（过路费 0）') : '') +
      fact('连锁', chainLength(t.i) + ' 块');
  }
  $('#tileDialog').showModal();
}

function fact(label, value) {
  return '<div class="tile-fact"><span>' + label + '</span><b>' + value + '</b></div>';
}

/* ============================================================
   咒术 / 目标选择
   ============================================================ */

function consumeSpell(p, uid) {
  p.spells = p.spells.filter((sp) => sp.uid !== uid);
  state.stats.spellsCast += 1;
  renderSpells();
}

async function castSpell(uid) {
  const p = actor();
  const spell = p.spells.find((sp) => sp.uid === uid);
  if (!spell) return;
  if (state.gameOver || state.busy || cur().ai || state.phase !== 'turn') {
    toast('现在不能施放咒术');
    return;
  }
  if (state.targeting) { toast('先完成当前目标选择'); return; }
  if (spell.id === 'insight') {
    toast('「启示」在答题时使用');
    return;
  }
  if (spell.id === 'gust') {
    const face = await showChoice({
      kicker: 'GUST',
      title: '疾风咒 · 指定点数',
      copy: '顺风由你掌舵：下一次掷骰不用掷，直接指定走 1–6 格。',
      options: [1, 2, 3, 4, 5, 6].map((v) => ({
        value: String(v), icon: '⚄',
        label: '走 ' + v + ' 格',
        detail: v === 6 ? '最远，适合冲城堡 / 法证' : (v <= 2 ? '小步，适合躲开对手的高级地' : '中距离')
      })),
      cancelText: '先不指定'
    });
    if (face == null) return;          /* 取消不消耗咒术 */
    state.fixedDice = Number(face);
    consumeSpell(p, uid);
    addLog('<b>你</b> 施放「疾风咒」，下一次掷骰指定为 <b>' + face + '</b> 点。', 'good');
    toast('疾风咒：下一次掷骰 ' + face + ' 点');
    renderAll();
    return;
  }
  if (spell.id === 'ward') {
    p.ward = true;
    consumeSpell(p, uid);
    addLog('<b>你</b> 施放「荆棘结界」，下一次过路费减半。', 'good');
    toast('荆棘结界已生效');
    renderAll();
    return;
  }
  if (spell.id === 'drain') {
    castDrain(spell);
    return;
  }
  if (spell.id === 'gate') {
    startTargeting(spell, '点击任意一格传送（会结算落点并结束回合）');
    return;
  }
  if (spell.id === 'seal') {
    startTargeting(spell, '点击一处敌方领地封印（1 轮内不收过路费）');
    return;
  }
  if (spell.id === 'quake') {
    startTargeting(spell, '点击一处敌方领地，削掉守卫 28 点生命（为侵略开路）');
  }
}

async function castDrain(spell) {
  const p = actor();
  const opponents = state.players.filter((x) => x.id !== p.id);
  const pick = await showChoice({
    kicker: 'DRAIN',
    title: '魔力虹吸',
    copy: '从一名对手身上夺取最多 120 魔力。',
    options: opponents.map((o) => ({
      value: String(o.id),
      icon: '◍',
      label: o.name,
      detail: o.name + ' · 现有 ' + o.cash + ' 魔力'
    })),
    cancelText: '取消'
  });
  if (pick == null) return;
  const target = state.players[Number(pick)];
  if (!target) return;
  const take = Math.min(120, Math.max(0, target.cash));
  target.cash -= take;
  p.cash += take;
  consumeSpell(p, spell.uid);
  addLog('<b>' + p.name + '</b> 施放「魔力虹吸」，从 <b>' + target.name + '</b> 夺取 ' + take + ' 魔力。', 'good');
  toast('虹吸成功：+' + take);
  checkReady(p);
  checkReady(target);
  renderAll();
}

function startTargeting(spell, hint) {
  state.targeting = { spell, uid: spell.uid };
  $('#targetHintText').textContent = hint;
  $('#targetHint').hidden = false;
  renderBoard();
  renderCenter();
}

function cancelTargeting(silent) {
  if (!state.targeting) return;
  state.targeting = null;
  const hint = $('#targetHint');
  if (hint) hint.hidden = true;
  renderBoard();
  renderCenter();
  if (!silent) toast('已取消施法');
}

async function resolveTarget(i) {
  const tg = state.targeting;
  if (!tg) return;
  const tile = state.tiles[i];
  if (!isTargetable(tile)) { toast('这里不是合法目标'); return; }
  const p = actor();

  if (tg.spell.id === 'seal') {
    tile.sealedUntil = state.turn + 3;
    consumeSpell(p, tg.uid);
    addLog('<b>你</b> 对「' + tile.name + '」施放封印符，1 轮内不收过路费。', 'good');
    toast('封印生效：' + tile.name);
    cancelTargeting(true);
    renderAll();
    saveGame();
    return;
  }

  if (tg.spell.id === 'quake') {
    const c = tile.creature;
    if (!c) { toast('这块地没有守卫'); return; }
    const cut = Math.min(c.hpCur, 28);
    c.hpCur -= cut;
    if (c.hpCur <= 0) c.hpCur = 1;
    consumeSpell(p, tg.uid);
    addLog('<b>你</b> 对「' + tile.name + '」施放裂地术，守卫「' + c.name + '」生命 -' + cut + '（剩 ' + c.hpCur + '）。', 'good');
    toast('裂地术：' + c.name + ' 生命 -' + cut);
    cancelTargeting(true);
    renderAll();
    saveGame();
    return;
  }

  if (tg.spell.id === 'gate') {
    consumeSpell(p, tg.uid);
    cancelTargeting(true);
    state.busy = true;
    p.pos = i;
    renderAll();
    toast('传送至 ' + tile.name);
    addLog('<b>你</b> 施放传送门，抵达「' + tile.name + '」。');
    await playerLanding();
    if (state.gameOver) return;
    state.busy = false;
    endTurn();
  }
}

/* ============================================================
   迷雾 / 错题本 / 间隔复习
   ============================================================ */

function cloneQuestion(q) {
  try { return JSON.parse(JSON.stringify(q)); } catch (e) { return { ...q }; }
}

/* ── 迷雾卡（2026-11-27 重做）──────────────────────────────
   答错一题 → 手里多一张「迷雾卡」，占一个手牌位。
   老版本点它只会说「结算后进错题报告」，等于永久损失卡位，惩罚太重。
   现在：每投一次骰，迷雾淡一层；投满 FOG_ROLLS 次就「变亮」，
   点它重做那道题 —— 答对即净化（卡位恢复），答错则重新变暗、要再投 FOG_ROLLS 次才亮。 */
const FOG_ROLLS = 2;

function addCurse(q) {
  if (!q || !q.id) return;
  const p = actor();
  if (p.curses.length >= 2) return;
  p.curses.push({ qid: q.id, diff: q.diff, kp: q.kp || '', q: cloneQuestion(q), rollsLeft: FOG_ROLLS, lit: false });
  addLog('答错的题化作一张<b>迷雾卡</b>（占 1 个卡位）：再投 ' + FOG_ROLLS + ' 次骰就会变亮，点它做一道同知识点变式题即可净化。', 'bad');
  toast('获得迷雾卡 · 再投 ' + FOG_ROLLS + ' 次骰变亮', 'bad');
  renderAll();
}

/* 每次投骰给未变亮的迷雾卡减一层；减到 0 就点亮，可以点了 */
function tickFogOnRoll(p) {
  if (!p || p.ai || !p.curses || !p.curses.length) return;
  let litNow = false;
  p.curses.forEach((c) => {
    if (c.lit) return;
    if (c.rollsLeft == null) c.rollsLeft = FOG_ROLLS;
    c.rollsLeft = Math.max(0, c.rollsLeft - 1);
    if (c.rollsLeft <= 0) {
      c.lit = true;
      litNow = true;
    }
  });
  if (litNow) {
    addLog('迷雾散去：<b>' + p.name + '</b> 的迷雾卡<b>变亮</b>了，点它答对即可净化。', 'good');
    toast('迷雾卡变亮了 · 点它答对即可净化', 'good');
    renderHand();
  }
}

/* 净化迷雾卡（2026-11-30 老师口径，B 版「变式复习」）：
   不再重考原题——原题的答案与解析刚刚已经给学生看过了，再考一次就是记忆力测试。
   现在：给一道**同知识点的新题**（BKT 用学情再出一题，学情本来就优先刚错的节点），
   答对后再把原题的答案/解析翻出来做「复盘」，顺便让学生选一个「错因」。
   没有同知识点新题时兜底回原题，但选项顺序打乱。 */
let reviewingCurse = false;
async function reviewCurse(index) {
  const p = human();
  const curse = p.curses[index];
  if (!curse) return;
  if (reviewingCurse || state.gameOver || cur().ai || state.phase !== 'turn' || quizState || choiceState || battleState) {
    toast('等自己的回合、没有弹窗时再复习迷雾卡');
    return;
  }
  if (!curse.lit) {
    toast('迷雾卡还没变亮 · 再投 ' + Math.max(1, curse.rollsLeft == null ? FOG_ROLLS : curse.rollsLeft) + ' 次骰');
    return;
  }
  reviewingCurse = true;
  const variant = await pickVariantQuestion(p, curse);
  const q = variant || curse.q;
  const isVariant = !!(variant && String(variant.id) !== String(curse.qid));
  const res = await askQuestion({
    question: q,
    context: isVariant ? '迷雾卡 · 同知识点变式' : '迷雾卡 · 原题重做',
    review: true
  });
  if (res.correct) {
    const i = p.curses.indexOf(curse);
    if (i >= 0) p.curses.splice(i, 1);
    if (state.stats) state.stats.reviewed = (state.stats.reviewed || 0) + 1;
    await showRecap(curse.q);
    await askReviewReason();
    addLog('<b>' + p.name + '</b> 用同知识点变式题净化了迷雾卡，卡位恢复（+' + FOG_MANA_REWARD + ' 魔力）。', 'good');
    gain(p, FOG_MANA_REWARD, '净化迷雾卡 · 变式复习');
    toast('净化成功 · 迷雾散去，卡位恢复', 'good');
    sfx('ok');
    reviewingCurse = false;
    renderAll();
  } else {
    curse.lit = false;
    curse.rollsLeft = FOG_ROLLS;
    addLog('变式题也没做对，迷雾重新聚拢 —— 再投 ' + FOG_ROLLS + ' 次骰才会再亮。', 'bad');
    toast('净化失败 · 迷雾重新聚拢', 'bad');
    reviewingCurse = false;
    renderAll();
  }
}

/* 挑一道「同知识点变式」：BKT 模式让学情再出一题；题包模式按 kp 找没做过的，
   其次同难度，最后兜底原题（选项乱序）。 */
async function pickVariantQuestion(p, curse) {
  if (state.bkt.enabled && p && !p.ai && bktNameOfPlayer(p)) {
    const q = await bktTakeQuestion(p);
    if (q) return q;
  }
  if (curse.q && curse.q.bkt) return null;      /* BKT 题池出完：只能原题重做 */
  const pool = state.questions || [];
  const kp = curse.kp || (curse.q && curse.q.kp) || '';
  let pick = kp ? pool.find((q) => q.kp === kp && q.id !== curse.qid && !state.usedQ.has(q.id)) : null;
  if (!pick) pick = pool.find((q) => q.diff === curse.diff && q.id !== curse.qid && !state.usedQ.has(q.id)) || null;
  if (pick) {
    state.usedQ.add(pick.id);
    return shuffleQuestion(pick);
  }
  return shuffleQuestion(curse.q);
}

/* 选项乱序：答案下标跟着映射，防止「上次答案在 B」这种记忆流。 */
function shuffleQuestion(q) {
  const base = cloneQuestion(q);
  if (!Array.isArray(base.options) || base.options.length < 2) return base;
  if (typeof base.answer !== 'number' || base.answer < 0) return base;
  const order = base.options.map((_, i) => i);
  for (let i = order.length - 1; i > 0; i--) {
    const j = rand(i + 1);
    const tmp = order[i]; order[i] = order[j]; order[j] = tmp;
  }
  base.options = order.map((k) => q.options[k]);
  base.answer = order.indexOf(q.answer);
  return base;
}

/* 原题复盘：答对变式题之后，把原题的正确答案 / 学生当时的作答 / 解析翻出来。 */
async function showRecap(q) {
  if (!q) return;
  const opts = q.options || [];
  const chosen = typeof q.__chosen === 'number' ? q.__chosen : -1;
  const ans = typeof q.answer === 'number' ? q.answer : -1;
  const rows = opts.map((opt, i) =>
    '<li class="review-opt' + (i === ans ? ' is-right' : '') + (i === chosen && i !== ans ? ' is-wrong' : '') + '">' +
      '<span class="letter">' + String.fromCharCode(65 + i) + '</span>' +
      '<span class="opt-text">' + esc(opt) + '</span>' +
      (i === ans ? '<b class="opt-tag is-right">正确答案</b>' : '') +
      (i === chosen && i !== ans ? '<b class="opt-tag is-wrong">你当时选的</b>' : '') +
    '</li>'
  ).join('');
  const body = '<div class="review-card">' +
      '<div class="review-meta"><span>原题复盘</span><span>' + (q.kp ? esc(q.kp) : '') + '</span></div>' +
      '<p class="review-stem">' + esc(q.stem || '') + '</p>' +
      '<ol class="review-opts">' + rows + '</ol>' +
      (q.explain ? '<p class="review-explain"><b>解析</b>' + esc(q.explain) + '</p>' : '') +
    '</div>' +
    '<button class="choice-row" type="button" data-value="ok"><span class="choice-icon">✓</span>' +
      '<span class="choice-text"><strong>看完了，回到棋盘</strong></span><span class="choice-arrow">→</span></button>';
  const pending = showChoice({
    kicker: 'REVIEW',
    title: '原题复盘',
    copy: '刚才那道错题的正确答案和解析——看懂再走。',
    bodyHtml: body,
    cancelText: '关掉'
  });
  setTimeout(() => renderMath($('#choiceBody')), 30);
  await pending;
}

/* 错因：答对变式题后让学生自己归类，老师能在报告里看到错因分布。 */
async function askReviewReason() {
  const pick = await showChoice({
    kicker: 'WHY',
    title: '当时错在哪？',
    copy: '选一个最接近的原因，老师会在报告里看到（可以跳过）。',
    options: [
      { value: 'concept', icon: '◇', label: '概念不清', detail: '知识点没记牢 / 方法没想到' },
      { value: 'calc', icon: '✎', label: '计算失误', detail: '思路对，算错了' },
      { value: 'misread', icon: '◉', label: '看错题目', detail: '漏条件 / 看漏问的是什么' },
      { value: 'guess', icon: '⚄', label: '当时蒙的', detail: '没思路，随便选了一个' }
    ],
    cancelText: '跳过'
  });
  if (!pick) return null;
  if (state.stats) {
    state.stats.reviewReasons = state.stats.reviewReasons || {};
    state.stats.reviewReasons[pick] = (state.stats.reviewReasons[pick] || 0) + 1;
  }
  return pick;
}

function addWrong(q) {
  if (!q || !q.id) return;
  const rec = state.profile.wrongBook.find((e) => e.qid === q.id);
  const day = 86400000;
  if (rec) {
    rec.dueAt = Date.now() + day;
    rec.step = 0;
    rec.lapses = (rec.lapses || 0) + 1;
    rec.q = cloneQuestion(q);
  } else {
    state.profile.wrongBook.push({
      qid: q.id,
      diff: q.diff,
      dueAt: Date.now() + day,
      step: 0,
      lapses: 0,
      q: cloneQuestion(q)
    });
  }
  if (state.profile.wrongBook.length > 300) state.profile.wrongBook.shift();
  saveProfile();
}

/* ============================================================
   题包导入
   ============================================================ */

const DEFAULT_BANK_ID = 'rc-arithmetic';

function getBuiltinBanks() {
  const banks = (window.SUMMONER_BANKS || []).map((bank) => ({
    id: String(bank.id),
    name: String(bank.name || bank.id),
    note: String(bank.note || ''),
    questions: Array.isArray(bank.questions) ? bank.questions : []
  })).filter((bank) => bank.questions.length);

  return banks;
}

function findBuiltinBank(id) {
  return getBuiltinBanks().find((bank) => bank.id === id) || null;
}

function setBankSelection(id, name, questions, persist) {
  state.bankId = id;
  state.bankName = name;
  state.questions = questions.slice();
  state.usedQ.clear();
  state.bkt.enabled = false;
  if (persist !== false) saveJSON(STORAGE_KEYS.bankId, { bankId: id, source: 'pack' });
  syncBankUI();
}

/* 切到某个题包（内置或本机导入的自定义）。注意别叫 applyBank：导入弹窗里那个 applyBank 是同名旧函数。 */
function switchBank(id) {
  if (id === 'custom') {
    if (!state.customBank) return;
    setBankSelection('custom', state.customBank.name, state.customBank.questions);
    toast('题包：' + state.customBank.name + ' · ' + state.customBank.questions.length + ' 题');
  } else {
    const bank = findBuiltinBank(id);
    if (!bank) return;
    setBankSelection(bank.id, bank.name, bank.questions);
    toast('题包：' + bank.name + ' · ' + bank.questions.length + ' 题');
  }
  renderAll();
}

function chooseBank(id) {
  if (id === BKT_SOURCE_ID) { enableBktSource(); return; }
  /* 学生版：换掉自己登记的那份题包之前先问一句——换错年级题目会看不懂 */
  if (isStudentMode()) {
    const mine = studentBankId();
    if (mine && mine !== BKT_SOURCE_ID && id !== mine) {
      const mineName = bankNameOf(mine);
      const nextName = bankNameOf(id);
      if (mineName && nextName) {
        const ok = window.confirm('你登记的是「' + mineName + '」这份题包。\n\n确定换成「' + nextName + '」吗？\n换错了题目会看不懂、也答不出来。');
        if (!ok) { syncBankUI(); if ($('#setBank')) $('#setBank').value = state.bkt.enabled ? BKT_SOURCE_ID : state.bankId; return; }
        rememberStudentBank(id);   /* 确认换了，以后就记住新的这份 */
      }
    }
  }
  switchBank(id);
}

function initBankSelection() {
  let saved = loadJSON(STORAGE_KEYS.bankId, null);
  const legacy = loadJSON(STORAGE_KEYS.bank, null);
  const stored = loadJSON(STORAGE_KEYS.customBank, null);
  if (stored && Array.isArray(stored.questions) && stored.questions.length) {
    state.customBank = { name: stored.name || '自定义题包', questions: stored.questions };
  } else if (legacy && Array.isArray(legacy.questions) && legacy.questions.length) {
    /* 旧版本把导入的题包存在 summoner.bank.v1，这里迁移成「自定义题包」 */
    state.customBank = { name: legacy.name || '自定义题包', questions: legacy.questions };
    saveJSON(STORAGE_KEYS.customBank, state.customBank);
    sessionStorage.removeItem(STORAGE_KEYS.bank);
  }
  if (!saved && state.customBank) {
    saved = { bankId: 'custom' };
    saveJSON(STORAGE_KEYS.bankId, saved);
  }
  const id = saved && saved.bankId ? saved.bankId : DEFAULT_BANK_ID;
  if (id === 'custom' && state.customBank) {
    setBankSelection('custom', state.customBank.name, state.customBank.questions, false);
  } else {
    const bank = findBuiltinBank(id) || findBuiltinBank(DEFAULT_BANK_ID) || getBuiltinBanks()[0];
    if (bank) setBankSelection(bank.id, bank.name, bank.questions, false);
  }
    state.bkt.enabled = false;
}

function syncBankUI() {
  const select = $('#setBank');
  if (select) {
    const options = (window.rcMainEnabled ? ['<option value="' + BKT_SOURCE_ID + '">' + BKT_SOURCE_NAME + ' · 不用选题包</option>'] : []).concat(
      getBuiltinBanks().map((bank) =>
        '<option value="' + esc(bank.id) + '">' + esc(bank.name) + ' · ' + bank.questions.length + ' 题</option>'
      )
    );
    if (state.customBank) {
      options.push('<option value="custom">自定义：' + esc(state.customBank.name) + ' · ' + state.customBank.questions.length + ' 题</option>');
    }
    select.innerHTML = options.join('');
    select.value = state.bkt.enabled ? BKT_SOURCE_ID : state.bankId;
  }
  const list = $('#bankList');
  if (list) {
    const bktChip = '<button type="button" class="bank-chip' + (state.bkt.enabled ? ' is-on' : '') + '" data-bank="' + BKT_SOURCE_ID + '">' +
      '<b>' + BKT_SOURCE_NAME + '</b>' +
      '<small>按真人姓名的学情自动选题 · 与勇者闯关同一套 BKT</small>' +
    '</button>';
    list.innerHTML = (window.rcMainEnabled ? bktChip : '') + getBuiltinBanks().map((bank) =>
      '<button type="button" class="bank-chip' + (!state.bkt.enabled && state.bankId === bank.id ? ' is-on' : '') + '" data-bank="' + esc(bank.id) + '">' +
        '<b>' + esc(bank.name) + '</b>' +
        '<small>' + bank.questions.length + ' 题' + (bank.note ? ' · ' + esc(bank.note) : '') + '</small>' +
      '</button>'
    ).join('') + (state.customBank
      ? '<button type="button" class="bank-chip' + (!state.bkt.enabled && state.bankId === 'custom' ? ' is-on' : '') + '" data-bank="custom">' +
          '<b>自定义：' + esc(state.customBank.name) + '</b><small>' + state.customBank.questions.length + ' 题 · 本机导入</small></button>'
      : '');
  }
  const summary = $('#importSummary');
  if (summary) {
    summary.innerHTML = state.bkt.enabled
      ? '当前使用：<b>' + BKT_SOURCE_NAME + '</b> · 真人的题按姓名从学情出，电脑对手用题包 <b>' + esc(state.bankName) + '</b>'
      : '当前使用：<b>' + esc(state.bankName) + '</b> · ' + state.questions.length + ' 题';
  }
}

let pendingBank = null;

/* ============================================================
   按学情出题（BKT）· 2026-11-28 从勇者闯关移植
   ------------------------------------------------------------
   原来圣谱召唤师只能「一套题包出到底」。现在可以切成按学情出题：
   每次出题都问题库服务要「这个真人姓名」的下一题，选题器与勇者闯关的
   实时 BKT 完全同源（同一个年级/册次上限、同一份老师指定薄弱点），
   判题在服务端完成、作答写回学情；迷雾卡重做按复习记，不重复计数。
   题包没删：老师指定练某一份时切回题包即可；电脑对手永远用题包出题，
   不占真人的学情题。服务连不上／姓名对不上时自动回落到题包。
   ============================================================ */

const BKT_SOURCE_ID = '__bkt__';
const BKT_API = '/api/public/summoner';
const BKT_SOURCE_NAME = '按学情出题（BKT）';

function bktNameOfPlayer(p) {
  if (!p || p.ai) return '';
  return String(p.name || '').trim().slice(0, 40);
}

/* 每名真人一个练习：同一台设备 1–4 名真人时各自按自己的学情出题 */
function bktSlot(p) {
  const key = String(p && p.id != null ? p.id : '0');
  const name = bktNameOfPlayer(p);
  const cur = state.bkt.players[key];
  if (!cur || cur.name !== name) {
    state.bkt.players[key] = { name, practiceId: '', queue: [], asked: 0, correct: 0, failed: false, exhausted: false };
  }
  return state.bkt.players[key];
}

function bktResetPlayers() {
  state.bkt.players = {};
  state.bkt.warned = false;
}

async function bktPost(path, body) {
  if (!window.rcMainEnabled) throw new Error('未配置隔离题库');
  const res = await fetch(BKT_API + path, {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(body || {}),
    credentials: 'same-origin'
  });
  let data = null;
  try { data = await res.json(); } catch (e) { data = null; }
  if (!res.ok) {
    const detail = data && data.detail;
    const message = detail && (detail.message || detail.code) ? (detail.message || detail.code) : ('HTTP ' + res.status);
    const err = new Error(String(message));
    err.status = res.status;
    throw err;
  }
  return data || {};
}

function bktQuestionOf(payload, practiceId) {
  if (!payload || !payload.id) return null;
  return {
    id: 'bkt-' + payload.id,
    diff: Number(payload.difficulty) || 2,
    kp: String(payload.kp || ''),
    stem: String(payload.stem || ''),
    options: (payload.options || []).map(String),
    answer: -1,
    explain: '',
    images: (payload.images || []).map(String),
    bkt: { practiceId: practiceId, questionId: String(payload.id) }
  };
}

async function bktEnsurePractice(p) {
  const slot = bktSlot(p);
  if (slot.failed || slot.exhausted) return '';
  if (slot.practiceId) return slot.practiceId;
  /* 开局预热和第一次出题可能同时进来：共用同一个建练习请求，
     否则会建出两份练习、题和判题对不上（409「这道题不属于本次练习」）。 */
  if (slot.pending) return slot.pending;
  const name = bktNameOfPlayer(p);
  if (!name) { slot.failed = true; return ''; }
  toast('正在按「' + name + '」的学情出题…');
  slot.pending = (async () => {
    try {
      const data = await bktPost('/practice', { studentName: name });
      slot.practiceId = String(data.practiceId || '');
      slot.queue = [];
      const first = bktQuestionOf(data.question, slot.practiceId);
      if (first) slot.queue.push(first);
      return slot.practiceId;
    } catch (err) {
      slot.failed = true;
      slot.error = err.message;
      if (!state.bkt.warned) {
        state.bkt.warned = true;
        toast('按学情出题暂不可用，先用题包：' + err.message, 'bad');
      }
      return '';
    } finally {
      slot.pending = null;
    }
  })();
  return slot.pending;
}

async function bktTakeQuestion(p) {
  const slot = bktSlot(p);
  if (slot.queue && slot.queue.length) return slot.queue.shift();
  if (!(await bktEnsurePractice(p))) return null;
  if (slot.queue.length) return slot.queue.shift();
  try {
    const data = await bktPost('/practice/' + encodeURIComponent(slot.practiceId) + '/next', {});
    const q = bktQuestionOf(data.question, slot.practiceId);
    /* 题池出完了：这一局剩下的题回落题包，不再反复问服务端 */
    if (!q) slot.exhausted = true;
    return q;
  } catch (err) {
    slot.failed = true;
    return null;
  }
}

async function bktAnswer(p, q, index, review) {
  const slot = bktSlot(p);
  if (!slot.practiceId || !q || !q.bkt) return null;
  const clientId = 'sbkt-' + q.bkt.questionId + '-' + Date.now() + '-' + Math.random().toString(36).slice(2, 8);
  try {
    const data = await bktPost('/practice/' + encodeURIComponent(slot.practiceId) + '/answer', {
      questionId: Number(q.bkt.questionId),
      choice: index,
      clientRequestId: clientId,
      phase: review ? 'review' : 'initial'
    });
    const next = bktQuestionOf(data.nextQuestion, slot.practiceId);
    if (next) slot.queue.push(next);
    else if (data.exhausted) slot.exhausted = true;
    if (typeof data.asked === 'number') slot.asked = data.asked;
    if (typeof data.correctCount === 'number') slot.correct = data.correctCount;
    return data.feedback || null;
  } catch (err) {
    return null;
  }
}

async function bktVerify(q, index) {
  if (!q || !q.bkt) return null;
  try {
    const data = await bktPost('/practice/' + encodeURIComponent(q.bkt.practiceId) + '/verify', {
      questionId: Number(q.bkt.questionId),
      choice: index
    });
    return !!data.correct;
  } catch (err) {
    return null;
  }
}

async function bktHint(q) {
  if (!q || !q.bkt) return null;
  try {
    const data = await bktPost('/practice/' + encodeURIComponent(q.bkt.practiceId) + '/hint',
      { questionId: Number(q.bkt.questionId) });
    const index = Number(data.removeIndex);
    return Number.isFinite(index) && index >= 0 ? index : null;
  } catch (err) {
    return null;
  }
}

/* 开局预热：题目服务第一次要现建题池（约 5–10 秒），别等学生落点才等 */
function bktWarmUp() {
  if (!state.bkt.enabled) return;
  state.players.filter((p) => p && !p.ai && bktNameOfPlayer(p)).forEach((p) => {
    Promise.resolve().then(() => bktEnsurePractice(p).then((pid) => {
      if (!pid) return null;
      const slot = bktSlot(p);
      return slot.queue.length ? null : bktTakeQuestion(p);
    })).catch(() => {});
  });
}

/* 切到「按学情出题」 */
function enableBktSource(opts) {
  const persist = !opts || opts.persist !== false;
  state.bkt.enabled = true;
  bktResetPlayers();
  if (persist) saveJSON(STORAGE_KEYS.bankId, { bankId: state.bankId, source: 'bkt' });
  /* 题源下拉/题包卡片必须跟着切，否则准备页仍显示旧题包 */
  syncBankUI();
  if (persist) {
    renderAll();
    toast('已切到按学情出题 · 真人的题按姓名从学情出');
  }
}

/* ============================================================
   学生版新手引导（第一次进圣谱召唤师时）
   ------------------------------------------------------------
   学生入口（/student/ 里内嵌的召唤师，或直接开 /summoner-game/student.html）第一次进来，
   先给三屏：怎么打 → **先选自己的题包** → 准备页怎么设。
   - 题包必须亲手点一次（不点就进不了下一步），因为选错年级学生根本答不出来；
   - 选择按**学生名字**记在本机：下次进来自动套回他自己的那份，
     上一位同学选的题包不会留给他；
   - 之后在「题包」里想换，会先弹一句确认（老师端不受影响）。
   ============================================================ */

const STUDENT_GUIDE_KEY = 'rc-demo.summoner.studentguide.v1';
const STUDENT_BANK_KEY = 'rc-demo.summoner.studentbank.v1';

/* 学生版判定：/student/ 里内嵌、直接开 student.html，或手动 ?student=1 / ?guide=1 */
function isStudentMode() {
  try {
    const params = new URLSearchParams(location.search);
    if (params.get('student') === '1' || params.get('guide') === '1') return true;
    if (/\/summoner-game\/student\.html$/i.test(location.pathname)) return true;
    if (window.top !== window.self && /^\/student\//.test(window.top.location.pathname)) return true;
  } catch (e) { /* 跨域拿不到 top 就当教师端 */ }
  return false;
}

/* 学生入口登录时把名字写进 sessionStorage.privateDemoSeat（同源，iframe 里读得到） */
function studentName() {
  try {
    return String(sessionStorage.getItem('privateDemoSeat') || '').replace(/[<>&"']/g, '').trim().slice(0, 12);
  } catch (e) { return ''; }
}

function studentSeatKey() { return studentName() || '本机'; }

function loadStudentMap(key) {
  const all = loadJSON(key, {});
  return all && typeof all === 'object' && !Array.isArray(all) ? all : {};
}

function rememberStudentBank(id) {
  if (!id) return;
  const map = loadStudentMap(STUDENT_BANK_KEY);
  map[studentSeatKey()] = id;
  saveJSON(STUDENT_BANK_KEY, map);
}

function studentBankId() {
  const map = loadStudentMap(STUDENT_BANK_KEY);
  const id = map[studentSeatKey()];
  return id && bankNameOf(id) ? id : '';
}

function guideSeen() {
  const map = loadStudentMap(STUDENT_GUIDE_KEY);
  return !!map[studentSeatKey()];
}

function markGuideSeen() {
  const map = loadStudentMap(STUDENT_GUIDE_KEY);
  map[studentSeatKey()] = Date.now();
  saveJSON(STUDENT_GUIDE_KEY, map);
}

function bankNameOf(id) {
  if (!id) return '';
  if (id === BKT_SOURCE_ID) return BKT_SOURCE_NAME;
  if (id === 'custom') return state.customBank ? state.customBank.name : '';
  const bank = findBuiltinBank(id);
  return bank ? bank.name : '';
}

/* 把本机记住的学生题包套回去（找不到就返回 false，走引导） */
function adoptStudentBank() {
  const mine = studentBankId();
  if (!mine) return false;
  if (mine === BKT_SOURCE_ID) {
    state.bkt.enabled = true;
    syncBankUI();
    return true;
  }
  if (mine === 'custom') {
    if (!state.customBank) return false;
    setBankSelection('custom', state.customBank.name, state.customBank.questions, false);
    return true;
  }
  const bank = findBuiltinBank(mine);
  if (!bank) return false;
  setBankSelection(bank.id, bank.name, bank.questions, false);
  return true;
}

const guide = { step: 0, choice: '' };

function openStudentGuide(opts) {
  const dlg = $('#studentGuide');
  if (!dlg) { if (!state.started) openPrep(); return; }
  guide.step = 0;
  guide.choice = studentBankId() || DEFAULT_BANK_ID;
  if (guide.choice && !bankNameOf(guide.choice)) guide.choice = '';
  renderStudentGuide();
  if (!dlg.open) dlg.showModal();
  sfx('page');
}

function renderStudentGuideBanks() {
  const box = $('#sgBanks');
  if (!box) return;
  const banks = getBuiltinBanks();
  if (state.customBank) {
    banks.push({ id: 'custom', name: '自定义：' + state.customBank.name, note: '本机导入', questions: state.customBank.questions });
  }
  const bktCard = '<button class="sg-bank' + (guide.choice === BKT_SOURCE_ID ? ' is-on' : '') + '" type="button" data-sg-bank="' + BKT_SOURCE_ID + '">' +
    '<b>' + BKT_SOURCE_NAME + '</b>' +
    '<small>不用选题包 · 按你的姓名自动出题</small>' +
    '<span class="sg-check" aria-hidden="true">✓</span>' +
  '</button>';
  box.innerHTML = (window.rcMainEnabled ? bktCard : '') + banks.map((bank) =>
    '<button class="sg-bank' + (guide.choice === bank.id ? ' is-on' : '') + '" type="button" data-sg-bank="' + esc(bank.id) + '">' +
      '<b>' + esc(bank.name) + '</b>' +
      /* 卡片上只写题数，别把「大富翁题包」这类来源说明也塞进去，卡片高度好对齐 */
      '<small>' + bank.questions.length + ' 题' + (bank.id === 'custom' ? ' · 本机导入' : '') + '</small>' +
      '<span class="sg-check" aria-hidden="true">✓</span>' +
    '</button>'
  ).join('');
  box.querySelectorAll('.sg-bank').forEach((el) => {
    el.addEventListener('click', () => {
      guide.choice = el.dataset.sgBank;
      renderStudentGuide();
      sfx('click');
    });
  });
}

function renderStudentGuide() {
  const dlg = $('#studentGuide');
  if (!dlg) return;
  $$('#studentGuide .sg-pane').forEach((pane) => pane.classList.toggle('is-on', Number(pane.dataset.sg) === guide.step));
  $$('#sgDots i').forEach((dot, i) => dot.classList.toggle('is-on', i === guide.step));
  const back = $('#sgBack');
  const next = $('#sgNext');
  if (back) back.hidden = guide.step === 0;
  if (next) {
    next.textContent = guide.step === 2 ? '开始远征 →' : '下一步 →';
    next.disabled = guide.step === 1 && !guide.choice;
  }
  renderStudentGuideBanks();
  const cur = $('#sgCurrent');
  if (cur) {
    const name = bankNameOf(guide.choice);
    cur.textContent = name
      ? '已选：' + name + ' —— 这一局就用它出题。'
      : '还没选：点上面任意一份（推荐「按学情出题」）。';
    cur.classList.toggle('is-on', !!name);
  }
  const where = $('#sgWhere');
  if (where) {
    where.textContent = '当前学生：' + studentSeatKey() +
      (guide.step === 1 && !guide.choice ? ' · 请先选一份题源' : '');
  }
}

function guideGo(delta) {
  if (delta > 0) {
    if (guide.step === 1 && !guide.choice) { toast('先选一份题源（按学情出题 或 题包），再点下一步', 'bad'); return; }
    if (guide.step >= 2) { finishStudentGuide(); return; }
  }
  guide.step = Math.max(0, Math.min(2, guide.step + delta));
  renderStudentGuide();
}

function finishStudentGuide() {
  if (!guide.choice) { guide.step = 1; renderStudentGuide(); toast('先选一份题源', 'bad'); return; }
  if (guide.choice === BKT_SOURCE_ID) enableBktSource({ persist: false });
  else switchBank(guide.choice);
  rememberStudentBank(guide.choice);
  markGuideSeen();
  const prepOpen = !!($('#prepDialog') && $('#prepDialog').open);
  const dlg = $('#studentGuide');
  if (dlg && dlg.open) dlg.close();
  if (prepOpen) { fillPrep(); renderAll(); return; }
  if (!state.started) enterAfterGate(loadJSON(STORAGE_KEYS.save, null));
}

function esc(value) {
  return String(value == null ? '' : value).replace(/[&<>"']/g, (c) =>
    ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c]));
}

function normalizeDiff(value) {
  if (typeof value === 'number' && Number.isFinite(value)) {
    return Math.max(1, Math.min(3, Math.round(value)));
  }
  const s = String(value || '').toLowerCase();
  if (/hard|难|advanced|level_?[45]|困难/.test(s)) return 3;
  if (/medium|中|level_?[23]/.test(s)) return 2;
  return 1;
}

function kpText(q) {
  const raw = q.knowledge_points || q.knowledgePoints || q.knowledge_point || q.kp_names || [];
  if (Array.isArray(raw)) {
    return raw.map((x) => (typeof x === 'string' ? x : (x && (x.name || x.title || x.label)) || '')).join(' ');
  }
  return String(raw || '');
}

function resolveAnswer(raw, options) {
  if (typeof raw === 'number' && Number.isFinite(raw)) {
    if (raw >= 0 && raw <= 3) return raw;
    if (raw >= 1 && raw <= 4) return raw - 1;
    return -1;
  }
  const s = String(raw == null ? '' : raw).trim();
  if (!s) return -1;
  const letter = s.toUpperCase().match(/^([A-D])(?:[.、:：)]|\s|$)/);
  if (letter) return letter[1].charCodeAt(0) - 65;
  if (/^[1-4]$/.test(s)) return Number(s) - 1;
  const idx = options.findIndex((o) => String(o).trim() === s);
  return idx;
}

function normalizeQuestion(q, index, baseUrl, fallbackDiff) {
  const stem = q.stem || q.content || q.question || q.title || q.text || '';
  let options = q.options || q.choices || q.option_list || q.optionList || [];
  if (!Array.isArray(options) && options && typeof options === 'object') {
    options = Object.keys(options).sort().map((k) => options[k]);
  }
  options = options.map((o) => {
    const text = typeof o === 'string' ? o : (o.text || o.label || o.content || '');
    return String(text).replace(/^[A-D][.、:：)]\s*/, '').trim();
  }).filter(Boolean);
  if (!stem || options.length < 2) return null;
  const rawAnswer = q.answer != null ? q.answer : (q.correctAnswer != null ? q.correctAnswer : q.correct_answer);
  let answer = resolveAnswer(rawAnswer, options);
  if (answer < 0 || answer >= options.length) return null;
  if (options.length < 4) {
    while (options.length < 4) options.push('（略）');
  }
  const images = (q.image_paths || q.imagePaths || q.images || []).map((src) => {
    const raw = typeof src === 'string' ? src : (src && (src.url || src.path)) || '';
    if (!raw) return '';
    try {
      return baseUrl && /^https?:/.test(baseUrl) ? new URL(raw, baseUrl).href : raw;
    } catch (e) {
      return raw;
    }
  }).filter(Boolean);
  return {
    id: String(q.id || q.source_question_id || ('imp-' + index + '-' + Math.random().toString(36).slice(2, 6))),
    diff: normalizeDiff(q.difficulty || q.level || q.contentDifficulty || fallbackDiff),
    kp: kpText(q).slice(0, 24),
    stem: String(stem).trim(),
    options: options.slice(0, 4).map((o) => String(o)),
    answer,
    explain: String(q.explanation || q.explain || q.analysis || '').replace(/^[A-D]\s*\n+/, '').trim(),
    images
  };
}

function normalizeBank(raw, baseUrl) {
  const list = Array.isArray(raw) ? raw
    : (raw.questions || raw.items || raw.data || raw.question_list || []);
  const fallbackDiff = raw && !Array.isArray(raw)
    ? (raw.contentDifficulty || raw.difficulty || raw.level) : undefined;
  const out = [];
  const ids = new Set();
  let skipped = 0;
  list.forEach((q, i) => {
    const n = normalizeQuestion(q, i, baseUrl, fallbackDiff);
    if (!n) { skipped++; return; }
    let id = n.id;
    let k = 2;
    while (ids.has(id)) { id = n.id + '-' + k++; }
    ids.add(id);
    out.push({ ...n, id });
  });
  return { questions: out, skipped };
}

function summarizeBank(result, name, source) {
  const counts = { 1: 0, 2: 0, 3: 0 };
  result.questions.forEach((q) => { counts[q.diff] = (counts[q.diff] || 0) + 1; });
  const parts = [1, 2, 3].map((d) => ['简单', '中等', '困难'][d - 1] + ' ' + (counts[d] || 0));
  return '<b>' + esc(name) + '</b> · ' + result.questions.length + ' 题（跳过 ' + result.skipped + '）' +
    (source ? '<br><small style="opacity:.7">' + esc(source) + '</small>' : '') +
    '<br>' + parts.join(' · ') +
    '<br><small style="opacity:.75">所有格子共用这一个题库，导入什么就练什么。</small>';
}

function readImportFile() {
  const file = $('#importFile').files && $('#importFile').files[0];
  if (!file) return;
  const reader = new FileReader();
  reader.onload = () => {
    try {
      const raw = JSON.parse(String(reader.result));
      const result = normalizeBank(raw, file.name);
      finishParse(result, file.name, '文件：' + file.name);
    } catch (e) {
      $('#importSummary').innerHTML = '<span class="bad">解析失败：' + esc(e.message) + '</span>';
    }
  };
  reader.readAsText(file, 'utf-8');
}

function parseImportText() {
  try {
    const raw = JSON.parse($('#importText').value);
    finishParse(normalizeBank(raw, ''), '粘贴题包', '粘贴导入');
  } catch (e) {
    $('#importSummary').innerHTML = '<span class="bad">解析失败：' + esc(e.message) + '</span>';
  }
}

function fetchImportUrl(){toast('外部题包拉取已禁用');}

function finishParse(result, name, source) {
  if (!result.questions.length) {
    $('#importSummary').innerHTML = '<span class="bad">没有解析到可用题目，请检查字段（题干 / 四个选项 / 答案）。</span>';
    pendingBank = null;
    $('#importApply').disabled = true;
    return;
  }
  pendingBank = { questions: result.questions, name };
  $('#importSummary').innerHTML = summarizeBank(result, name, source) +
    '<br><small>当前使用：' + esc(state.bankName) + ' · ' + state.questions.length + ' 题</small>';
  $('#importApply').disabled = false;
}

function applyBank() {
  if (!pendingBank) return;
  state.customBank = { name: pendingBank.name, questions: pendingBank.questions.slice() };
  saveJSON(STORAGE_KEYS.customBank, state.customBank);
  setBankSelection('custom', state.customBank.name, state.customBank.questions);
  $('#importApply').disabled = true;
  pendingBank = null;
  $('#importSummary').innerHTML = '已应用：<b>' + esc(state.bankName) + '</b> · ' + state.questions.length + ' 题';
  toast('题包已应用');
  renderAll();
}

function resetBank() {
  const bank = findBuiltinBank(DEFAULT_BANK_ID) || getBuiltinBanks()[0];
  if (!bank) return;
  /* 学生版走 chooseBank：换掉自己登记的题包要先确认 */
  if (isStudentMode() && studentBankId() && studentBankId() !== bank.id) {
    chooseBank(bank.id);
    if (state.bankId !== bank.id) return;
  } else {
    setBankSelection(bank.id, bank.name, bank.questions);
  }
  pendingBank = null;
  $('#importApply').disabled = true;
  $('#importSummary').innerHTML = '已恢复：<b>' + esc(bank.name) + '</b> · ' + bank.questions.length + ' 题';
  toast('已切换为默认题包：' + bank.name);
  renderAll();
}

function openImport() {
  syncBankUI();
  $('#importApply').disabled = true;
  $('#importDialog').showModal();
}

/* ============================================================
   开局准备 / 卡组构筑
   ------------------------------------------------------------
   同屏多人时每名真人各选一套起始卡组（v40 起）：
   deckChoices[i] 是第 i 名真人的 5 张卡；准备页用顶上的名字标签切换，
   点谁的名字就是在给谁选卡。单人局就只编辑 deckChoices[0]。
   ============================================================ */

/* 一套合法卡组必须正好 5 张、且都是可进卡组的召唤兽；否则视为「还没选好」 */
function normalizeDeckList(list) {
  if (!Array.isArray(list)) return null;
  const ids = list.filter((id) => CREATURES.some((c) => c.id === id && c.stage <= DECK_MAX_STAGE));
  return ids.length === 5 ? ids.slice() : null;
}

/* 从存档 / 配置恢复每名真人的卡组；旧存档只有一套 state.config.deck，就沿用它 */
function initDeckChoices() {
  const savedDecks = Array.isArray(state.config.decks) ? state.config.decks : [];
  const legacy = normalizeDeckList(state.config.deck) || DEFAULT_DECK.slice();
  const seats = Math.max(1, Math.min(MAX_HUMANS, savedDecks.length || 1));
  state.deckChoices = [];
  for (let i = 0; i < seats; i += 1) state.deckChoices.push(normalizeDeckList(savedDecks[i]));
  if (!state.deckChoices[0]) state.deckChoices[0] = legacy.slice();
  state.deckSeat = 0;
  ensureDeckSeats(Math.max(1, Math.min(MAX_HUMANS, Number(state.config.humanCount) || 1)));
}

/* 准备页「真人玩家」当前人数 */
function humanCountFromPrep() {
  const el = $('#setHumans');
  return Math.max(1, Math.min(MAX_HUMANS, Number(el && el.value) || Number(state.config.humanCount) || 1));
}

/* 保证前 count 名真人都有自己的一份卡组。
   新加入的座位默认沿用玩家1 当前的卡组（想改就点他的名字自己选）；
   已经被选过（哪怕暂时不满 5 张）的座位不会被覆盖。 */
function ensureDeckSeats(count) {
  const n = Math.max(1, Math.min(MAX_HUMANS, Number(count) || 1));
  if (!Array.isArray(state.deckChoices)) state.deckChoices = [];
  if (!Array.isArray(state.deckChoices[0]) || !state.deckChoices[0].length) {
    state.deckChoices[0] = (normalizeDeckList(state.config.deck) || DEFAULT_DECK).slice();
  }
  for (let i = 1; i < n; i += 1) {
    if (!Array.isArray(state.deckChoices[i])) state.deckChoices[i] = state.deckChoices[0].slice();
  }
  state.deckSeat = Math.max(0, Math.min(Number(state.deckSeat) || 0, n - 1));
  return n;
}

/* 第 i 名真人的卡组（没初始化时回落到玩家1 的） */
function seatDeckAt(i) {
  const list = Array.isArray(state.deckChoices) ? state.deckChoices[i] : null;
  if (Array.isArray(list) && list.length) return list;
  const first = Array.isArray(state.deckChoices) ? state.deckChoices[0] : null;
  if (Array.isArray(first) && first.length) return first;
  return normalizeDeckList(state.config.deck) || DEFAULT_DECK;
}

/* 准备页当前正在编辑的那份卡组（返回真数组，点选直接改它） */
function activeDeck() {
  ensureDeckSeats(humanCountFromPrep());
  const list = state.deckChoices[state.deckSeat];
  return Array.isArray(list) ? list : state.deckChoices[0];
}

/* 准备页某名真人的显示名（优先读输入框里的最新名字） */
function prepSeatName(i) {
  const rows = $$('[data-human-name]');
  const input = rows[i];
  if (input) {
    const value = String(input.value || '').trim().slice(0, 8);
    return value || ('玩家' + (i + 1));
  }
  const seat = state.humanSeats && state.humanSeats[i];
  return (seat && seat.name) || ('玩家' + (i + 1));
}

/* 六种族特性表：准备页选卡时先看这里，再决定这局带哪几族。
   每个种族一张卡：种族名 + 特性徽章 + 一句效果 + 地形/克制关系，避免玩家靠猜。 */
function renderRaceTraitLegend() {
  const box = $('#raceTraitLegend');
  if (!box) return;
  const order = ['dragon', 'human', 'beast', 'slime', 'elf', 'undead'];
  box.innerHTML = order.map((race) => {
    const r = RACES[race];
    const tr = RACE_TRAIT[race];
    const beats = RACE_BEATS[race];
    const beatenBy = Object.keys(RACE_BEATS).find((k) => RACE_BEATS[k] === race);
    const terrainKey = Object.keys(TERRAINS).find((k) => TERRAINS[k].race === race);
    const terrainLabel = terrainKey ? TERRAINS[terrainKey].label : '无';
    return '<div class="race-trait" data-race="' + race + '" style="--el-color:' + r.color + '">' +
      '<div class="rt-head"><span class="rt-icon">' + RACE_ICONS[race] + '</span><b>' + r.label + '</b><em>' + tr.label + '</em></div>' +
      '<div class="rt-short">' + tr.short + '</div>' +
      '<p class="rt-desc">' + esc(tr.desc) + '</p>' +
      '<div class="rt-meta">地形 ' + terrainLabel + ' · 克 ' + (beats ? RACES[beats].label : '—') +
        ' · 被 ' + (beatenBy ? RACES[beatenBy].label : '—') + ' 克</div>' +
      '</div>';
  }).join('');
}

function renderDeckPicker() {
  const grid = $('#deckGrid');
  if (!grid) return;
  renderRaceTraitLegend();
  const deck = activeDeck();
  const deckPool = CREATURES.filter((c) => c.stage <= DECK_MAX_STAGE);
  grid.innerHTML = deckPool.map((c) => {
    const picked = deck.includes(c.id);
    const race = RACES[c.race];
    const rarity = RARITY_BY_STAGE[c.stage] || 'ordinary';
    return '<button class="card' + (picked ? ' is-picked' : '') + '" type="button" data-deck="' + c.id + '" data-rarity="' + rarity + '" style="--el-color:' + race.color + '">' +
      '<span class="pick-check">✓</span>' +
      '<span class="card-cost">✦ ' + c.cost + '</span>' +
      '<span class="card-el">' + RACE_ICONS[c.race] + '</span>' +
      '<span class="card-art">' + petIconHtml(c, 'card-pet') + '</span>' +
      '<span class="card-name">' + esc(c.name) + '</span>' +
      '<span class="card-ability" title="' + esc(traitOf(c.race).desc) + '">' + race.label + ' · ' + traitLabel(c.race) + '</span>' +
      '<span class="card-stats"><span class="st">攻 <b>' + c.st + '</b></span><span class="hp">血 <b>' + c.hp + '</b></span></span>' +
      (c.stage === 3 ? '<span class="card-gate">王牌 · 需 2 只同族兽</span>'
        : c.stage === 2 ? '<span class="card-gate">需 1 只同族兽</span>' : '') +
      '</button>';
  }).join('');
  grid.querySelectorAll('[data-deck]').forEach((el) => {
    el.addEventListener('click', () => toggleDeckPick(el.dataset.deck));
  });
  updateDeckUI();
}

/* 组卡约束：同族最多 2 张 —— 保证你的卡组至少 3 个种族，
   这样对手无论带什么族，都不可能在种族共鸣上一面倒。 */
const MAX_SAME_RACE = 2;     // 同族最多 2 张 → 5 张卡至少 3 个种族
const MIN_STAGE1 = 2;        // 至少 2 张 1 阶，保证开局手里有便宜卡可打
/* 3 阶（传说）可以带 1 张，但不能开局就拍 —— 要先满足「部署前提」：
   2 阶需名下已有 1 只同族兽；3 阶需已有 2 只同族兽（训兽通灵，先养小再唤大）。 */
const DECK_MAX_STAGE = 3;
const MAX_STAGE3 = 1;

function deckRaceCount(list) {
  return new Set(list.map((id) => {
    const c = CREATURES.find((x) => x.id === id);
    return c ? c.race : '';
  }).filter(Boolean)).size;
}

function deckRaceOf(list, race) {
  return list.filter((id) => {
    const c = CREATURES.find((x) => x.id === id);
    return c && c.race === race;
  }).length;
}

function deckStageCount(list, stage) {
  return list.filter((id) => {
    const c = CREATURES.find((x) => x.id === id);
    return c && c.stage === stage;
  }).length;
}

/* 取卡组里某一族的全部卡（按 CREATURES 定义） */
function deckRaceCards(list, race) {
  return list.map((id) => CREATURES.find((x) => x.id === id))
    .filter((c) => c && c.race === race);
}

/* 同族「完整进阶链」：1 阶 + 2 阶 + 3 阶各一张（如 学徒 → 剑士 → 国王）。
   这是唯一允许同族带 3 张的情况，否则新部署前提永远凑不出 2 只同族兽。 */
function isFullChain(list, race) {
  const cs = deckRaceCards(list, race);
  if (cs.length !== 3) return false;
  return [1, 2, 3].every((s) => cs.some((c) => c.stage === s));
}

/* 同族张数是否合规：普通情况 ≤2；完整 1-2-3 进阶链允许 3 */
function raceCountOk(list, race) {
  const n = deckRaceCards(list, race).length;
  return n <= MAX_SAME_RACE || isFullChain(list, race);
}

/* 是否带了一组「低阶 + 同族高阶」的进阶组合（现在召唤高阶的前置就是它） */
function hasUpgradeChain(list) {
  const races = new Set(list.map((id) => (CREATURES.find((x) => x.id === id) || {}).race).filter(Boolean));
  return Array.from(races).some((r) => {
    const stages = deckRaceCards(list, r).map((c) => c.stage);
    return stages.indexOf(1) >= 0 && (stages.indexOf(2) >= 0 || stages.indexOf(3) >= 0);
  });
}

function deckIsValid(list) {
  if (list.length !== 5) return false;
  if (deckRaceCount(list) < 3) return false;
  if (deckStageCount(list, 1) < MIN_STAGE1) return false;
  if (deckStageCount(list, 3) > MAX_STAGE3) return false;
  if (!list.every(function (id) {
    const c = CREATURES.find((x) => x.id === id);
    return c && c.stage <= DECK_MAX_STAGE;
  })) return false;
  const races = new Set(list.map((id) => (CREATURES.find((x) => x.id === id) || {}).race).filter(Boolean));
  return Array.from(races).every((r) => raceCountOk(list, r));
}

function toggleDeckPick(id) {
  const deck = activeDeck();
  const idx = deck.indexOf(id);
  const card = CREATURES.find((x) => x.id === id);
  if (!card) return;
  const multi = humanCountFromPrep() > 1;
  const whose = multi ? '「' + prepSeatName(state.deckSeat) + '」的卡组' : '卡组';
  if (idx >= 0) {
    const rest = deck.filter((x) => x !== id);
    if (card.stage === 1 && deckStageCount(rest, 1) < MIN_STAGE1) {
      toast(whose + '里至少留 ' + MIN_STAGE1 + ' 张 1 阶召唤兽打底');
      return;
    }
    deck.splice(idx, 1);
  } else if (deck.length >= 5) {
    toast(whose + '最多选择 5 张');
    return;
  } else if (!raceCountOk(deck.concat(id), card.race)) {
    toast(RACES[card.race].label + ' 最多带 ' + MAX_SAME_RACE + ' 张（凑齐全套 1-2-3 进阶链时可带 3 张）');
    return;
  } else if (card.stage === 3 && deckStageCount(deck, 3) >= MAX_STAGE3) {
    toast('3 阶召唤兽最多带 ' + MAX_STAGE3 + ' 张（它就是你的王牌，但要先有 2 只同族兽才能召唤）');
    return;
  } else {
    deck.push(id);
  }
  renderDeckPicker();
}

/* 准备页顶部的「这是谁的卡组」标签：同屏多人时每人一个，点名字换人 */
function renderDeckSeats() {
  const box = $('#deckSeatTabs');
  const note = $('#deckSeatNote');
  const count = humanCountFromPrep();
  /* 名字输入框改动时标题也要跟着换人（不只在换标签/点卡时才更新） */
  const title = $('#deckHeadTitle');
  if (title) title.textContent = count > 1 ? '起始卡组 · ' + prepSeatName(state.deckSeat) : '起始卡组';
  if (box) {
    box.hidden = count <= 1;
    if (count <= 1) {
      box.innerHTML = '';
    } else {
      box.innerHTML = Array.from({ length: count }, (_, i) => {
        const deck = seatDeckAt(i);
        const ok = deckIsValid(deck);
        const on = i === state.deckSeat;
        return '<button type="button" class="deck-seat-tab' + (on ? ' is-on' : '') + (ok ? '' : ' is-incomplete') +
          '" data-deck-seat="' + i + '" style="--c:' + HUMAN_COLORS[i] + '" aria-pressed="' + on + '">' +
          '<i class="ds-dot"></i><span class="ds-name">' + esc(prepSeatName(i)) + '</span>' +
          '<em>' + (ok ? '就绪' : deck.length + '/5') + '</em></button>';
      }).join('');
      box.querySelectorAll('[data-deck-seat]').forEach((el) => {
        el.addEventListener('click', () => {
          const idx = Number(el.dataset.deckSeat) || 0;
          if (idx === state.deckSeat) return;
          state.deckSeat = idx;
          renderDeckPicker();
          sfx('click');
        });
      });
    }
  }
  if (note) {
    note.hidden = count <= 1;
    if (count > 1) note.textContent = '同屏 ' + count + ' 名真人各选一套：现在在给「' + prepSeatName(state.deckSeat) + '」选，选完点另一个名字换人。';
  }
}

function updateDeckUI() {
  const deck = activeDeck();
  const multi = humanCountFromPrep() > 1;
  const title = $('#deckHeadTitle');
  if (title) title.textContent = multi ? '起始卡组 · ' + prepSeatName(state.deckSeat) : '起始卡组';
  const races = deckRaceCount(deck);
  const s1 = deckStageCount(deck, 1);
  const s2 = deckStageCount(deck, 2);
  const s3 = deckStageCount(deck, 3);
  const deckCountEl = $('#deckCount');
  if (deckCountEl) deckCountEl.textContent = deck.length + ' / 5 · ' + races + ' 个种族 · 1阶 ' + s1 + ' · 2阶 ' + s2 + (s3 ? ' · 3阶 ' + s3 : '');
  renderDeckSeats();
  updatePrepStart();

  const els = deck.map((id) => CREATURES.find((c) => c.id === id)).filter(Boolean);
  const counts = {};
  els.forEach((c) => { counts[c.race] = (counts[c.race] || 0) + 1; });

  let summary;
  if (els.length < 5) {
    summary = '再选 ' + (5 - els.length) + ' 张即可出发（至少 2 张 1 阶；3 阶最多 1 张）。';
  } else if (races < 3) {
    summary = '卡组至少要有 3 个种族（同族最多 2 张），否则换掉几张。';
  } else if (s1 < MIN_STAGE1) {
    summary = '至少要带 ' + MIN_STAGE1 + ' 张 1 阶召唤兽 —— 不然开局抽到的全是贵卡，一张都打不出来。';
  } else if (!hasUpgradeChain(deck)) {
    summary = '建议至少带一组同族进阶（1 阶 + 同族 2 阶，如「学徒 → 剑士」）—— 新部署前提是「先有同族兽才能召唤高阶」，纯高阶卡会卡在手里打不出来。';
  } else {
    const cost = els.reduce((sum, c) => sum + c.cost, 0);
    summary = '种族分布：' + Object.keys(counts).map((k) => RACES[k].label + '×' + counts[k]).join(' · ') +
      '　|　平均召唤费 ' + Math.round(cost / els.length) + ' 魔力' +
      '　|　部署前提：2 阶需 1 只同族兽，3 阶需 2 只同族兽（先养小兽，再唤大兽）';
  }
  $('#deckSummary').textContent = summary;
  /* 开局牌库说明（2026-11-30）：牌库 = 选中的 5 张卡覆盖到的种族里的全部召唤兽，每种 3 张 */
  const poolEl = $('#deckPoolLine');
  if (poolEl) {
    if (deck.length !== 5) {
      poolEl.textContent = '开局牌库：选满 5 张后，牌库 = 这几个种族里的全部召唤兽（每种 3 张）。';
    } else {
      const pool = deckPoolOf(deck);
      const raceNames = pool.races.map((r) => (RACES[r] || {}).label || r).join(' / ');
      poolEl.innerHTML = '开局牌库：<b>' + raceNames + '</b> · ' + pool.kinds + ' 种召唤兽 × 3 张 = <b>' + pool.total +
        ' 张</b> · 发完开局手牌（5 张）后剩 ' + pool.afterDeal + ' 张';
    }
  }
}

/* 随机生成一套合法卡组：5 张、≥3 族、1 阶≥2、3 阶≤1，且必定带「低阶 + 同族高阶」进阶组合
   （新部署前提是「先有同族兽才能召唤高阶」，随机到一堆互不相干的高阶卡会全卡在手里）。 */
function randomValidDeck() {
  const chains = {};
  CREATURES.forEach((c) => {
    if (c.stage <= DECK_MAX_STAGE) {
      chains[c.race] = chains[c.race] || {};
      chains[c.race][c.stage] = c.id;
    }
  });
  const chainRaces = Object.keys(chains).filter((r) => chains[r][1] && chains[r][2]);
  if (!chainRaces.length) return DEFAULT_DECK.slice();

  for (let attempt = 0; attempt < 400; attempt++) {
    const main = chainRaces[rand(chainRaces.length)];
    const picked = [chains[main][1], chains[main][2]];
    /* 一半概率补上 3 阶，凑成完整 1-2-3 进阶链（这样王牌也有路可走） */
    if (chains[main][3] && Math.random() < 0.5) picked.push(chains[main][3]);

    while (picked.length < 5) {
      const avail = CREATURES.filter((c) => {
        if (c.stage > DECK_MAX_STAGE) return false;
        if (picked.indexOf(c.id) >= 0) return false;
        if (c.stage === 3 && deckStageCount(picked, 3) >= MAX_STAGE3) return false;
        if (!raceCountOk(picked.concat(c.id), c.race)) return false;
        return true;
      });
      if (!avail.length) break;
      picked.push(avail[rand(avail.length)].id);
    }
    if (deckIsValid(picked) && hasUpgradeChain(picked)) return picked;
  }
  return DEFAULT_DECK.slice();
}

function renderMapPreview(svg, map) {
  if (!svg) return;
  const coords = map.coords;
  const nexts = buildNexts(map);
  const cell = 19;
  const pad = 8;
  const cx = ([r, c]) => pad + (c - 1) * cell + cell / 2;
  const cy = ([r, c]) => pad + (r - 1) * cell + cell / 2;
  let html = '';
  /* 连线先画，压在格子下面 */
  coords.forEach((coord, i) => {
    nexts[i].forEach((j) => {
      const b = coords[j];
      if (!b) return;
      const shortcutEdge = Math.abs(coord[0] - b[0]) + Math.abs(coord[1] - b[1]) > 1;
      html += '<line x1="' + cx(coord) + '" y1="' + cy(coord) + '" x2="' + cx(b) + '" y2="' + cy(b) +
        '" stroke="' + (shortcutEdge ? '#c98a6a' : 'rgba(236,212,154,.35)') + '" stroke-width="' + (shortcutEdge ? 1.6 : 1) +
        '"' + (shortcutEdge ? ' stroke-dasharray="3 2"' : '') + '/>';
    });
  });
  map.nodes.forEach((n, i) => {
    const coord = coords[i];
    const x = pad + (coord[1] - 1) * cell + 1.5;
    const y = pad + (coord[0] - 1) * cell + 1.5;
    const kindFill = n.kind === 'castle' ? '#e7cb8c'
      : n.kind === 'proof' ? '#4a350f'
      : n.kind !== 'land' ? '#7fa9c9'
      : n.shortcut ? '#a06a4a'
      : n.tier === 3 ? '#8d4de0'
      : n.tier === 2 ? '#477fd1'
      : '#5c5370';
    html += '<rect x="' + x + '" y="' + y + '" width="' + (cell - 3) + '" height="' + (cell - 3) +
      '" rx="2.5" fill="' + kindFill + '" opacity="' + (n.kind === 'castle' ? 1 : 0.85) + '"/>';
    /* 准备页地图上把法力之证标成金点，一眼能看到在哪几格 */
    if (n.kind === 'proof') {
      html += '<circle cx="' + (x + (cell - 3) / 2) + '" cy="' + (y + (cell - 3) / 2) + '" r="3.1" ' +
        'fill="#ffe9a8" stroke="#6b4c0a" stroke-width="0.9"/>';
    }
  });
  svg.innerHTML = html;
}

function setMapChoice(mapId) {
  const id = MAPS[mapId] ? mapId : 'single';
  state.config.mapId = id;
  $$('#mapOptions .map-option').forEach((el) => {
    el.classList.toggle('is-on', el.dataset.map === id);
    renderMapPreview(el.querySelector('.map-preview'), MAPS[el.dataset.map] || MAP_SINGLE);
  });
}

/* 切换人数后更新阵容预览；autoTarget=true 时顺带把推荐目标填进「目标魔力」下拉 */
function updateLineupPreview(autoTarget) {
  const preview = $('#enemyPreview');
  if (preview) preview.textContent = lineupLine();
  if (autoTarget) {
    const total = Math.max(2, (Number($('#setHumans') && $('#setHumans').value) || 1) + (Number($('#setEnemies') && $('#setEnemies').value) || 0));
    const rec = TARGET_BY_ENEMIES[total - 1];
    const targetSel = $('#setTarget');
    if (targetSel && rec) targetSel.value = String(rec);
  }
}

function lineupTotal() {
  const humans = Math.max(1, Number($('#setHumans') && $('#setHumans').value) || 1);
  const enemies = Math.max(0, Number($('#setEnemies') && $('#setEnemies').value) || 0);
  return humans + enemies;
}

/* 开局就绪：每名真人都有合法卡组 + 总人数 ≥2 */
function invalidDeckSeats() {
  const count = ensureDeckSeats(humanCountFromPrep());
  const bad = [];
  for (let i = 0; i < count; i += 1) if (!deckIsValid(seatDeckAt(i))) bad.push(i);
  return bad;
}

function updatePrepStart() {
  const btn = $('#prepStart');
  if (!btn) return;
  const bad = invalidDeckSeats();
  const ok = !bad.length && lineupTotal() >= 2;
  btn.disabled = !ok;
  btn.title = lineupTotal() < 2
    ? '至少要有 2 名玩家（真人或电脑）才能开局'
    : (bad.length ? prepSeatName(bad[0]) + ' 的起始卡组还没选好（要 5 张合法卡）' : '');
}

/* 准备页阵容预览：真人 + 电脑 + 按总人数推荐的目标魔力 */
function lineupLine() {
  const humans = namesFromInputs();
  const aiCount = Math.max(0, Math.min(MAX_ENEMIES, Number($('#setEnemies') && $('#setEnemies').value) || 0));
  const names = humans.map((seat, i) => seat.name + (humans.length > 1 ? '（' + seat.seconds + ' 秒）' : '（真人）'));
  for (let i = 0; i < aiCount; i += 1) {
    const prof = AI_PROFILES[AI_ORDER[i]] || AI_PROFILES.balanced;
    names.push(prof.name + '（AI）');
  }
  const total = Math.max(2, humans.length + aiCount);
  return '本局阵容：' + names.join('、') + ' · 推荐目标 ' + (TARGET_BY_ENEMIES[total - 1] || 800);
}

function openPrep() {
  fillPrep();
  renderDeckPicker();
  setMapChoice(state.config.mapId || 'single');
  $('#prepDialog').showModal();
}

/* ============================================================
   答题时间（局中也能按 30 秒累加）
   ============================================================ */

function humanPlayers() {
  return state.players.filter(function (p) { return p && !p.ai; });
}

function renderTimeRows() {
  const box = $('#timeRows');
  if (!box) return;
  const humans = humanPlayers();
  box.innerHTML = humans.map(function (p) {
    const idx = state.players.indexOf(p);
    const secs = snapQuizSeconds(p.quizSeconds, 60);
    return '<div class="time-row" style="--c:' + p.color + '">' +
      '<span class="time-name"><i class="time-dot"></i>' + esc(p.name) + '</span>' +
      '<b class="time-count">' + quizTimeLabel(secs) + '</b>' +
      '<button type="button" class="hc-step" data-time-minus="' + idx + '" aria-label="' + esc(p.name) + ' 减少 30 秒"' + (secs <= QUIZ_MIN_SECONDS ? ' disabled' : '') + '>−30</button>' +
      '<button type="button" class="hc-step is-plus" data-time-plus="' + idx + '" aria-label="' + esc(p.name) + ' 增加 30 秒"' + (secs >= QUIZ_MAX_SECONDS ? ' disabled' : '') + '>＋30</button>' +
    '</div>';
  }).join('');
  const note = $('#timeNote');
  if (note) {
    const who = cur();
    const now = who && !who.ai ? (who.name + ' 正在答题：' + quizTimeLabel(quizSecondsOf(who))) : '轮到真人时按各自的时长倒计时';
    note.textContent = '可调范围 ' + quizTimeLabel(QUIZ_MIN_SECONDS) + ' – ' + quizTimeLabel(QUIZ_MAX_SECONDS) + '，每次 30 秒 · ' + now;
  }
}

function updateTimeBtn() {
  const btn = $('#timeBtn');
  if (!btn) return;
  if (!state.started || !state.players.length) { btn.textContent = '答题时间'; return; }
  const who = cur();
  const secs = quizSecondsOf(who);
  btn.textContent = '答题 ' + quizTimeLabel(secs);
}

function bumpPlayerTime(index, delta) {
  const p = state.players[index];
  if (!p) return;
  p.quizSeconds = snapQuizSeconds((Number(p.quizSeconds) || 60) + delta, 60);
  renderTimeRows();
  updateTimeBtn();
  saveGame();
}

function bumpAllPlayerTime(delta) {
  if (!state.started) return;
  let changed = false;
  humanPlayers().forEach(function (p) {
    const next = snapQuizSeconds((Number(p.quizSeconds) || 60) + delta, 60);
    if (next !== p.quizSeconds) { p.quizSeconds = next; changed = true; }
  });
  if (changed) {
    state.config.quizSeconds = humanPlayers().length ? humanPlayers()[0].quizSeconds : state.config.quizSeconds;
    renderTimeRows();
    updateTimeBtn();
    saveGame();
  }
}

function openTimeDialog() {
  if (!state.started || !state.players.length) {
    toast('先在准备页开局，再调答题时间', 'bad');
    return;
  }
  renderTimeRows();
  const dlg = $('#timeDialog');
  if (dlg) dlg.showModal();
}

/* ============================================================
   档案
   ============================================================ */

function openProfile() {
  const p = state.profile;
  const totalQ = state.stats && state.stats.attempts ? state.stats.attempts.length : 0;
  const rightQ = state.stats && state.stats.attempts ? state.stats.attempts.filter(function (a) { return a.correct; }).length : 0;
  $('#profStats').innerHTML =
    '<div class="prof-stat"><span>本局答题</span><b>' + totalQ + '</b></div>' +
    '<div class="prof-stat"><span>本局答对</span><b>' + rightQ + '</b></div>' +
    '<div class="prof-stat"><span>迷雾卡</span><b>' + human().curses.length + '</b></div>' +
    '<div class="prof-stat"><span>法力之证</span><b>' + (human().proofs || 0) + '/' + PROOFS_NEEDED + '</b></div>';
  $('#profBars').innerHTML =
    '<div class="prof-bar" style="--c:#e0b45c">' +
      '<span style="color:#e0b45c">本局进度 · 每局都从头开始，不带跨局成长</span>' +
      '<span class="track"><i style="width:' + Math.min(100, (totalMagic(human()) / state.config.target) * 100) + '%"></i></span>' +
      '<em>总魔力 ' + totalMagic(human()) + ' / ' + state.config.target + '</em></div>';
  const recent = p.wrongBook.slice(-5).reverse();
  $('#profWrong').innerHTML = recent.length
    ? '本局错题：<br>' + recent.map((r) => '· ' + esc(r.q.stem.slice(0, 40))).join('<br>')
    : '本局还没有错题。';
  $('#profileDialog').showModal();
}

function resetProfile() {
  if (!window.confirm('清空熟练度、错题本与战绩？此操作不可撤销。')) return;
  state.profile = emptyProfile();
  saveProfile();
  openProfile();
  toast('档案已清空');
}

/* ============================================================
   事件绑定
   ============================================================ */

function bindEvents() {
  document.addEventListener('click', function (ev) {
    if (!ev.target || !ev.target.closest) return;
    const btn = ev.target.closest('button');
    if (btn && !btn.id.startsWith('battle')) sfx('click');
  }, true);
  $('#rollBtn').addEventListener('click', onRoll);
  $('#helpClose').addEventListener('click', closeHelp);
  /* 学生版新手引导：上一步 / 下一步 / 不能跳过选题包 */
  const sgNext = $('#sgNext');
  if (sgNext) sgNext.addEventListener('click', () => guideGo(1));
  const sgBack = $('#sgBack');
  if (sgBack) sgBack.addEventListener('click', () => guideGo(-1));
  const sgDialog = $('#studentGuide');
  if (sgDialog) {
    sgDialog.addEventListener('cancel', (ev) => {
      if (!guide.choice) { ev.preventDefault(); toast('先点一份题包，再继续', 'bad'); }
    });
  }
  const prepGuideBtn = $('#prepGuide');
  if (prepGuideBtn) {
    if (state.studentMode) prepGuideBtn.hidden = false;
    prepGuideBtn.addEventListener('click', () => openStudentGuide());
  }
  initHelpTabs();
  $('#helpBtn').addEventListener('click', () => {
    initHelpTabs();
    renderVolumeSteps();
    $('#helpDialog').showModal();
  });
  $('#helpDialog').addEventListener('cancel', (e) => { e.preventDefault(); closeHelp(); });

  $('#restartBtn').addEventListener('click', () => { clearSave(); location.reload(); });
  $('#overAgain').addEventListener('click', () => { clearSave(); location.reload(); });
  $('#endGameBtn').addEventListener('click', endGameEarly);
  $('#reviewWrongBtn').addEventListener('click', openReview);
  $('#reviewClose').addEventListener('click', closeReview);
  $('#reviewPrev').addEventListener('click', () => stepReview(-1));
  $('#reviewNext').addEventListener('click', () => stepReview(1));
  $('#reviewWord').addEventListener('click', exportWrongDocx);
  $('#reportExport').addEventListener('click', exportWrongDocx);
  $('#reviewDialog').addEventListener('cancel', (e) => { e.preventDefault(); closeReview(); });

  $('#resumeContinue').addEventListener('click', resumeGame);
  $('#resumeNew').addEventListener('click', discardSaveAndNew);
  $('#resumeDialog').addEventListener('cancel', (e) => e.preventDefault());
  $('#prepDialog').addEventListener('cancel', (e) => e.preventDefault());

  $('#prepStart').addEventListener('click', () => {
    const bad = invalidDeckSeats();
    if (bad.length) {
      /* 谁没选完就把标签切到谁，免得不知道卡在哪位玩家 */
      state.deckSeat = bad[0];
      renderDeckPicker();
      toast(prepSeatName(bad[0]) + ' 的起始卡组还没选好：要 5 张合法卡', 'bad');
      return;
    }
    $('#prepDialog').close();
    startNewGame();
  });
  $('#prepCancel').addEventListener('click', () => {
    $('#prepDialog').close();
    if (state.started) return;
    if (state.studentMode) openStudentGuide();
    else $('#helpDialog').showModal();
  });
  $$('#mapOptions .map-option').forEach((el) => {
    el.addEventListener('click', () => setMapChoice(el.dataset.map));
  });

  const humansSel = $('#setHumans');
  if (humansSel) {
    humansSel.addEventListener('change', () => {
      syncHumanCountBounds();
      ensureDeckSeats(humanCountFromPrep());
      renderHumanConfigs();
      renderDeckPicker();     /* 人数变了：卡组标签跟着加人 / 收人 */
      updateLineupPreview(true);
      updatePrepStart();
    });
  }
  const enemiesSel = $('#setEnemies');
  if (enemiesSel) {
    enemiesSel.addEventListener('change', () => {
      syncHumanCountBounds();
      renderHumanConfigs();
      updateLineupPreview(true);
      updatePrepStart();
    });
  }
  /* 学生答题时间：点一下 ±30 秒就累加 */
  const timeMinus = $('#quizTimeMinus');
  if (timeMinus) timeMinus.addEventListener('click', () => bumpQuizTime(-QUIZ_STEP_SECONDS));
  const timePlus = $('#quizTimePlus');
  if (timePlus) timePlus.addEventListener('click', () => bumpQuizTime(QUIZ_STEP_SECONDS));
  const humanConfigs = $('#humanConfigs');
  if (humanConfigs) {
    humanConfigs.addEventListener('click', (ev) => {
      const minus = ev.target.closest ? ev.target.closest('[data-time-minus]') : null;
      const plus = ev.target.closest ? ev.target.closest('[data-time-plus]') : null;
      if (minus) setHumanTime(Number(minus.dataset.timeMinus), -QUIZ_STEP_SECONDS);
      if (plus) setHumanTime(Number(plus.dataset.timePlus), QUIZ_STEP_SECONDS);
      updateLineupPreview(false);
    });
    humanConfigs.addEventListener('input', () => { updateLineupPreview(false); renderDeckSeats(); });
  }

  $('#deckRandom').addEventListener('click', () => {
    /* 只给当前标签下这名真人随机一套；其他人的卡组不动 */
    const deck = activeDeck();
    const next = randomValidDeck();
    deck.length = 0;
    next.forEach((id) => deck.push(id));
    renderDeckPicker();
    if (humanCountFromPrep() > 1) toast('已给「' + prepSeatName(state.deckSeat) + '」随机一套卡组', 'good');
  });

  const rotateClose = $('#rotateTipClose');
  if (rotateClose) rotateClose.addEventListener('click', () => hideRotateTip(true));
  const rotateGo = $('#rotateTipGo');
  if (rotateGo) rotateGo.addEventListener('click', () => { sfx('click'); enterLandscape(); });
  const rotateBtn = $('#rotateBtn');
  if (rotateBtn) rotateBtn.addEventListener('click', () => { sfx('click'); enterLandscape(); });
  const rotateExitBtn = $('#rotateExitBtn');
  if (rotateExitBtn) rotateExitBtn.addEventListener('click', () => { sfx('click'); exitLandscape(); });
  const rotateFloatBtn = $('#rotateFloatBtn');
  if (rotateFloatBtn) rotateFloatBtn.addEventListener('click', () => { sfx('click'); exitLandscape(); });
  /* 父页面（学生入口）进入/退出横屏时同步状态，保证「退出横屏」按钮出现/消失 */
  window.addEventListener('message', (event) => {
    if (event.origin !== location.origin) return;
    const data = event.data || {};
    if (data.type === 'summoner:landscape:state') {
      parentLandscape = !!data.on;
      updateRotateAffordance();
    }
  });
  const rotateHelpClose = $('#rotateHelpClose');
  if (rotateHelpClose) rotateHelpClose.addEventListener('click', () => $('#rotateHelpDialog').close());
  /* 说明弹窗盖住棋盘时（典型的 iPhone / 全屏里锁不了方向），弹窗里也要给出口 */
  const rotateHelpExit = $('#rotateHelpExit');
  if (rotateHelpExit) rotateHelpExit.addEventListener('click', () => {
    $('#rotateHelpDialog').close();
    exitLandscape();
  });
  let rotateResizeTimer = 0;
  const onViewportChange = () => {
    /* 父页面退出横屏后 iframe 回到竖屏：状态收回来 */
    if (parentLandscape && portraitNow()) parentLandscape = false;
    updateRotateAffordance();
    clearTimeout(rotateResizeTimer);
    rotateResizeTimer = setTimeout(maybeShowRotateTip, 180);
  };
  window.addEventListener('resize', onViewportChange);
  window.addEventListener('orientationchange', onViewportChange);
  document.addEventListener('fullscreenchange', () => {
    /* 学生自己用系统手势退了全屏：状态跟着收回来 */
    if (!document.fullscreenElement && !parentLandscapeNow()) selfRotate = false;
    updateRotateAffordance();
    maybeShowRotateTip();
  });
  updateRotateAffordance();

  $('#bankBtn').addEventListener('click', openImport);
  $('#prepBank').addEventListener('click', openImport);
  const bankSelect = $('#setBank');
  if (bankSelect) bankSelect.addEventListener('change', () => chooseBank(bankSelect.value));
  const bankList = $('#bankList');
  if (bankList) {
    bankList.addEventListener('click', (ev) => {
      const chip = ev.target && ev.target.closest ? ev.target.closest('[data-bank]') : null;
      if (chip) chooseBank(chip.dataset.bank);
    });
  }
  $('#profileBtn').addEventListener('click', openProfile);
  $('#profClose').addEventListener('click', () => $('#profileDialog').close());
  $('#profReset').addEventListener('click', resetProfile);

  /* 局中答题时间：顶栏按钮打开，里面每名真人 ±30 秒 */
  const timeBtn = $('#timeBtn');
  if (timeBtn) timeBtn.addEventListener('click', openTimeDialog);
  const timeRows = $('#timeRows');
  if (timeRows) {
    timeRows.addEventListener('click', (ev) => {
      const minus = ev.target.closest ? ev.target.closest('[data-time-minus]') : null;
      const plus = ev.target.closest ? ev.target.closest('[data-time-plus]') : null;
      if (minus) bumpPlayerTime(Number(minus.dataset.timeMinus), -QUIZ_STEP_SECONDS);
      if (plus) bumpPlayerTime(Number(plus.dataset.timePlus), QUIZ_STEP_SECONDS);
    });
  }
  const timeAllPlus = $('#timeAllPlus');
  if (timeAllPlus) timeAllPlus.addEventListener('click', () => bumpAllPlayerTime(QUIZ_STEP_SECONDS));
  const timeAllMinus = $('#timeAllMinus');
  if (timeAllMinus) timeAllMinus.addEventListener('click', () => bumpAllPlayerTime(-QUIZ_STEP_SECONDS));
  const timeClose = $('#timeClose');
  if (timeClose) timeClose.addEventListener('click', () => $('#timeDialog').close());
  $('#reviewClose').addEventListener('click', () => $('#reviewDialog').close());

  let importTimer = 0;
  $('#importTabs').querySelectorAll('.tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      const name = tab.dataset.tab;
      $('#importTabs').querySelectorAll('.tab').forEach((t) => t.classList.toggle('is-on', t === tab));
      $$('.import-pane').forEach((pane) => { pane.hidden = pane.dataset.pane !== name; });
    });
  });
  $('#importFile').addEventListener('change', readImportFile);
  $('#importText').addEventListener('input', () => {
    clearTimeout(importTimer);
    importTimer = setTimeout(() => {
      const text = $('#importText').value.trim();
      if (text) parseImportText();
    }, 500);
  });
  $('#importFetch').addEventListener('click', fetchImportUrl);
  $('#importApply').addEventListener('click', applyBank);
  $('#importReset').addEventListener('click', resetBank);
  $('#importClose').addEventListener('click', () => $('#importDialog').close());

  $('#quizContinue').addEventListener('click', continueQuiz);
  $('#quizReportBtn')?.addEventListener('click', toggleQuizReport);
  $('#quizReportCancel')?.addEventListener('click', () => {
    const panel = $('#quizReportPanel');
    const btn = $('#quizReportBtn');
    if (panel) panel.hidden = true;
    if (btn) { btn.setAttribute('aria-expanded', 'false'); btn.classList.remove('is-open'); }
  });
  $('#quizReportPanel')?.addEventListener('submit', submitQuizReport);
  $('#quizReportTypes')?.addEventListener('change', invalidateReportRequest);
  $('#quizReportDesc')?.addEventListener('input', invalidateReportRequest);
  $('#quizInsight').addEventListener('click', useInsight);
  $('#quizDialog').addEventListener('cancel', (e) => e.preventDefault());
  $('#choiceDialog').addEventListener('cancel', (e) => { e.preventDefault(); finishChoice(null); });
  $('#battleDialog').addEventListener('cancel', (e) => { e.preventDefault(); });
  $('#targetCancel').addEventListener('click', () => cancelTargeting(false));
  if ($('#choicePeek')) $('#choicePeek').addEventListener('click', () => togglePeek($('#choiceDialog')));
  if ($('#battlePeek')) $('#battlePeek').addEventListener('click', () => togglePeek($('#battleDialog')));
  if ($('#peekRestore')) $('#peekRestore').addEventListener('click', expandPeek);
  if ($('#tileClose')) $('#tileClose').addEventListener('click', () => { const d = $('#tileDialog'); if (d.open) d.close(); });
  if ($('#tileDiscard')) $('#tileDiscard').addEventListener('click', discardHandCard);
  if ($('#tileDialog')) $('#tileDialog').addEventListener('close', () => { cardInfoCard = null; });
  $('#reportCopy').addEventListener('click', copyReport);

  $('#soundBtn').addEventListener('click', () => {
    state.audio = !state.audio;
    state.config.sound = state.audio;
    saveJSON(STORAGE_KEYS.config, state.config);
    if (!state.audio) stopBgm();
    else if (state.started) playBgm('field');
    updateSoundBtn();
    renderVolumeSteps();
    if (state.audio) sfx('ok');
  });

  /* 玩法 → 界面与操作：四档音量 + 试听 */
  const volRow = $('#volRow');
  if (volRow) {
    volRow.addEventListener('click', (ev) => {
      const btn = ev.target.closest ? ev.target.closest('[data-vol]') : null;
      if (btn) { setVolumeStep(Number(btn.dataset.vol)); return; }
      if (ev.target.closest && ev.target.closest('#volTest')) testVolume();
    });
    renderVolumeSteps();
  }

  $('#board').addEventListener('click', (e) => {
    const tile = e.target.closest('.tile');
    if (!tile) return;
    const i = Number(tile.dataset.tile);
    if (state.targeting) resolveTarget(i);
    else showTileInfo(i);
  });

  document.addEventListener('keydown', (e) => {
    if (e.key === 'Escape' && state.targeting) {
      e.preventDefault();
      cancelTargeting(false);
      return;
    }
    if (!quizState && e.key === 'Enter' && !state.gameOver && !state.busy && !cur().ai) {
      const btn = $('#rollBtn');
      if (btn && !btn.disabled) { e.preventDefault(); btn.click(); }
      return;
    }
    if (!quizState) return;
    if (!quizState.answered) {
      const key = e.key.toUpperCase();
      const byLetter = 'ABCD'.indexOf(key);
      const byNumber = '1234'.indexOf(key);
      if (byLetter >= 0) submitAnswer(byLetter);
      else if (byNumber >= 0) submitAnswer(byNumber);
    } else if (e.key === 'Enter') {
      e.preventDefault();
      continueQuiz();
    }
  });

  window.addEventListener('pagehide', saveGame);
  document.addEventListener('visibilitychange', () => { if (document.hidden) saveGame(); });
}

/* 玩法总览：左侧目录 ↔ 右侧详情 */
function initHelpTabs() {
  const nav = $('#helpNav');
  if (!nav || nav.dataset.bound) return;
  nav.dataset.bound = '1';
  nav.addEventListener('click', (e) => {
    const btn = e.target.closest('[data-help]');
    if (!btn) return;
    const key = btn.dataset.help;
    nav.querySelectorAll('[data-help]').forEach((b) => b.classList.toggle('is-on', b === btn));
    $$('#helpPanes .help-pane').forEach((pane) => pane.classList.toggle('is-on', pane.dataset.pane === key));
    const panes = $('#helpPanes');
    if (panes) panes.scrollTop = 0;
    sfx('click');
  });
}

function closeHelp() {
  const dlg = $('#helpDialog');
  if (dlg.open) dlg.close();
  if (!state.started) openPrep();
}

/* ============================================================
   启动
   ============================================================ */

window.addEventListener('DOMContentLoaded', init);


