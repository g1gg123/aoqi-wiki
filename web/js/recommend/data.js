// 推荐攻阵页（#/recommend）的纯函数层：模式/禁选规范化、Wilson 区间展示、排行榜与
// 养成差异视图、请求体构造、live→recommend 交接参数、XSS 转义。
// 只做纯函数，不读 DOM、不联网，供页面与 Node 自检共用。
export { boardCells } from "../arena/data.js";

// ---------------------------------------------------------------- 口径红线

//: 两条强制提示文案（与后端 arena_config.REDLINES 逐字一致；页面常驻横幅原样展示）
export const REDLINES = ["模拟参考，不承诺真实胜率", "星灵/星神/养成方案不随阵型代码自动同步"];
export const REFERENCE_NOTE = "Wilson 95% 胜率区间 + 相对排序（参考口径，不是真实胜率承诺）";
export const COPY_NOTICE = "已复制；注意：星灵/星神/养成方案不随阵型代码自动同步";
export const HANDOFF_KEY = "aoqi-recommend-handoff";

//: 三套模式（与 aoqi_sim/arena_config.py 的 MODE_PRESETS 同口径）
export const MODES = [
  { key: "arena_classic", label: "经典竞技场（6+1）", scene: "经典竞技场", lineup: "6+1",
    mainLimit: 6, linkLimit: 1, defenseBuff: false },
  { key: "arena_legend", label: "传奇竞技场（5+1）", scene: "传奇竞技场", lineup: "5+1",
    mainLimit: 5, linkLimit: 1, defenseBuff: false },
  { key: "ranked", label: "排位赛（6+1 + 防御之力）", scene: "排位赛", lineup: "6+1",
    mainLimit: 6, linkLimit: 1, defenseBuff: true },
];
export const MODE_KEYS = MODES.map((item) => item.key);
export const DEFAULT_MODE = "ranked";
export const DEFENSE_BUFF_IDS = [22, 24, 26];
export const SWEEP_MODES = [{ key: "all", label: "全部模式（经典/传奇/排位）" }].concat(MODES);
export const WEIGHT_MODES = [
  { key: "rank", label: "按排名加权（1/sqrt(名次)）" },
  { key: "power", label: "按战力加权" },
  { key: "uniform", label: "均权" },
];
export const BUDGETS = [
  { key: "fast", label: "极速档（约 20–30 秒）" },
  { key: "standard", label: "标准档（约 1–2 分钟）" },
  { key: "deep", label: "深度档（约 5–8 分钟）" },
];

const MODE_ALIASES = {
  arena_classic: "arena_classic", classic: "arena_classic", arena: "arena_classic",
  "arena-classic": "arena_classic", "经典": "arena_classic", "经典竞技场": "arena_classic",
  arena_legend: "arena_legend", legend: "arena_legend", "5+1": "arena_legend",
  "arena-legend": "arena_legend", "传奇": "arena_legend", "传奇竞技场": "arena_legend",
  ranked: "ranked", rank: "ranked", pvp_ranked: "ranked", pvp: "ranked",
  paiwei: "ranked", "排位": "ranked", "排位赛": "ranked",
};

/** 模式别名 → 规范键；空值返回 fallback（可为 null）；未知返回 null。 */
export function normalizeMode(value, fallback = DEFAULT_MODE) {
  const text = String(value === null || value === undefined ? "" : value).trim();
  if (!text) return fallback === undefined ? null : fallback;
  return MODE_ALIASES[text] || MODE_ALIASES[text.toLowerCase()] || null;
}

export function modeInfo(key) {
  const normalized = normalizeMode(key, null);
  return MODES.find((item) => item.key === normalized) || null;
}

export function sceneForMode(key) {
  const info = modeInfo(key);
  return info ? info.scene : null;
}

export function modeForScene(scene) {
  const text = String(scene === null || scene === undefined ? "" : scene).trim();
  const info = MODES.find((item) => item.scene === text);
  return info ? info.key : null;
}

/** 排位防御之力展示文案（数字 + 官方含义在页面悬停说明；未知写「N 号」）。 */
export function biLabel(value) {
  const number = Number(value);
  if (!Number.isInteger(number) || number <= 0) return "未记录";
  return DEFENSE_BUFF_IDS.includes(number) ? String(number) : number + " 号";
}

// ---------------------------------------------------------------- 禁选

/** 编号列表输入 → {ids: 去重升序, invalid: 非法片段}；接受数组或「逗号/空格/分号/#」分隔文本。 */
export function parseIds(value) {
  const parts = Array.isArray(value) ? value : String(value === null || value === undefined ? "" : value)
    .split(/[,，;\s#]+/).filter(Boolean);
  const ids = [];
  const invalid = [];
  for (const part of parts) {
    const text = String(part).trim();
    if (!text) continue;
    const number = Number(text);
    if (!Number.isInteger(number) || number <= 0) { invalid.push(text); continue; }
    if (!ids.includes(number)) ids.push(number);
  }
  ids.sort((a, b) => a - b);
  return { ids, invalid };
}

/** 禁选对象规范化（缺字段补空数组；非法编号丢弃并记录）。 */
export function normalizeBans(input) {
  const source = input && typeof input === "object" ? input : {};
  const species = parseIds(source.banned_species);
  const heroes = parseIds(source.banned_heroes);
  const psychics = parseIds(source.banned_psychics);
  return {
    banned_species: species.ids, banned_heroes: heroes.ids, banned_psychics: psychics.ids,
    invalid: [].concat(species.invalid, heroes.invalid, psychics.invalid),
  };
}

/** 规范化禁选 → 只含三个数组的请求体字段。 */
export function bansPayload(input) {
  const bans = normalizeBans(input);
  return { banned_species: bans.banned_species, banned_heroes: bans.banned_heroes,
    banned_psychics: bans.banned_psychics };
}

/** 规则接口返回 → 某模式当前生效禁选（找不到返回空）。 */
export function modeBans(rules, mode) {
  const key = normalizeMode(mode, null);
  const rows = (rules && Array.isArray(rules.modes) ? rules.modes : []);
  const row = rows.find((item) => normalizeMode(item && (item.mode || item.key), null) === key);
  return normalizeBans(row && row.bans);
}

export function idsText(ids) {
  return (Array.isArray(ids) ? ids : []).join(",");
}

// ---------------------------------------------------------------- Wilson / 覆盖率

const clamp01 = (value) => Math.max(0, Math.min(1, Number(value)));

/** 行（推荐行/扫榜行）→ Wilson 95% 区间视图；没有有效样本返回 null。 */
export function wilsonView(row) {
  const source = row || {};
  let low = source.wilson_low !== undefined && source.wilson_low !== null
    ? source.wilson_low : source.wilson_lower;
  let high = source.wilson_high !== undefined && source.wilson_high !== null
    ? source.wilson_high : source.wilson_upper;
  if (low === undefined || low === null || high === undefined || high === null) {
    const pair = Array.isArray(source.wilson) ? source.wilson : [];
    if (low === undefined || low === null) low = pair[0];
    if (high === undefined || high === null) high = pair[1];
  }
  if (low === undefined || low === null || high === undefined || high === null) return null;
  low = clamp01(low);
  high = clamp01(high);
  if (high < low) { const swap = low; low = high; high = swap; }
  return {
    low, high,
    text: "[" + (low * 100).toFixed(1) + "% ~ " + (high * 100).toFixed(1) + "%]",
    leftPct: low * 100, widthPct: Math.max(0, (high - low) * 100),
  };
}

export function pct(value, digits = 1) {
  if (value === null || value === undefined || value === "") return "—";
  const number = Number(value);
  if (!Number.isFinite(number)) return "—";
  return (number * 100).toFixed(digits) + "%";
}

/** 覆盖率视图：>=50% 12/100 · 12.0%。 */
export function coverageView(row) {
  const source = row || {};
  const total = Number(source.opponents_evaluated || source.matched_opponents || 0) || 0;
  const c50 = Number(source.coverage_50 || 0);
  const c70 = Number(source.coverage_70 || 0);
  return {
    c50, c70, total,
    text50: ">=50% " + c50 + "/" + total,
    text70: ">=70% " + c70 + "/" + total,
    rate50: total ? c50 / total : 0,
    rate70: total ? c70 / total : 0,
  };
}

/** 排行榜行（推荐/扫榜统一）：供表格直接渲染。
 * 注意：单守阵推荐（aoqi_sim/recommend.py）里的 payload.candidates 是候选生成统计对象（dict），
 * 真正的推荐结果列表在 payload.top / payload.rows；扫榜在 payload.ranking。
 * 必须逐项按 Array.isArray 选取，不能用 `||` 短路到非数组对象。
 */
export function rankingRows(payload) {
  const sources = payload
    ? [payload.ranking, payload.top, payload.candidates, payload.rows]
    : [];
  const rows = sources.find((item) => Array.isArray(item)) || [];
  const ev = (payload && payload.evaluation) || {};
  return rows.map((row, index) => ({
    robustness: row.robustness,
    isParetoFront: Boolean(row.is_pareto_front),
    paretoRank: row.pareto_rank,
    paretoTag: row.pareto_tag || "",
    objectiveMode: row.objective_mode || ev.objective_mode || "",
    algorithm: row.algorithm || ev.algorithm || "",
    nObj: row.n_obj !== undefined ? row.n_obj : ev.n_obj,
    objectives: row.objectives || ev.objectives || [],
    weightedRankScore: row.weighted_rank_score,
    coverage70: row.coverage_70_rate !== undefined ? row.coverage_70_rate : row.coverage_70,
    tailCvar: row.tail_cvar,
    quality: row.quality,
    rank: row.rank === null || row.rank === undefined ? index + 1 : row.rank,
    label: row.label || ("候选 " + (index + 1)),
    source: row.source || "",
    code: row.formation_code || row.code || "",
    weighted: Number(row.weighted_winrate),
    weightedText: row.weighted_winrate === undefined ? pct(row.win_rate) : pct(row.weighted_winrate),
    unweightedText: pct(row.unweighted_winrate === undefined ? row.win_rate : row.unweighted_winrate),
    wilson: wilsonView(row),
    coverage: coverageView(row),
    lineup: row.lineup || null,
    summary: (row.lineup && row.lineup.summary) || "",
    counts: (row.wins !== undefined ? (row.wins + "/" + row.total) : ""),
    raw: row,
  }));
}

/** 阵容规格（mains/links）→ 九宫格用的轻量阵型（与 arena.boardCells 同形）。 */
export function formationFromLineup(lineup) {
  const source = lineup || {};
  const bySlot = new Map();
  for (const item of source.mains || []) {
    if (!item || !Number.isInteger(item.slot)) continue;
    bySlot.set(item.slot, { p: item.slot, r: item.race });
  }
  const links = source.links || [];
  for (const link of links) {
    if (!link || !Number.isInteger(link.owner_slot)) continue;
    const owner = bySlot.get(link.owner_slot);
    if (!owner) continue;
    if (link.kind === "神使") {
      owner.a = { p: link.owner_slot, r: link.race };
      owner.ar = 2;
    } else {
      const slot = Number.isInteger(link.slot) ? link.slot : link.owner_slot;
      owner.a = { p: slot, r: link.race };
      if (link.kind === "召唤") owner.ar = 1;
      // 契约/召唤精灵在游戏里占自己的格子：轻量阵型也给它一个可显示的格子（官方写法仍挂在主人 a 上）
      if (slot !== link.owner_slot && !bySlot.has(slot)) bySlot.set(slot, { p: slot, r: link.race });
    }
  }
  const ps = [];
  for (const slot of Array.from(bySlot.keys()).sort((a, b) => a - b)) ps.push(bySlot.get(slot));
  return { ps, sc: {} };
}

/** 阵容规格 → 名字表（raceId → 名称）。 */
export function namesFromLineup(lineup) {
  const out = {};
  const push = (item) => { if (item && item.race !== undefined && item.name) out[String(item.race)] = item.name; };
  for (const item of (lineup && lineup.mains) || []) push(item);
  for (const item of (lineup && lineup.links) || []) push(item);
  return out;
}

/** 一套攻阵的克制明细 → {best, worst, matchups} 展示行。 */
export function matchupRows(row) {
  const source = row || {};
  const decorate = (item) => ({
    opponentId: item.opponent_id || "",
    name: item.name || "—",
    mode: item.mode || "",
    modeLabel: (modeInfo(item.mode) || {}).label || item.mode || "—",
    rankText: item.rank === null || item.rank === undefined ? "无名次" : "第" + item.rank + "名",
    powerText: item.power === null || item.power === undefined ? "—" : String(item.power),
    bi: item.bi === null || item.bi === undefined ? "" : String(item.bi),
    winRate: Number(item.win_rate || 0),
    winText: pct(item.win_rate),
    wilson: wilsonView({ wilson_low: item.wilson_lower, wilson_high: item.wilson_upper }),
    weightText: item.weight === undefined ? "" : (Number(item.weight) * 100).toFixed(1) + "%",
  });
  return {
    best: (source.best_matchups || []).map(decorate),
    worst: (source.worst_matchups || []).map(decorate),
    matchups: (source.matchups || []).map(decorate),
  };
}

// ---------------------------------------------------------------- 养成差异

export const SEVERITY_LABELS = { high: "高危", medium: "中", low: "低" };
export const SEVERITY_ORDER = { high: 3, medium: 2, low: 1 };

/** 养成差异接口 → 展示模型（错误/不可用也给出可读文案，绝不抛异常）。 */
export function gapView(payload) {
  const source = payload || {};
  if (source.available === false) {
    return { available: false, note: source.error || source.reason || "养成差异不可用",
      items: [], summary: null, reference: null, fields: [], unavailable: [],
      redlines: REDLINES };
  }
  const items = (Array.isArray(source.items) ? source.items : []).map((item) => {
    const gaps = Array.isArray(item.gaps) ? item.gaps : [];
    const severity = ["high", "medium", "low"].includes(item.severity) ? item.severity : "low";
    return {
      name: item.name || String(item.species_id || "—"),
      speciesId: item.species_id,
      baseSpeciesId: item.base_species_id,
      posText: item.pos === null || item.pos === undefined ? "—" : (item.pos + " 号格"),
      slot: item.slot,
      kind: item.kind || "main",
      owned: item.owned !== false,
      level: item.level, power: item.power,
      severity, severityLabel: SEVERITY_LABELS[severity],
      gaps: gaps.map((gap) => ({
        field: gap.field, severity: gap.severity || "low",
        severityLabel: SEVERITY_LABELS[gap.severity] || "低",
        detail: gap.detail || "", suggestion: gap.suggestion || "",
      })),
      summary: item.summary || "未发现明显差距",
    };
  });
  return {
    available: true,
    items,
    summary: source.summary || null,
    reference: source.reference || null,
    fields: Array.isArray(source.checked_fields) ? source.checked_fields : [],
    unavailable: Array.isArray(source.unavailable_fields) ? source.unavailable_fields : [],
    redlines: Array.isArray(source.redlines) && source.redlines.length ? source.redlines : REDLINES,
    note: "",
  };
}

// ---------------------------------------------------------------- 任务状态

const JOB_STATUS = { running: "运行中", completed: "已完成", failed: "失败", cancelled: "已取消" };
const JOB_PHASE = { 准备: "准备", 取消中: "取消中", 完成: "完成", 失败: "失败", 已取消: "已取消" };

export function jobView(job) {
  const source = job || {};
  const status = JOB_STATUS[source.status] || source.status || "未知状态";
  let percent = Number(source.percent || 0);
  if (!Number.isFinite(percent)) percent = 0;
  percent = Math.max(0, Math.min(100, percent));
  return {
    jobId: source.job_id || "",
    kind: source.kind || "",
    status: source.status || "",
    statusText: status,
    phase: JOB_PHASE[source.phase] || source.phase || "",
    percent,
    percentText: percent.toFixed(1) + "%",
    done: source.done || 0,
    total: source.total || 0,
    message: source.message || "",
    elapsedText: Number(source.elapsed_s || 0).toFixed(1) + " s",
    running: source.status === "running",
    result: source.result || null,
    error: source.error || "",
    cancelRequested: Boolean(source.cancel_requested),
  };
}

export function jobStateText(job) {
  const view = jobView(job);
  if (view.error) return view.statusText + "：" + view.error;
  return view.statusText + (view.phase ? "（" + view.phase + "）" : "");
}

// ---------------------------------------------------------------- 守阵 / 实时

export function opponentRow(item) {
  const source = item || {};
  return {
    id: source.opponent_id || source.id || "",
    task: source.task || "",
    taskName: source.task_name || "",
    uid: source.uid,
    name: source.name || "—",
    mode: normalizeMode(source.mode, null),
    modeLabel: (modeInfo(source.mode) || {}).label || source.mode || "—",
    scene: source.scene || "",
    rankText: source.rank === null || source.rank === undefined ? "无名次" : "第" + source.rank + "名",
    powerText: source.power === null || source.power === undefined ? "—" : String(source.power),
    bi: source.bi === null || source.bi === undefined ? "" : String(source.bi),
    unitCount: source.unit_count || source.pets_count || 0,
    formation: source.formation || { ps: [], sc: {} },
    names: source.names || {},
    raw: source,
  };
}

/** 实时守阵接口 → 页面可直接使用的选择对象；不可用返回 null。 */
export function liveOpponentView(payload) {
  const source = payload || {};
  if (!source.available) return null;
  const mode = normalizeMode(source.mode, null);
  return {
    kind: "live",
    liveMode: source.live_mode || "",
    name: source.name || "实时对手",
    uid: source.uid,
    mode,
    scene: source.scene || sceneForMode(mode),
    bi: source.bi === null || source.bi === undefined ? null : Number(source.bi),
    fingerprint: source.fingerprint || "",
    updatedAt: source.updated_at || null,
    formation: source.formation || { ps: [], sc: {} },
    names: source.names || {},
    message: source.opponent || null,
    power: source.power,
    rankText: "实时",
    task: "",
  };
}

/** 实时守阵 → 交接给推荐页的紧凑参数（写 sessionStorage）。 */
export function makeHandoff(input) {
  const source = input || {};
  const mode = normalizeMode(source.mode, null);
  const opponent = source.opponent || source.message || null;
  return {
    version: 1,
    source: source.source || "live",
    at: Date.now(),
    mode: mode || DEFAULT_MODE,
    scene: source.scene || sceneForMode(mode) || "经典竞技场",
    bi: source.bi === null || source.bi === undefined ? null : Number(source.bi),
    name: source.name || (opponent && opponent.name) || "",
    uid: source.uid === undefined ? (opponent && opponent.uid) : source.uid,
    formation: source.formation || { ps: [], sc: {} },
    names: source.names || {},
    opponent,
  };
}

export function encodeHandoff(payload) {
  try { return JSON.stringify(payload); } catch (err) { return ""; }
}

export function decodeHandoff(text) {
  if (!text || typeof text !== "string") return null;
  let data = null;
  try { data = JSON.parse(text); } catch (err) { return null; }
  if (!data || typeof data !== "object" || Array.isArray(data)) return null;
  const mode = normalizeMode(data.mode, null);
  const opponent = data.opponent && typeof data.opponent === "object" ? data.opponent : null;
  if (!mode && !opponent) return null;
  const bi = Number(data.bi);
  return {
    version: 1, source: data.source || "unknown", mode, scene: data.scene || sceneForMode(mode),
    bi: Number.isInteger(bi) && bi > 0 ? bi : null,
    name: data.name || (opponent && opponent.name) || "",
    uid: data.uid === undefined ? (opponent && opponent.uid) : data.uid,
    formation: data.formation && typeof data.formation === "object" ? data.formation : { ps: [], sc: {} },
    names: data.names && typeof data.names === "object" ? data.names : {},
    opponent,
  };
}

// ---------------------------------------------------------------- 求解器（M4）

//: 单守阵破阵可用后端（与 aoqi_sim/recommend_jobs.py 的 RECOMMEND_SOLVERS 同口径）。
//: 旧版局部搜索（模板 + 局部搜索）已从前端移除，这里只列新求解器。
export const RECOMMEND_SOLVERS = [
  { key: "pymoo_ga", label: "单目标优化 (GA · 纯胜率优先)", needs: ["pymoo", "ortools"] },
  { key: "pymoo", label: "多目标帕累托 (NSGA-II · 胜率 × 稳健性)", needs: ["pymoo", "ortools"] },
];

//: 环境池可用后端（与 SWEEP_SOLVERS 同口径）
export const SWEEP_SOLVERS = [
  { key: "pymoo_ga", label: "单目标优化 (GA · 纯胜率优先)", needs: ["pymoo", "ortools"] },
  { key: "pymoo", label: "多目标帕累托 (NSGA-II · 胜率 × 覆盖与保底)", needs: ["pymoo", "ortools"] },
  { key: "map_elites", label: "MAP-Elites · 多样性档案库",
    needs: ["ribs", "ortools"] },
];

//: 默认求解器：pymoo（新求解器取代旧版局部搜索）。默认值不写进请求体，
//: 由后端同口径默认兜底（与「默认值不加键」的既有习惯一致）。
export const DEFAULT_SOLVER = "pymoo";

//: 缺依赖时选项文案里的后缀（与后端 solver_hint 的提示一致）
export const SOLVER_NEEDS_HINT = "（需 .venv-solver）";

/** 当前求解器能力（/api/recommend/solvers 或 /api/recommend/rules 的 solvers 字段）。 */
export function solverState(payload) {
  const source = payload || {};
  const rows = Array.isArray(source.solvers) ? source.solvers : [];
  const available = {};
  for (const row of rows) {
    if (!row || !row.solver) continue;
    available[row.solver] = row.available !== false;
  }
  return {
    available,
    report: source,
    // 能力表非空时，表里没提到的后端按**不可用**处理；能力表为空（老服务端没有 solvers
    // 字段、或接口本身不可用）时一律按「可用」宽容处理，不误报不可用。
    isAvailable: (key) => (Object.keys(available).length
      ? available[String(key)] === true : true),
    hint: String(source.hint || ""),
  };
}

/** 某个 Tab 的求解器选项（可用性标注进文案；不可用的排在后面并加提示）。 */
export function solverOptions(tab, payload) {
  const rows = tab === "sweep" ? SWEEP_SOLVERS : RECOMMEND_SOLVERS;
  const state = solverState(payload);
  return rows.map((row) => ({
    key: row.key,
    label: row.label + (state.isAvailable(row.key) ? "" : SOLVER_NEEDS_HINT),
    available: state.isAvailable(row.key),
  }));
}

/** 默认求解器：pymoo（旧版局部搜索已移除；页面初始选中与兜底都用它）。 */
export function defaultSolver() {
  return DEFAULT_SOLVER;
}

/** 必带精灵输入 → {ids, invalid}（复用 parseIds：逗号/空格/换行/分号都认）。 */
export function mustIncludeIds(value) {
  return parseIds(value);
}

/** 先手速度余量输入 → null（留空/非法）或数值（-5000~10000 之外也算非法 → null）。 */
export function speedMarginValue(value) {
  const text = String(value === null || value === undefined ? "" : value).trim();
  if (!text) return null;
  const number = Number(text);
  if (!Number.isFinite(number)) return null;
  if (number < -5000 || number > 10000) return null;
  return number;
}

/**
 * M4 新字段的公共填充：只在**真的启用**时写进请求体。
 * 默认值（solver=pymoo / 无必带 / 无速度余量 / 不勾开关）时一个键都不加，
 * 保证默认请求体保持最小形状（既有 data.selftest.mjs 断言锁住了这一点）。
 */
function fillSolverFields(body, source, kind) {
  const solver = String(source.solver || "").trim();
  // 阶段二 RC-1：始终显式发送 solver（含默认值），不再省略。
  body.solver = solver || DEFAULT_SOLVER;
  const must = mustIncludeIds(source.mustInclude);
  if (must.ids.length) body.must_include_species = must.ids;
  const margin = speedMarginValue(source.speedMargin);
  if (margin !== null) body.speed_margin_min = margin;
  if (source.zeroTemplate === true) body.zero_template = true;
  // M4-4②：只有**明确给了布尔值**才写键。页面在「用户没手动点过经验池开关」时传
  // undefined，于是默认状态的请求体不多发 collect_experience（默认值按求解器口径由后端决定）。
  if (typeof source.collectExperience === "boolean") {
    body.collect_experience = source.collectExperience;
  }
  if (kind === "sweep") {
    const size = Number(source.portfolioSize);
    if (Number.isInteger(size) && size >= 1 && size <= 6 && size !== 3) {
      body.portfolio_size = size;
    }
    const anchor = Number(source.anchorSize);
    if (Number.isInteger(anchor) && anchor >= 5 && anchor <= 50) body.anchor_size = anchor;
  }
  return body;
}

// ---------------------------------------------------------------- 请求体

/** 单守阵推荐请求体；opponentId（库）优先，其次实时/自定义 opponent 对象。 */
export function recommendBody(form) {
  const source = form || {};
  const mode = normalizeMode(source.mode, DEFAULT_MODE);
  const body = {
    mode,
    budget: source.budget || "standard",
    top: source.top || 5,
    verify: source.verify !== false,
    bans: bansPayload(source.bans),
  };
  const bi = Number(source.bi);
  if (Number.isInteger(bi) && bi > 0) body.bi = bi;
  if (source.opponentId) {
    body.opponent_id = String(source.opponentId);
    if (source.captureFile) body.capture_file = String(source.captureFile);
  } else if (source.opponent && typeof source.opponent === "object") {
    body.opponent = source.opponent;
    if (source.scene) body.scene = source.scene;
  }
  if (source.workers) body.workers = Number(source.workers);
  return fillSolverFields(body, source, "recommend");
}

/** 扫榜请求体。 */
export function sweepBody(form) {
  const source = form || {};
  const mode = normalizeMode(source.mode, "all") || "all";
  const body = {
    mode,
    weight_mode: WEIGHT_MODES.some((item) => item.key === source.weight) ? source.weight : "rank",
    max_candidates: Number(source.maxCandidates) > 0 ? Number(source.maxCandidates) : 5,
    seeds: Number(source.seeds) > 0 ? Number(source.seeds) : 2,
    top_k: Number(source.topK) > 0 ? Number(source.topK) : 5,
    bans: bansPayload(source.bans),
  };
  if (Number(source.maxOpponents) > 0) body.max_opponents = Number(source.maxOpponents);
  if (source.codes) {
    const codes = String(source.codes).split(/[\s,，]+/).map((item) => item.trim())
      .filter((item) => item.length > 0);
    if (codes.length) body.codes = codes;
  }
  if (source.query) body.q = String(source.query);
  if (source.captureFile) body.capture_file = String(source.captureFile);
  return fillSolverFields(body, source, "sweep");
}

// ---------------------------------------------------------------- M4 结果徽章

/**
 * 背包快照新鲜度 → 前端横幅视图（纯函数，不读 DOM）。
 *
 * 后端 `result.roster_freshness` 形如 {age_days, generated_at, stale, source, note}；
 * 缺字段/非对象时返回 `{available:false, stale:false, text:""}`，页面据此不画空节点。
 * 文案优先级：后端 `note` > 用 `age_days`/`generated_at` 拼简体中文提示。
 */
export function freshnessView(payload) {
  const block = (payload && typeof payload === "object") ? payload.roster_freshness : null;
  if (!block || typeof block !== "object" || Array.isArray(block)) {
    return { available: false, stale: false, ageDays: null, generatedAt: null, text: "" };
  }
  const ageValue = block.age_days;
  const ageDays = (ageValue === null || ageValue === undefined || ageValue === "")
    ? null : (Number.isFinite(Number(ageValue)) ? Number(ageValue) : null);
  const generatedAt = (typeof block.generated_at === "string" && block.generated_at.trim())
    ? block.generated_at.trim() : null;
  const stale = Boolean(block.stale);
  const note = (typeof block.note === "string") ? block.note.trim() : "";
  let text = note;
  if (!text) {
    const ageText = ageDays === null ? "" : (ageDays.toFixed(1) + " 天");
    const atText = generatedAt ? ("，生成于 " + generatedAt) : "";
    text = stale
      ? ("背包快照已过期" + (ageText ? " " + ageText : "") + atText
        + "：面板可能有偏差，建议重新抓取最新背包")
      : ("背包快照生成于 " + (ageText ? ageText + "前" : (generatedAt || "未知时间")));
  }
  return { available: true, stale: stale, ageDays: ageDays, generatedAt: generatedAt, text: text };
}

/** 报告 → 求解器/帕累托/网格/经验池徽章（没字段就给空数组，页面不画空块）。 */
export function solverBadges(payload) {
  const source = payload || {};
  const evaluation = source.evaluation || {};
  const backend = source.solver_backend || evaluation.solver_backend
    || (source.params && source.params.solver) || null;
  const badges = [];
  if (backend) {
    const known = RECOMMEND_SOLVERS.concat(SWEEP_SOLVERS)
      .find((item) => item.key === backend);
    badges.push({ key: "solver_backend", label: "求解器：" + (known ? known.label : backend) });
  }
  const isSingle = evaluation.objective_mode === "single_objective" || evaluation.algorithm === "ga" || evaluation.n_obj === 1;
  const isMulti = evaluation.objective_mode === "multi_objective" || evaluation.algorithm === "nsga2" || evaluation.n_obj === 2;
  if (isSingle) badges.push({ key: "objective_mode", label: "🎯 单目标优化 (GA · 纯胜率优先)" });
  else if (isMulti) badges.push({ key: "objective_mode", label: "⚖️ 多目标帕累托 (NSGA-II · 胜率 × 稳健性)" });
  else if (evaluation.algorithm) badges.push({ key: "algorithm", label: "算法：" + evaluation.algorithm });
  const pareto = Array.isArray(source.pareto_front) ? source.pareto_front : [];
  if (pareto.length && !isSingle) badges.push({ key: "pareto", label: "帕累托前沿 " + pareto.length + " 套" });
  const archive = source.archive_summary || {};
  if (archive && archive.enabled) {
    badges.push({ key: "archive",
      label: "MAP-Elites 网格 " + (100 * Number(archive.coverage || 0)).toFixed(1) + "% 覆盖"
        + "（精英 " + (archive.num_elites || 0) + "）" });
    badges.push({ key: "qd", label: "QD-score " + Number(archive.qd_score || 0).toFixed(3) });
  } else if (archive && archive.reason) {
    badges.push({ key: "archive", label: "MAP-Elites 未启用（" + archive.reason + "）" });
  }
  const portfolio = source.portfolio || {};
  const selected = Array.isArray(portfolio.selected) ? portfolio.selected : [];
  if (selected.length) {
    badges.push({ key: "portfolio", label: "互补阵容包 " + selected.length + " 套" });
  }
  if (source.experience_logged !== undefined && source.experience_logged !== null) {
    badges.push({ key: "experience",
      label: "经验池已记录 " + Number(source.experience_logged || 0) + " 条" });
  }
  return badges;
}

export function objectiveHint(solverKey) {
  if (solverKey === "pymoo_ga") return "单目标：只最大化胜率（Wilson 下界），结果按胜率从高到低排。";
  if (solverKey === "map_elites") return "MAP-Elites：在多样性档案里保留不同风格的强阵，并组互补阵容包。";
  return "多目标：同时权衡胜率与稳健性（扫榜为加权胜率与覆盖/保底），前沿解带角色徽章。";
}

export function paretoCompare(payload) {
  const ev = (payload && payload.evaluation) || {};
  const isMulti = ev.objective_mode === "multi_objective" || ev.algorithm === "nsga2" || ev.n_obj === 2;
  const rows = rankingRows(payload || {});
  const fronts = rows.filter((r) => r.isParetoFront);
  if (!isMulti || !fronts.length) return { available: false, items: [] };
  const pick = (tag) => fronts.find((r) => r.paretoTag === tag) || null;
  const util = pick("均衡首选");
  const win = pick("胜率最优") || fronts.reduce((a, b) => (((b.raw || {}).rank_score || 0) > ((a.raw || {}).rank_score || 0) ? b : a), fronts[0]);
  let rob = pick("稳健最优") || pick("覆盖/保底最优");
  if (!rob) rob = fronts.reduce((a, b) => (((b.raw || {}).robustness || 0) > ((a.raw || {}).robustness || 0) ? b : a), fronts[0]);
  const seen = new Set();
  const items = [];
  for (const r of [util, win, rob]) {
    if (r && !seen.has(r.rank)) { seen.add(r.rank); items.push(r); }
  }
  return { available: items.length > 0, items };
}

/** 环境池报告 → 「单套最强通吃阵」+「互补阵容包（Oracle 联合覆盖率 + 提升 pp）」。 */
export function portfolioView(payload) {
  const source = payload || {};
  const portfolio = source.portfolio || {};
  const coverage = source.coverage_summary || {};
  const rows = Array.isArray(source.ranking) ? source.ranking
    : (Array.isArray(source.candidates) ? source.candidates : []);
  const best = source.best_single || rows[0] || null;
  const single = best ? {
    rank: best.rank,
    code: best.formation_code || best.code || "",
    weightedText: pct(best.weighted_winrate === undefined ? best.win_rate : best.weighted_winrate),
    coverage: coverageView(best),
  } : null;
  const selected = (Array.isArray(portfolio.selected) ? portfolio.selected : []).map((entry) => ({
    rank: entry.rank,
    rankOverall: entry.rank_overall,
    code: entry.formation_code || "",
    weightedText: pct(entry.weighted_win_rate),
    coverageText: (entry.coverage_70_count === undefined || entry.coverage_70_count === null)
      ? "" : (entry.coverage_70_count + "/" + (portfolio.opponents || 0)),
    marginalGain: entry.marginal_coverage_gain,
    targets: (entry.target_defenders || []).map((item) => ({
      label: item.label || item.defender_id || "",
      winText: pct(item.win_rate),
    })),
  }));
  const singleCoverage = Number(portfolio.single_best_coverage_70
    || coverage.best_single_rate70 || 0);
  const oracleCoverage = Number(portfolio.portfolio_oracle_coverage_70
    || coverage.oracle_rate70 || 0);
  return {
    available: Boolean(single || selected.length),
    single,
    selected,
    oracle: {
      singlePct: (100 * singleCoverage).toFixed(1) + "%",
      portfolioPct: (100 * oracleCoverage).toFixed(1) + "%",
      gainPp: (portfolio.coverage_gain_pp !== undefined && portfolio.coverage_gain_pp !== null)
        ? Number(portfolio.coverage_gain_pp) : Number(coverage.coverage_gain_pp || 0),
      text: "Oracle 联合覆盖：单套最佳 " + (100 * singleCoverage).toFixed(1) + "% → 互补包 "
        + (100 * oracleCoverage).toFixed(1) + "%",
    },
    opponents: Number(portfolio.opponents || source.total_opponents || 0),
  };
}

// ---------------------------------------------------------------- 小工具

/** HTML 转义：页面一律用 el()/textContent，不拼 innerHTML；此函数供下载文本/自检断言用。 */
export function htmlEscape(text) {
  return String(text === null || text === undefined ? "" : text)
    .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

export function copyNotice() {
  return COPY_NOTICE;
}

export function friendlyError(err) {
  const message = err && err.message ? err.message : String(err || "未知错误");
  const details = err && Array.isArray(err.details) ? err.details : [];
  return details.length ? message + "（" + details.join("；") + "）" : message;
}

/** 从 URL 查询串读模式/bi（#/recommend?mode=ranked&bi=25）。 */
export function queryParams(search) {
  const params = new URLSearchParams(search || "");
  const bi = Number(params.get("bi"));
  return { mode: normalizeMode(params.get("mode"), null),
    bi: Number.isInteger(bi) && bi > 0 ? bi : null };
}
