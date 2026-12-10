// 推荐攻阵页纯函数自检（Node，不碰 DOM、不联网、不读官方资源）：
//   node web/js/recommend/data.selftest.mjs
// 也作为模块被 tools/frontend_selftest.js 直接 import（失败会 throw，CLI 时 exit 1）。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const D = await import(pathToFileURL(path.join(here, "data.js")).href);

const failures = [];
let passed = 0;
function check(name, ok, extra) {
  if (ok) { passed += 1; return; }
  failures.push(name + (extra === undefined ? "" : "：" + String(extra)));
}
function eq(name, actual, expected) {
  check(name, JSON.stringify(actual) === JSON.stringify(expected), "实际 " + JSON.stringify(actual));
}
function has(name, text, needle) {
  check(name, String(text).includes(needle), "文本是 " + JSON.stringify(text));
}

// ---------------------------------------------------------------- 口径红线
eq("红线文案两条", D.REDLINES, ["模拟参考，不承诺真实胜率", "星灵/星神/养成方案不随阵型代码自动同步"]);
has("口径说明包含 Wilson 95%", D.REFERENCE_NOTE, "Wilson 95%");
has("口径说明声明不是真实胜率承诺", D.REFERENCE_NOTE, "不是真实胜率承诺");
has("复制提示带养成不同步", D.COPY_NOTICE, "星灵/星神/养成方案不随阵型代码自动同步");

// ---------------------------------------------------------------- 模式
eq("classic 别名", D.normalizeMode("classic"), "arena_classic");
eq("legend 别名", D.normalizeMode("legend"), "arena_legend");
eq("5+1 别名", D.normalizeMode("5+1"), "arena_legend");
eq("rank 别名", D.normalizeMode("rank"), "ranked");
eq("排位赛 别名", D.normalizeMode("排位赛"), "ranked");
eq("空值取默认", D.normalizeMode("", "ranked"), "ranked");
eq("空值且强制 null", D.normalizeMode("", null), null);
eq("未知模式返回 null", D.normalizeMode("duel", null), null);
eq("传奇模式 5 主力上限", D.modeInfo("arena_legend").mainLimit, 5);
eq("经典模式 6 主力上限", D.modeInfo("arena_classic").mainLimit, 6);
eq("排位模式有防御之力", D.modeInfo("ranked").defenseBuff, true);
eq("模式 → 场景", D.sceneForMode("arena_legend"), "传奇竞技场");
eq("场景 → 模式", D.modeForScene("排位赛"), "ranked");
eq("未知场景 → null", D.modeForScene("切磋"), null);
eq("防御之力展示", D.biLabel(22), "22");
eq("本赛季防御之力 26", D.biLabel(26), "26");
eq("退场防御之力 25", D.biLabel(25), "25 号");
eq("本赛季 id 表", D.DEFENSE_BUFF_IDS.join(","), "22,24,26");
eq("未记录防御之力", D.biLabel(null), "未记录");

// ---------------------------------------------------------------- 禁选
eq("编号去重升序", D.parseIds("7532, 7433 7532;307605#abc").ids, [7433, 7532, 307605].sort((a, b) => a - b));
eq("非法编号被记录", D.parseIds("7532,abc,-1,0").invalid, ["abc", "-1", "0"]);
eq("禁选规范化三类", D.normalizeBans({ banned_species: [7532], banned_heroes: "307605",
  banned_psychics: ["807648"] }), { banned_species: [7532], banned_heroes: [307605],
  banned_psychics: [807648], invalid: [] });
eq("禁选请求体只含三个数组", D.bansPayload({ banned_species: [7532], x: 1 }),
  { banned_species: [7532], banned_heroes: [], banned_psychics: [] });
const rules = { modes: [{ mode: "arena_legend", bans: { banned_species: [7532],
  banned_heroes: [307605], banned_psychics: [] } }] };
eq("规则接口取模式禁选", D.modeBans(rules, "legend"), { banned_species: [7532],
  banned_heroes: [307605], banned_psychics: [], invalid: [] });
eq("规则里没有该模式返回空", D.modeBans(rules, "ranked").banned_species, []);
eq("编号文本", D.idsText([7433, 7532]), "7433,7532");

// ---------------------------------------------------------------- Wilson / 覆盖率
const w = D.wilsonView({ wilson_low: 0.4, wilson_high: 0.7 });
eq("Wilson 区间文本", w.text, "[40.0% ~ 70.0%]");
check("Wilson 填充起点", Math.abs(w.leftPct - 40) < 1e-9);
check("Wilson 填充宽度", Math.abs(w.widthPct - 30) < 1e-9);
eq("Wilson 交换反常上下界", D.wilsonView({ wilson_low: 0.8, wilson_high: 0.2 }).text,
  "[20.0% ~ 80.0%]");
eq("Wilson 上下界夹到 0–1", D.wilsonView({ wilson_low: -1, wilson_high: 2 }).text,
  "[0.0% ~ 100.0%]");
eq("Wilson 没有样本返回 null", D.wilsonView({}), null);
eq("Wilson 支持 [low, high] 形态", D.wilsonView({ wilson: [0.25, 0.5] }).text, "[25.0% ~ 50.0%]");
eq("Wilson 支持 wilson_lower/upper 形态",
  D.wilsonView({ wilson_lower: 0.3, wilson_upper: 0.7 }).text, "[30.0% ~ 70.0%]");
eq("百分比格式化", D.pct(0.4567), "45.7%");
eq("百分比非法值", D.pct(null), "—");
eq("覆盖率文案", D.coverageView({ coverage_50: 2, coverage_70: 1, opponents_evaluated: 4 }).text50,
  ">=50% 2/4");

// ---------------------------------------------------------------- 排行榜 / 克制明细
const rows = D.rankingRows({ ranking: [
  { rank: 1, label: "模板 1", formation_code: "AQ1LEGEND", weighted_winrate: 0.62,
    unweighted_winrate: 0.55, wilson_low: 0.5, wilson_high: 0.73, coverage_50: 2,
    coverage_70: 1, opponents_evaluated: 4, wins: 8, total: 12,
    lineup: { summary: "甲 / 乙", mains: [{ slot: 0, race: 1, name: "甲" }], links: [] } },
] });
eq("排行榜行数", rows.length, 1);
eq("排行榜加权通吃", rows[0].weightedText, "62.0%");
eq("排行榜 Wilson", rows[0].wilson.text, "[50.0% ~ 73.0%]");
eq("排行榜覆盖数", rows[0].coverage.c50, 2);
eq("排行榜阵容摘要", rows[0].summary, "甲 / 乙");
eq("排行榜应用序号兜底", D.rankingRows({ ranking: [{ label: "x" }] })[0].rank, 1);
const realRecommendRows = D.rankingRows({
  candidates: { total: 90, legal: 60 },
  top: [{ rank: 1, label: "真实模板 1", code: "AQREALLEGEND", win_rate: 0.75,
    wilson_lower: 0.53, wilson_upper: 0.89, wins: 15, total: 20 }],
  rows: [{ rank: 1, label: "全量 1" }, { rank: 2, label: "全量 2" }],
});
eq("单守阵推荐不被对象型 candidates 统计短路（取 top）", realRecommendRows.length, 1);
eq("单守阵推荐读取真实 formation_code/code", realRecommendRows[0].code, "AQREALLEGEND");
eq("单守阵推荐读取真实 wilson_lower/upper", realRecommendRows[0].wilson.text, "[53.0% ~ 89.0%]");

const matchups = D.matchupRows({ best_matchups: [{ opponent_id: "a:1", name: "甲", mode: "ranked",
  rank: 2, power: 100, bi: 25, win_rate: 0.8, wilson_lower: 0.6, wilson_upper: 0.9, weight: 0.12 }],
  worst_matchups: [{ name: "乙", win_rate: 0.1 }], matchups: [{ name: "丙" }] });
eq("最克守阵名次", matchups.best[0].rankText, "第2名");
eq("最克守阵胜率", matchups.best[0].winText, "80.0%");
eq("最克守阵权重", matchups.best[0].weightText, "12.0%");
eq("最怕守阵条数", matchups.worst.length, 1);
eq("全部明细条数", matchups.matchups.length, 1);

// ---------------------------------------------------------------- 养成差异
const gaps = D.gapView({ available: true, checked_fields: ["level"],
  items: [{ species_id: 7532, base_species_id: 7532, pos: 1, name: "极", owned: true,
    severity: "high", level: 120, power: 3, gaps: [{ field: "stargod", severity: "high",
      detail: "星神缺失", suggestion: "补满" }], summary: "星神缺失" }] });
check("养成差异可用", gaps.available);
eq("养成差异号格", gaps.items[0].posText, "1 号格");
eq("养成差异严重度", gaps.items[0].severityLabel, "高危");
eq("养成差异差距条数", gaps.items[0].gaps.length, 1);
has("养成差异红线条目", gaps.redlines.join("；"), "模拟参考，不承诺真实胜率");
const unavailable = D.gapView({ available: false, reason: "没有背包" });
check("养成差异不可用不抛异常", unavailable.available === false && unavailable.note === "没有背包");
eq("不可用也带红线", unavailable.redlines, D.REDLINES);

// ---------------------------------------------------------------- 任务状态
eq("任务运行态", D.jobView({ status: "running", percent: 33.33 }).percentText, "33.3%");
eq("任务完成态", D.jobStateText({ status: "completed", phase: "完成" }), "已完成（完成）");
eq("任务失败带原因", D.jobStateText({ status: "failed", error: "资源不可用" }), "失败：资源不可用");
eq("任务进度夹到 100", D.jobView({ status: "running", percent: 180 }).percent, 100);
eq("取消状态文案", D.jobView({ status: "cancelled" }).statusText, "已取消");

// ---------------------------------------------------------------- 守阵 / 实时 / 交接
const opp = D.opponentRow({ opponent_id: "paiwei:1", task: "paiwei", name: "甲", mode: "ranked",
  rank: 3, power: 400000, bi: 25, unit_count: 8, formation: { ps: [], sc: {} } });
eq("守阵行模式", opp.modeLabel, "排位赛（6+1 + 防御之力）");
eq("守阵行名次", opp.rankText, "第3名");
const live = D.liveOpponentView({ available: true, mode: "ranked", name: "实时甲", bi: 24,
  fingerprint: "k1", formation: { ps: [], sc: {} }, names: {}, opponent: { uid: 9, name: "实时甲" } });
check("实时守阵可用", live && live.kind === "live" && live.bi === 24);
eq("实时守阵不可用返回 null", D.liveOpponentView({ available: false }), null);
const handoff = D.makeHandoff({ mode: "legend", name: "甲", uid: 1, bi: 22,
  formation: { ps: [], sc: {} }, names: { "1": "甲" }, opponent: { uid: 1, name: "甲" } });
const decoded = D.decodeHandoff(D.encodeHandoff(handoff));
eq("交接模式", decoded.mode, "arena_legend");
eq("交接场景", decoded.scene, "传奇竞技场");
eq("交接防御之力", decoded.bi, 22);
eq("交接守阵", decoded.name, "甲");
eq("坏交接 JSON 返回 null", D.decodeHandoff("{bad"), null);
eq("空交接返回 null", D.decodeHandoff(""), null);

// ---------------------------------------------------------------- 请求体
const body = D.recommendBody({ mode: "legend", budget: "fast", bi: 25,
  bans: { banned_species: [7532] }, opponentId: "paiwei:1" });
eq("推荐请求模式", body.mode, "arena_legend");
eq("推荐请求守阵 ID", body.opponent_id, "paiwei:1");
eq("推荐请求禁选", body.bans.banned_species, [7532]);
eq("推荐请求带防御之力 bi", body.bi, 25);
check("推荐请求不承诺 verify false", body.verify === true);
check("未给 bi 的请求不带 bi 键", !("bi" in D.recommendBody({ mode: "ranked", bans: {} })));
const body2 = D.recommendBody({ mode: "ranked", opponent: { uid: 1, cf: {}, cl: [] },
  scene: "排位赛", bans: {} });
check("实时守阵走 opponent 对象", !!body2.opponent && body2.scene === "排位赛");
const sweep = D.sweepBody({ mode: "all", weight: "power", maxCandidates: 3, seeds: 1,
  maxOpponents: 20, codes: "AQ1LEGEND, AQ2LEGEND", bans: {} });
eq("扫榜模式", sweep.mode, "all");
eq("扫榜权重", sweep.weight_mode, "power");
eq("扫榜候选数", sweep.max_candidates, 3);
eq("扫榜代码拆分", sweep.codes, ["AQ1LEGEND", "AQ2LEGEND"]);
eq("扫榜守阵上限", sweep.max_opponents, 20);
eq("扫榜未知模式退回 all", D.sweepBody({ mode: "duel" }).mode, "all");

// ---------------------------------------------------------------- M4：求解器与硬约束
eq("默认请求体含 solver 且不含其它 M4 字段（RC-1）",
  Object.keys(D.recommendBody({ mode: "ranked", bans: {} })).join(","),
  "mode,budget,top,verify,bans,solver");
eq("默认扫榜请求体不含任何 M4 字段",
  Object.keys(D.sweepBody({ mode: "all", bans: {} })).join(","),
  "mode,weight_mode,max_candidates,seeds,top_k,bans,solver");
const m4body = D.recommendBody({ mode: "ranked", bans: {}, solver: "pymoo_ga",
  mustInclude: "7788, 7789 7790", speedMargin: "80", zeroTemplate: true,
  collectExperience: true });
eq("推荐请求带求解器后端", m4body.solver, "pymoo_ga");
eq("推荐请求带必带精灵", m4body.must_include_species, [7788, 7789, 7790]);
eq("推荐请求带先手速度余量", m4body.speed_margin_min, 80);
eq("推荐请求带零模板开关", m4body.zero_template, true);
eq("推荐请求带经验池开关", m4body.collect_experience, true);
check("默认求解器 pymoo 显式写 solver 键（RC-1）",
  D.recommendBody({ mode: "ranked", bans: {}, solver: "pymoo" }).solver === "pymoo");
check("不给 solver 时写默认 solver 键",
  D.recommendBody({ mode: "ranked", bans: {} }).solver === "pymoo");
check("经验池开关显式 false 也写进请求体",
  D.recommendBody({ mode: "ranked", bans: {}, collectExperience: false })
    .collect_experience === false);
check("经验池开关未设置时不写键",
  !("collect_experience" in D.recommendBody({ mode: "ranked", bans: {} })));
// M4-4②：`undefined` 与「没设置」等价（页面在开关没被手动改过时就传 undefined），
// 默认请求体不多发 collect_experience；显式 true/false 仍照常写键。
check("undefined 经验池开关不写键",
  !("collect_experience" in D.recommendBody({ mode: "ranked", bans: {},
    collectExperience: undefined })));
check("显式 true 仍写键",
  D.recommendBody({ mode: "ranked", bans: {}, collectExperience: true })
    .collect_experience === true);
check("默认后端 + 显式 false 仍写键",
  D.recommendBody({ mode: "ranked", bans: {}, solver: "pymoo", collectExperience: false })
    .collect_experience === false);
check("扫榜 undefined 经验池开关不写键",
  !("collect_experience" in D.sweepBody({ mode: "all", bans: {},
    collectExperience: undefined })));
eq("非法必带编号被丢弃", D.mustIncludeIds("7788, abc, -1").ids, [7788]);
eq("必带编号非法片段", D.mustIncludeIds("7788, abc").invalid, ["abc"]);
eq("速度余量留空", D.speedMarginValue(""), null);
eq("速度余量越界按未填", D.speedMarginValue("99999"), null);
eq("速度余量可为负", D.speedMarginValue("-100"), -100);
const m4sweep = D.sweepBody({ mode: "all", bans: {}, solver: "map_elites",
  portfolioSize: 6, anchorSize: 20, collectExperience: true });
eq("扫榜请求带求解器后端", m4sweep.solver, "map_elites");
eq("扫榜请求带互补阵容包套数", m4sweep.portfolio_size, 6);
eq("扫榜请求带锚点池规模", m4sweep.anchor_size, 20);
check("扫榜默认后端 pymoo 显式写 solver 键",
  D.sweepBody({ mode: "all", bans: {}, solver: "pymoo" }).solver === "pymoo");
check("互补阵容包默认 3 不写键",
  !("portfolio_size" in D.sweepBody({ mode: "all", bans: {} })));
check("锚点池越界不写键",
  !("anchor_size" in D.sweepBody({ mode: "all", bans: {}, anchorSize: 3 })));

const solverPayload = { python: { version: "3.10.9" }, solvers: [
  { solver: "pymoo", available: false }, { solver: "map_elites", available: true }] };
const state = D.solverState(solverPayload);
eq("缺依赖后端不可用", state.isAvailable("pymoo"), false);
eq("依赖齐全后端可用", state.isAvailable("map_elites"), true);
eq("能力表里没有的后端按不可用", state.isAvailable("unknown_backend"), false);
eq("老服务端没有能力表时按可用宽容处理", D.solverState({}).isAvailable("pymoo"), true);
eq("能力表为空数组时同样宽容", D.solverState({ solvers: [] }).isAvailable("map_elites"), true);
eq("默认求解器是 pymoo", D.defaultSolver(), "pymoo");
check("求解器选项只剩新后端（旧版局部搜索已移除）",
  D.RECOMMEND_SOLVERS.concat(D.SWEEP_SOLVERS)
    .every((item) => item.key === "pymoo" || item.key === "pymoo_ga" || item.key === "map_elites"));
const options = D.solverOptions("single", solverPayload);
eq("单守阵两个后端（旧版局部搜索已移除）", options.length, 2);
eq("单守阵后端顺序", options.map((item) => item.key).join(","), "pymoo_ga,pymoo");
eq("不可用后端文案带提示", options[0].label, "单目标优化 (GA · 纯胜率优先)（需 .venv-solver）");
eq("扫榜三个后端（GA/NSGA-II/MAP-Elites）", D.solverOptions("sweep", solverPayload).length, 3);
eq("扫榜选项里有 map_elites",
  D.solverOptions("sweep", solverPayload).map((item) => item.key).join(","),
  "pymoo_ga,pymoo,map_elites");

const badges = D.solverBadges({ evaluation: { solver_backend: "pymoo", algorithm: "nsga2" },
  pareto_front: [{}, {}], archive_summary: { enabled: true, coverage: 0.4, num_elites: 12,
  qd_score: 3.25 }, portfolio: { selected: [{}] }, experience_logged: 7 });
eq("结果徽章条数", badges.length, 7);
has("徽章含帕累托套数", badges[2].label, "帕累托前沿 2 套");
has("徽章含网格覆盖率", badges[3].label, "40.0%");
has("徽章含互补阵容包", badges[5].label, "互补阵容包 1 套");
has("徽章含经验池条数", badges[6].label, "经验池已记录 7 条");
eq("没有 M4 字段时不出徽章", D.solverBadges({}).length, 0);

const portfolio = D.portfolioView({ total_opponents: 3,
  ranking: [{ rank: 1, formation_code: "AQA", weighted_winrate: 0.68, coverage_50: 2,
    coverage_70: 1, opponents_evaluated: 3 }],
  portfolio: { selected: [{ rank: 1, rank_overall: 1, formation_code: "AQA",
    weighted_win_rate: 0.68, coverage_70_count: 1, marginal_coverage_gain: 1,
    target_defenders: [{ label: "D0", win_rate: 0.83 }] }],
    opponents: 3, single_best_coverage_70: 0.3333, portfolio_oracle_coverage_70: 0.6667,
    coverage_gain_pp: 33.34 } });
check("单套最强通吃阵可用", portfolio.available && portfolio.single.code === "AQA");
eq("互补阵容包套数", portfolio.selected.length, 1);
eq("Oracle 提升百分点", portfolio.oracle.gainPp, 33.34);
has("Oracle 文案含单套与互补包", portfolio.oracle.text, "单套最佳 33.3% → 互补包 66.7%");

// ---------------------------------------------------------------- 宫格 / 转义
// ---------------------------------------------------------------- 背包快照新鲜度（Phase 2 修复 4）
const freshMissing = D.freshnessView({});
eq("缺 roster_freshness → 不可用", [freshMissing.available, freshMissing.stale, freshMissing.text],
  [false, false, ""]);
eq("空 payload → 不可用", D.freshnessView(null).available, false);
eq("roster_freshness 不是对象 → 不可用",
  D.freshnessView({ roster_freshness: "过期" }).available, false);
const freshStale = D.freshnessView({ roster_freshness: { stale: true, age_days: 3.84,
  generated_at: "2026-12-05T10:00:00", source: "generated_at",
  note: "背包快照已过期 3.8 天（2026-12-05），面板可能存在偏差，建议重新抓取最新背包" } });
eq("过期快照可用且 stale", [freshStale.available, freshStale.stale], [true, true]);
eq("过期快照年龄与生成时间透传", [freshStale.ageDays, freshStale.generatedAt],
  [3.84, "2026-12-05T10:00:00"]);
has("过期快照文案优先用后端 note", freshStale.text, "背包快照已过期 3.8 天");
const freshNoNote = D.freshnessView({ roster_freshness: { stale: true, age_days: 2.5,
  generated_at: "2026-12-07T09:00:00", note: null } });
has("缺 note 时按 age_days 拼文案", freshNoNote.text, "背包快照已过期 2.5 天");
has("缺 note 文案带生成时间", freshNoNote.text, "2026-12-07T09:00:00");
const freshOk = D.freshnessView({ roster_freshness: { stale: false, age_days: 0.4,
  generated_at: "2026-12-09T08:00:00", note: null } });
eq("未过期快照 stale=false", [freshOk.available, freshOk.stale], [true, false]);
has("未过期快照文案是中性描述", freshOk.text, "背包快照生成于");
eq("字符串年龄也能转数值", D.freshnessView({ roster_freshness: { stale: true,
  age_days: "4.2", note: null } }).ageDays, 4.2);

// ---------------------------------------------------------------- 宫格 / 转义
const formation = D.formationFromLineup({ mains: [{ slot: 0, race: 11, name: "甲" },
  { slot: 1, race: 12, name: "乙" }], links: [{ kind: "契约", owner_slot: 0, slot: 8, race: 13, name: "丙" }] });
eq("阵容转阵型主格（含契约自己的格子）", formation.ps.length, 3);
check("契约格号 8 也出现在棋盘上", formation.ps.some((item) => item.p === 8 && item.r === 13));
eq("契约写进 a", formation.ps[0].a.r, 13);
eq("名字表", D.namesFromLineup({ mains: [{ race: 11, name: "甲" }], links: [] })["11"], "甲");
eq("HTML 转义尖括号", D.htmlEscape("<img onerror=x>"), "&lt;img onerror=x&gt;");
eq("HTML 转义引号", D.htmlEscape('a"b'), "a&quot;b");
has("错误详情合并", D.friendlyError({ message: "失败", details: ["原因 1"] }), "原因 1");

// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  const message = "推荐页纯函数自检失败 " + failures.length + "/" + total + "：\n  - "
    + failures.join("\n  - ");
  const isMain = process.argv[1]
    && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url;
  if (isMain) { console.error(message); process.exit(1); }
  throw new Error(message);
}
const isMain = process.argv[1]
  && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url;
if (isMain) console.log("推荐页纯函数自检通过 " + passed + "/" + total);
