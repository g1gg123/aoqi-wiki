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
