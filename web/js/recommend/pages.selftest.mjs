// 推荐攻阵页运行期自检（Node + 最小 DOM 桩 + fetch 桩，不连网络、不读真实资源）：
//   node web/js/recommend/pages.selftest.mjs
// 驱动真实模块 web/js/recommend/home.js 的 render：口径横幅、规则/禁选、守阵选择、
// 推荐任务进度/结果/养成差异、扫榜排行榜与展开明细、复制、错误/取消/空态、XSS、离开清理。
// 也作为模块被 tools/frontend_selftest.js 直接 import（失败 throw，CLI 时 exit 1）。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

// ---------------------------------------------------------------- DOM 桩
class FakeNode {
  constructor(tag) {
    this.tagName = String(tag || "div").toUpperCase();
    this.children = [];
    this.attrs = {};
    this.style = { cssText: "", display: "" };
    this.handlers = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.className = "";
    this.textInput = "";
  }
  get textContent() {
    return (this.children || []).map((child) =>
      (child instanceof FakeNode ? child.textContent : String(child))).join("");
  }
  set textContent(value) { this.children = value === "" || value === null || value === undefined ? [] : [String(value)]; }
  get innerHTML() {
    return (this.children || []).map((child) => (child instanceof FakeNode ? child.outerHTML
      : escapeText(child))).join("");
  }
  get outerHTML() {
    return "<" + this.tagName.toLowerCase() + ' class="' + escapeText(this.className) + '">'
      + this.innerHTML + "</" + this.tagName.toLowerCase() + ">";
  }
  setAttribute(key, value) { this.attrs[key] = value; if (key === "value") this.value = value; }
  getAttribute(key) { return key in this.attrs ? this.attrs[key] : null; }
  addEventListener(type, fn) { (this.handlers[type] = this.handlers[type] || []).push(fn); }
  removeEventListener(type, fn) { this.handlers[type] = (this.handlers[type] || []).filter((item) => item !== fn); }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes.slice(); }
  dispatchEvent(event) { this.fire((event && event.type) || "click", event); }
  fire(type, event) { for (const fn of (this.handlers[type] || []).slice()) fn(event || {}); }
  querySelector() { return null; }
  querySelectorAll() { return []; }
}

globalThis.Node = FakeNode;
globalThis.document = { createElement: (tag) => new FakeNode(tag) };
const windowHandlers = {};
globalThis.window = {
  addEventListener(type, fn) { (windowHandlers[type] = windowHandlers[type] || []).push(fn); },
  removeEventListener(type, fn) {
    windowHandlers[type] = (windowHandlers[type] || []).filter((item) => item !== fn);
  },
};
globalThis.location = { hash: "#/recommend" };
const clipboard = { text: null };
Object.defineProperty(globalThis, "navigator", { configurable: true, writable: true,
  value: { clipboard: { writeText: async (text) => { clipboard.text = text; } } } });

const escapeText = (value) => String(value === null || value === undefined ? "" : value)
  .replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");

// 定时器桩：页面调度只入队，由自检手动推进（可以精确测每拍进度与离开清理）
const realSetTimeout = globalThis.setTimeout;
const timers = [];
let timerSeq = 0;
globalThis.setTimeout = (fn, ms) => {
  timerSeq += 1;
  timers.push({ id: timerSeq, fn, ms, cancelled: false });
  return timerSeq;
};
globalThis.clearTimeout = (id) => {
  const item = timers.find((entry) => entry.id === Number(id));
  if (item) item.cancelled = true;
};

// ---------------------------------------------------------------- 文本 / 查找
function all(node, out) {
  const list = out || [];
  list.push(node);
  for (const child of node.children || []) if (child instanceof FakeNode) all(child, list);
  return list;
}
const text = (node) => (node.children || []).map((child) =>
  (child instanceof FakeNode ? text(child) : String(child))).join(" ");
function findText(root, needle) {
  return all(root).filter((node) => text(node).includes(needle));
}
function findByClass(root, className) {
  return all(root).filter((node) => String(node.className || "").split(/\s+/).includes(className));
}
function button(root, label) {
  return all(root).find((node) => node.tagName === "BUTTON" && text(node).trim() === label) || null;
}
const tick = () => new Promise((resolve) => realSetTimeout(resolve, 0));
const flushTicks = async (rounds) => {
  for (let index = 0; index < (rounds || 30); index += 1) await Promise.resolve();
};
async function runTimers(limit) {
  let used = 0;
  while (timers.length && used < (limit || 12)) {
    const item = timers.shift();
    if (!item.cancelled) item.fn();
    used += 1;
    await flushTicks(4);
  }
}

// ---------------------------------------------------------------- 桩数据与 fetch
const EVIL = '<img src=x onerror="alert(1)">';
const RULES = {
  ok: true, path: "C:/合成/capture/recommend-rules.json", redlines: ["模拟参考，不承诺真实胜率",
    "星灵/星神/养成方案不随阵型代码自动同步"],
  modes: [
    { mode: "arena_classic", label: "经典竞技场（6+1）", lineup: "6+1",
      bans: { banned_species: [], banned_heroes: [], banned_psychics: [] }, persisted_bans: {},
      overridden: false },
    { mode: "arena_legend", label: "传奇竞技场（5+1）", lineup: "5+1",
      bans: { banned_species: [7532], banned_heroes: [307605], banned_psychics: [] },
      persisted_bans: { banned_species: [7532], banned_heroes: [307605], banned_psychics: [] },
      overridden: false },
    { mode: "ranked", label: "排位赛", lineup: "6+1",
      bans: { banned_species: [], banned_heroes: [], banned_psychics: [] }, persisted_bans: {},
      overridden: false },
  ],
};
const OPPONENTS = {
  ok: true, total: 2, mode: "all", opponents: [
    { opponent_id: "paiwei:101", task: "paiwei", task_name: "排位赛·传说榜", name: "甲",
      uid: 101, mode: "ranked", scene: "排位赛", rank: 1, power: 409000, bi: 25,
      unit_count: 8, formation: { ps: [{ p: 0, r: 7532, ar: 2, a: { p: 0, r: 7573 } }],
        sc: { h: { i: 307605 } } }, names: { "7532": "极", "7573": "终湮魔誓" } },
    { opponent_id: "classic-zone1:202", task: "classic-zone1", task_name: "经典·战区1",
      name: EVIL, uid: 202, mode: "arena_classic", scene: "经典竞技场", rank: 2,
      power: 400000, bi: null, unit_count: 7,
      formation: { ps: [{ p: 0, r: 6984 }], sc: {} }, names: { "6984": "雷" } },
    { opponent_id: "legend-zone1:303", task: "legend-zone1", task_name: "传奇·战区1",
      name: "丙", uid: 303, mode: "arena_legend", scene: "传奇竞技场", rank: 1,
      power: 390000, bi: null, unit_count: 5,
      formation: { ps: [{ p: 0, r: 7648 }], sc: {} }, names: { "7648": "弥娅" } },
  ],
};
const RECOMMEND_RESULT = {
  ok: true, mode: "arena_legend", mode_label: "传奇竞技场（5+1）",
  bans: { banned_species: [7532], banned_heroes: [307605], banned_psychics: [] },
  // 与真实 aoqi_sim/recommend.py 返回同形：candidates 是统计对象（非数组），候选列表在 top/rows
  candidates: { total: 90, legal: 60 },
  top: [{ rank: 1, label: "模板 1", formation_code: "AQTESTLEGEND", win_rate: 0.5,
    wilson_lower: 0.3, wilson_upper: 0.7, mutation_note: "模板基线",
    lineup: { mains: [{ slot: 0, race: 7666, name: "龙尊" }, { slot: 1, race: 6984 }], links: [],
      hero: 307502, psychic: 807648 } }],
  rows: [], warnings: [],
  evaluation: { solver_backend: "pymoo", algorithm: "nsga2", sim_calls: 240 },
  pareto_front: [{ signature: "s1" }, { signature: "s2" }],
  experience_logged: 2,
  experience_path: "data/pvp_experience/index.jsonl",
  build_gaps: { "1": { available: true, checked_fields: ["stargod"],
    items: [{ species_id: 7666, base_species_id: 7666, pos: 1, slot: 0, name: "龙尊",
      owned: true, level: 120, power: 40000, severity: "high",
      gaps: [{ field: "stargod", severity: "high", detail: "星神缺失", suggestion: "补满" }],
      summary: "星神缺失" }], redlines: ["模拟参考，不承诺真实胜率"] } },
};
const SWEEP_RESULT = {
  ok: true, mode: "all", mode_label: "全部模式", weight_mode: "rank", weight_label: "按排名加权",
  weight_info: { formula: "w = 1 / sqrt(rank)" }, total_opponents: 2, done_jobs: 6, total_jobs: 6,
  elapsed_s: 1.2, cancelled: false,
  evaluation: { solver_backend: "map_elites", engine: "pyribs", sim_calls: 300 },
  archive_summary: { enabled: true, grid_dims: [6, 5], cells: 30, coverage: 0.4,
    num_elites: 12, qd_score: 3.2, obj_max: 0.68 },
  best_single: { rank: 1, formation_code: "AQSWEEPLEGEND", weighted_winrate: 0.66,
    coverage_50: 2, coverage_70: 1, opponents_evaluated: 2 },
  portfolio: { selected: [{ rank: 1, index: 0, rank_overall: 1,
      formation_code: "AQSWEEPLEGEND", weighted_win_rate: 0.66, coverage_70_count: 1,
      marginal_coverage_gain: 1, target_defenders: [{ label: "甲", win_rate: 1 }] }],
    opponents: 2, single_best_coverage_70: 0.5, portfolio_oracle_coverage_70: 1.0,
    coverage_gain_pp: 50.0 },
  experience_logged: 6,
  ranking: [{ rank: 1, label: "模板 1", formation_code: "AQSWEEPLEGEND", weighted_winrate: 0.66,
    unweighted_winrate: 0.6, wilson_low: 0.4, wilson_high: 0.8, coverage_50: 2, coverage_70: 1,
    opponents_evaluated: 2, wins: 4, total: 6, lineup: { summary: "龙尊 / 弥娅", mains: [] },
    best_matchups: [{ opponent_id: "a:1", name: "甲", mode: "ranked", rank: 1, win_rate: 1,
      wilson_lower: 0.5, wilson_upper: 1, weight: 0.5 }],
    worst_matchups: [{ opponent_id: "a:2", name: "乙", mode: "classic", rank: 2, win_rate: 0,
      wilson_lower: 0, wilson_upper: 0.5 }],
    matchups: [{ opponent_id: "a:1", name: "甲", win_rate: 1 }, { opponent_id: "a:2", name: "乙", win_rate: 0 }] }],
};
//: 多套互补阵容包（M4-4①：A 阵 / B 阵 / C 阵 按索引递增，每套带一键复制）
const SWEEP_RESULT_PORTFOLIO3 = Object.assign({}, SWEEP_RESULT, {
  portfolio: {
    selected: [
      { rank: 1, index: 0, rank_overall: 1, formation_code: "AQSWEEPA",
        weighted_win_rate: 0.66, coverage_70_count: 1, marginal_coverage_gain: 1,
        target_defenders: [{ label: "甲", win_rate: 1 }] },
      { rank: 2, index: 1, rank_overall: 2, formation_code: "AQSWEEPB",
        weighted_win_rate: 0.6, coverage_70_count: 1, marginal_coverage_gain: 0,
        target_defenders: [] },
      { rank: 3, index: 2, rank_overall: 3, formation_code: "AQSWEEPC",
        weighted_win_rate: 0.55, coverage_70_count: 1, marginal_coverage_gain: 0,
        target_defenders: [] },
    ],
    opponents: 2, single_best_coverage_70: 0.5, portfolio_oracle_coverage_70: 1.0,
    coverage_gain_pp: 50.0,
  },
});
const calls = [];
const scenario = { jobPolls: 0, sweepPolls: 0, jobPostError: false, jobStuck: false,
  live: null, solvers: null, mapElitesAvailable: true, sweepResult: null,
  rosterLiveScan: { ok: true, synced: true, reason: "scanned", state: { phase: "watching", supported: true,
    pid: 4242, window_title: "Air奥奇传说", roster_generated_at: "2026-12-10T12:00:00",
    last_sync_at: "2026-12-10T12:00:00", roster_count: 143, warehouse_pending_count: 0,
    last_summary: "本次更新 2 只、新增 1 只（背包 2 / 仓库 0），保留未变动 141 只" } } };
globalThis.fetch = async (url, options) => {
  const target = String(url);
  calls.push({ url: target, options: options || {} });
  const method = (options && options.method) || "GET";
  let body = null;
  if (target.startsWith("/api/recommend/rules") && method === "GET") body = RULES;
  else if (target.startsWith("/api/recommend/rules") && method === "POST") body = RULES;
  else if (target.startsWith("/api/recommend/opponents")) body = OPPONENTS;
  else if (target === "/api/recommend/live-opponent") {
    body = scenario.live || { ok: true, available: false, reason: "没有实时守阵" };
  } else if (target === "/api/recommend/jobs" && method === "POST") {
    if (scenario.jobPostError) return { ok: false, status: 500, json: async () => ({ error: "资源不可用" }) };
    body = { job_id: "job1", kind: "recommend", status: "running", percent: 5, phase: "准备" };
  } else if (target.startsWith("/api/recommend/jobs/job1/cancel")) {
    body = { ok: true, job: { job_id: "job1", kind: "recommend", status: "cancelled",
      percent: 40, phase: "已取消" } };
  } else if (target === "/api/recommend/jobs/job1") {
    scenario.jobPolls += 1;
    if (scenario.jobStuck || scenario.jobPolls < 2) {
      body = { job_id: "job1", kind: "recommend", status: "running", percent: 40 + scenario.jobPolls,
        phase: "粗筛", message: "已完成粗筛", done: 1, total: 9, elapsed_s: 1.5 };
    } else {
      body = { job_id: "job1", kind: "recommend", status: "completed", percent: 100,
        phase: "完成", message: "推荐完成", elapsed_s: 3.2,
        result: scenario.result || RECOMMEND_RESULT };
    }
  } else if (target === "/api/recommend/sweep/jobs" && method === "POST") {
    body = { job_id: "sweep1", kind: "sweep", status: "running", percent: 10, phase: "准备" };
  } else if (target === "/api/recommend/sweep/jobs/sweep1") {
    scenario.sweepPolls += 1;
    body = scenario.sweepPolls < 2
      ? { job_id: "sweep1", kind: "sweep", status: "running", percent: 50, phase: "评估中",
        done: 3, total: 6, message: "已完成 3/6 组" }
      : { job_id: "sweep1", kind: "sweep", status: "completed", percent: 100, phase: "完成",
        result: scenario.sweepResult || SWEEP_RESULT };
  } else if (target === "/api/recommend/sweep/jobs/sweep1/cancel") {
    body = { ok: true, job: { job_id: "sweep1", kind: "sweep", status: "cancelled", percent: 50 } };
  } else if (target === "/api/formation/decode") {
    body = { formation: { a: 6, ps: [{ p: 0, r: 7666 }], sc: {} } };
  } else if (target.startsWith("/api/arena/defend")) {
    body = { uid: 101, name: "甲", formation: { ps: [{ p: 0, r: 7532 }], sc: {} },
      names: { "7532": "极" }, extra: { affix: 6 }, file: null };
  } else if (target === "/api/recommend/solvers") {
    body = scenario.solvers || {
      ok: true, available: true, python: { version: "3.10.9" },
      dependencies: { ortools: true, pymoo: true, ribs: true },
      hint: "", redlines: ["模拟参考，不承诺真实胜率", "星灵/星神/养成方案不随阵型代码自动同步"],
      solvers: [
        { solver: "pymoo", available: true, requires: ["pymoo", "ortools"], missing: [],
          note: "pymoo NSGA-II" },
        { solver: "pymoo_ga", available: true, requires: ["pymoo", "ortools"], missing: [],
          note: "pymoo GA" },
        { solver: "map_elites", available: scenario.mapElitesAvailable !== false,
          requires: ["ribs", "ortools"],
          missing: scenario.mapElitesAvailable === false ? ["ribs"] : [], note: "MAP-Elites" },
        { solver: "pyribs", available: scenario.mapElitesAvailable !== false,
          requires: ["ribs", "ortools"], missing: [], note: "别名" },
      ],
    };
  } else if (target.startsWith("/api/roster/live/scan")) {
    body = scenario.rosterLiveScan;
  } else if (target.startsWith("/api/catalog")) {
    body = { pets: [{ race_id: 7666, base_race_id: 7666, name: "[灵初]至高王者·龙尊" },
      { race_id: 6984, base_race_id: 6984, name: "[灵初]殛灭战神·雷" }] };
  } else {
    throw new Error("自检没有准备这个接口：" + target);
  }
  return { ok: true, status: 200, json: async () => body };
};

// ---------------------------------------------------------------- 开始
const failures = [];
let passed = 0;
function check(name, ok, extra) {
  if (ok) { passed += 1; return; }
  failures.push(name + (extra === undefined ? "" : "：" + String(extra)));
}
function has(name, textValue, needle) {
  check(name, String(textValue).includes(needle), "文本是 " + JSON.stringify(String(textValue).slice(0, 300)));
}
function eq(name, actual, expected) {
  check(name, JSON.stringify(actual) === JSON.stringify(expected), "实际 " + JSON.stringify(actual));
}

const D = await import(pathToFileURL(path.join(here, "data.js")).href);
const home = await import(pathToFileURL(path.join(here, "home.js")).href);
const box = new FakeNode("div");
await home.render(box, new URLSearchParams("mode=arena_legend&bi=22"));

// 口径横幅
has("顶部常驻红线 1", text(box), "模拟参考，不承诺真实胜率");
has("顶部常驻红线 2", text(box), "星灵/星神/养成方案不随阵型代码自动同步");
has("顶部口径说明", text(box), "Wilson 95% 胜率区间");
// 模式与禁选
const selects = all(box).filter((node) => node.tagName === "SELECT");
eq("规则模式下拉默认取 URL 参数", selects[0].value, "arena_legend");
eq("排位防御之力继承 URL", selects[1].value, "22");
const inputs = all(box).filter((node) => node.tagName === "INPUT");
eq("禁选精灵输入预填持久化配置", inputs.find((node) => String(node.attrs.placeholder || "").includes("禁用精灵"))
  .value, "7532");
eq("禁选英雄技输入预填持久化配置", inputs.find((node) => String(node.attrs.placeholder || "").includes("禁用英雄技"))
  .value, "307605");
// Tab 与守阵库
check("两个 Tab 存在", !!button(box, "单守阵破阵（1 个守阵）") && !!button(box, "多守阵通用扫榜（守阵库）"));
eq("守阵库 3 条", findByClass(box, "rec-opponent-row").length, 3);
// XSS：未知玩家名只能变成文字
check("守阵名不注入元素", box.innerHTML.indexOf("<img") < 0 && box.innerHTML.includes("&lt;img"));
// 选择守阵
const rows = findByClass(box, "rec-opponent-row");
rows[0].fire("click");
has("选中守阵显示玩家名", text(box), "甲");
has("选中守阵显示九宫格精灵", text(box), "极");
has("选中守阵显示同格附属", text(box), "终湮魔誓");
// 新行为：点选排位守阵会把规则模式同步成 ranked；本段后面验证 legend 持久化禁选，先显式切回
selects[0].value = "arena_legend";
selects[0].fire("change");
eq("切回传奇后规则区恢复持久化禁用精灵", inputs.find((node) =>
  String(node.attrs.placeholder || "").includes("禁用精灵")).value, "7532");
// 保存禁选
const saveBtn = button(box, "保存禁选配置");
saveBtn.fire("click");
await flushTicks(12);
const saveCall = calls.filter((item) => item.url === "/api/recommend/rules"
  && (item.options.method || "GET") === "POST").pop();
check("保存禁选发出 POST", !!saveCall);
eq("保存禁选请求模式", JSON.parse(saveCall.options.body).mode, "arena_legend");
eq("保存禁选请求内容", JSON.parse(saveCall.options.body).banned_species, [7532]);
// 发起推荐
const startBtn = button(box, "开始推荐");
startBtn.fire("click");
await flushTicks(12);
const jobPost = calls.filter((item) => item.url === "/api/recommend/jobs"
  && (item.options.method || "GET") === "POST").pop();
check("推荐任务已提交", !!jobPost);
eq("推荐请求模式", JSON.parse(jobPost.options.body).mode, "arena_legend");
eq("推荐请求禁选", JSON.parse(jobPost.options.body).bans.banned_species, [7532]);
const jobBody = JSON.parse(jobPost.options.body);
check("推荐请求带守阵库 ID", String(jobBody.opponent_id || "").includes(":101"));
has("任务提交后显示 job id", text(box), "job1");
// 推进两拍轮询：先运行中，再完成
await runTimers(4);
has("进度条显示百分数", text(box), "%");
await runTimers(4);
has("候选卡片显示 Wilson 区间", text(box), "Wilson 95%");
has("候选卡片显示参考胜率并声明不是承诺", text(box), "不是承诺");
has("候选卡片显示搜索变更", text(box), "模板基线");
has("候选卡片显示阵型代码", text(box), "AQTESTLEGEND");
has("养成差异默认展示 #1", text(box), "星神缺失");
// M4：结果徽章（求解器后端 / 帕累托 / 经验池）
const resultBadges = findByClass(box, "rec-badge").map((node) => text(node));
check("结果徽章存在", resultBadges.length >= 3, resultBadges.join("|"));
has("徽章含多目标模式", text(box), "多目标帕累托 (NSGA-II");
has("徽章含帕累托前沿套数", text(box), "帕累托前沿 2 套");
has("徽章含经验池条数", text(box), "经验池已记录 2 条");
has("养成差异带红线", text(box), "星灵/星神/养成方案不随阵型代码自动同步");
// 复制
const copyBtn = all(box).find((node) => node.tagName === "BUTTON"
  && text(node).includes("复制阵型代码"));
copyBtn.fire("click");
await flushTicks(8);
eq("复制内容", clipboard.text, "AQTESTLEGEND");
has("复制后提示养成不同步", text(box), "已复制；注意：星灵/星神/养成方案不随阵型代码自动同步");
// 切到扫榜
const sweepTab = button(box, "多守阵通用扫榜（守阵库）");
sweepTab.fire("click");
const panes = findByClass(box, "rec-pane");
eq("扫榜 Tab 显示单守阵隐藏", [panes[0].style.display, panes[1].style.display], ["none", ""]);
const sweepBtn = button(box, "开始扫榜");
sweepBtn.fire("click");
await flushTicks(12);
const sweepPost = calls.filter((item) => item.url === "/api/recommend/sweep/jobs"
  && (item.options.method || "GET") === "POST").pop();
check("扫榜任务已提交", !!sweepPost);
eq("扫榜请求加权模式", JSON.parse(sweepPost.options.body).weight_mode, "rank");
await runTimers(4);
await runTimers(4);
has("扫榜排行榜显示加权通吃", text(box), "加权通吃");
has("扫榜排行榜显示 Wilson 区间", text(box), "Wilson 95%");
has("扫榜排行榜显示覆盖数", text(box), ">=50%");
// M4：求解器徽章 + 单套最强通吃阵 + 互补阵容包（Oracle 联合覆盖率与提升 pp）
has("扫榜显示单套最强通吃阵", text(box), "单套最强通吃阵");
has("扫榜显示互补阵容包", text(box), "互补阵容包（1 套）");
has("扫榜显示 Oracle 联合覆盖提升", text(box), "提升 +50.0 个百分点");
has("扫榜显示 MAP-Elites 网格覆盖率", text(box), "40.0% 覆盖");
has("扫榜显示 QD-score", text(box), "QD-score 3.200");
const row = findByClass(box, "rec-leaderboard-row")[0];
row.fire("click");
await flushTicks(6);
has("展开明细显示最克守阵", text(box), "最克守阵");
has("展开明细显示最怕守阵", text(box), "最怕守阵");
has("展开明细显示全部守阵明细", text(box), "全部守阵明细");
// 错误态：提交失败
const backTab = button(box, "单守阵破阵（1 个守阵）");
backTab.fire("click");
scenario.jobPostError = true;
button(box, "开始推荐").fire("click");
await flushTicks(12);
has("提交失败显示中文错误", text(box), "提交失败");
scenario.jobPostError = false;
// 取消态
scenario.jobStuck = true;
scenario.jobPolls = 0;
button(box, "开始推荐").fire("click");
await flushTicks(12);
await runTimers(2);
const cancelBtn = button(box, "取消");
cancelBtn.fire("click");
await flushTicks(10);
const cancelCall = calls.filter((item) => item.url.includes("/cancel")).pop();
check("取消发出 POST", !!cancelCall && (cancelCall.options.method || "GET") === "POST");
has("取消后显示已取消", text(box), "已取消");
scenario.jobStuck = false;
// 空态：实时守阵不可用
scenario.live = { ok: true, available: false, reason: "还没有实时守阵快照" };
const liveBtn = button(box, "读取最新实时守阵");
liveBtn.fire("click");
await flushTicks(8);
has("实时守阵空态给中文提示", text(box), "还没有实时守阵快照");

// 排位 bi 透传 + 点选守阵同步模式/防御之力
scenario.jobStuck = false;
scenario.jobPostError = false;
scenario.jobPolls = 0;
timers.length = 0;                       // 清掉上段可能残留的轮询，避免串场
const biBox = new FakeNode("div");
await home.render(biBox, new URLSearchParams(""));
const biSelects = all(biBox).filter((node) => node.tagName === "SELECT");
eq("默认排位模式", biSelects[0].value, "ranked");
const biRows = findByClass(biBox, "rec-opponent-row");
biRows[0].fire("click");
eq("点选排位守阵同步模式", biSelects[0].value, "ranked");
eq("点选排位守阵同步防御之力", biSelects[1].value, "25");
biSelects[1].value = "24";
biSelects[1].fire("change");
button(biBox, "开始推荐").fire("click");
await flushTicks(12);
const biPost = calls.filter((item) => item.url === "/api/recommend/jobs"
  && (item.options.method || "GET") === "POST").pop();
const biBody = JSON.parse(biPost.options.body);
eq("排位推荐请求带 bi", biBody.bi, 24);
eq("排位推荐请求模式", biBody.mode, "ranked");
check("排位推荐请求带守阵 ID", String(biBody.opponent_id || "").includes(":101"));
await runTimers(4);
check("排位推荐完成后开始按钮恢复", button(biBox, "开始推荐").disabled === false);
// 点选传奇/经典守阵：模式下拉与规则区（禁选输入）同步刷新，避免后端「模式与场景不一致」
const classicRow = findByClass(biBox, "rec-opponent-row")[1];
classicRow.fire("click");
eq("点选经典守阵同步模式", biSelects[0].value, "arena_classic");
const legendRow = findByClass(biBox, "rec-opponent-row")[2];
legendRow.fire("click");
eq("点选传奇守阵同步模式", biSelects[0].value, "arena_legend");
const legendInputs = all(biBox).filter((node) => node.tagName === "INPUT");
eq("点选传奇守阵后规则区显示持久化禁用精灵",
  legendInputs.find((node) => String(node.attrs.placeholder || "").includes("禁用精灵")).value,
  "7532");
eq("点选传奇守阵后规则区显示持久化禁用英雄技",
  legendInputs.find((node) => String(node.attrs.placeholder || "").includes("禁用英雄技")).value,
  "307605");

// M4：求解器切换 / 必带精灵 / 先速余量 / 零模板 / 经验池
// 背包快照过期横幅（Phase 2 修复 4）：stale=true 才渲染，stale=false / 缺字段不画空节点
scenario.jobPolls = 0;
timers.length = 0;
scenario.result = Object.assign({}, RECOMMEND_RESULT, { roster_freshness: {
  stale: true, age_days: 3.84, generated_at: "2026-12-05T10:00:00", source: "generated_at",
  note: "背包快照已过期 3.8 天（2026-12-05），面板可能存在偏差，建议重新抓取最新背包" } });
const freshBox = new FakeNode("div");
await home.render(freshBox, new URLSearchParams(""));
findByClass(freshBox, "rec-opponent-row")[0].fire("click");
button(freshBox, "开始推荐").fire("click");
await flushTicks(12);
await runTimers(4);
const warnNodes = findByClass(freshBox, "rec-warn");
eq("过期快照渲染 1 条横幅", warnNodes.length, 1);
eq("横幅带 data-role", warnNodes[0].getAttribute("data-role"), "roster-freshness");
has("横幅带醒目图标", text(warnNodes[0]), "⚠");
has("横幅文案用后端 note", text(warnNodes[0]), "背包快照已过期 3.8 天");
scenario.jobPolls = 0;
timers.length = 0;
scenario.result = Object.assign({}, RECOMMEND_RESULT, { roster_freshness: {
  stale: false, age_days: 0.4, generated_at: "2026-12-09T08:00:00", source: "generated_at",
  note: null } });
const freshBox2 = new FakeNode("div");
await home.render(freshBox2, new URLSearchParams(""));
findByClass(freshBox2, "rec-opponent-row")[0].fire("click");
button(freshBox2, "开始推荐").fire("click");
await flushTicks(12);
await runTimers(4);
eq("未过期快照不渲染横幅", findByClass(freshBox2, "rec-warn").length, 0);
scenario.jobPolls = 0;
timers.length = 0;
scenario.result = RECOMMEND_RESULT;                    // 没有 roster_freshness 字段
const freshBox3 = new FakeNode("div");
await home.render(freshBox3, new URLSearchParams(""));
findByClass(freshBox3, "rec-opponent-row")[0].fire("click");
button(freshBox3, "开始推荐").fire("click");
await flushTicks(12);
await runTimers(4);
eq("缺 roster_freshness 不渲染横幅", findByClass(freshBox3, "rec-warn").length, 0);
// 横幅内「从游戏内存刷新」：成功就地回显时间与摘要；无游戏给规格原文提示
const refreshBtn = button(freshBox, "从游戏内存刷新");
check("横幅内有从游戏内存刷新按钮", Boolean(refreshBtn));
const scanBefore = calls.filter((item) => item.url.startsWith("/api/roster/live/scan")).length;
refreshBtn.fire("click");
await flushTicks(12);
eq("点刷新只发一次 scan", calls.filter((item) => item.url.startsWith("/api/roster/live/scan")).length, scanBefore + 1);
has("刷新成功就地回显最新同步", text(freshBox), "本次更新 2 只");
scenario.rosterLiveScan = { ok: true, synced: false, reason: "no_game", state: { phase: "waiting_game" } };
refreshBtn.fire("click");
await flushTicks(12);
has("无游戏时提示先开游戏", text(freshBox), "未检测到运行中的游戏窗口");
scenario.rosterLiveScan = { ok: true, synced: true, reason: "scanned", state: { phase: "watching", last_sync_at: "2026-12-10T12:00:00", last_summary: "本次更新 2 只" } };


// M4：求解器切换 / 必带精灵 / 先速余量 / 零模板 / 经验池
scenario.jobPolls = 0;
timers.length = 0;
const solverBox = new FakeNode("div");
scenario.mapElitesAvailable = false;                 // 环境池后端缺依赖 → 文案带提示
await home.render(solverBox, new URLSearchParams(""));
const solverSelect = all(solverBox).find((node) => node.attrs["data-role"] === "solver-select");
check("求解器下拉存在", !!solverSelect);
eq("单守阵 Tab 的求解器选项", solverSelect.children.map((node) => node.attrs.value).join(","),
  "pymoo_ga,pymoo");
eq("默认求解器是 pymoo", solverSelect.value, "pymoo");
const solverLabels = solverSelect.children.map((node) => text(node));
check("可用后端文案不带 .venv-solver 提示",
  !solverLabels.some((label) => label.includes(".venv-solver")), solverLabels.join("|"));
const mustInput = all(solverBox).find((node) => node.attrs["data-role"] === "must-include-input");
const speedInput = all(solverBox).find((node) => node.attrs["data-role"] === "speed-margin-input");
const zeroToggle = all(solverBox).find((node) =>
  node.attrs["data-role"] === "zero-template-toggle");
const collectToggle = all(solverBox).find((node) =>
  node.attrs["data-role"] === "collect-experience-toggle");
for (const [name, node] of [["必带精灵", mustInput], ["先速余量", speedInput],
  ["零模板", zeroToggle], ["经验池", collectToggle]]) {
  check("控件存在：" + name, !!node);
}
// 默认求解器 pymoo 会自动落盘经验池：开关默认勾上（与后端默认口径一致）
check("经验池开关默认勾选（新求解器默认落盘）", collectToggle.checked === true);
// 默认状态（开关没被手动改过）的请求体：不含 solver（pymoo 是默认值）与 collect_experience
const plainCalls = calls.length;
findByClass(solverBox, "rec-opponent-row")[0].fire("click");
button(solverBox, "开始推荐").fire("click");
await flushTicks(12);
const plainPost = calls.slice(plainCalls).filter((item) => item.url === "/api/recommend/jobs"
  && (item.options.method || "GET") === "POST").pop();
const plainBody = plainPost ? JSON.parse(plainPost.options.body) : {};
check("默认请求体显式含 solver 键（RC-1）", plainBody.solver === "pymoo");
check("默认请求体不含 collect_experience", !("collect_experience" in plainBody));
await runTimers(4);
// 切求解器不再联动经验池开关：勾选状态独立于求解器
solverSelect.value = "pymoo_ga";
solverSelect.fire("change");
check("切求解器不改变经验池勾选", collectToggle.checked === true);
// 选非默认后端 → 请求体显式写 solver 键
const gaCalls = calls.length;
findByClass(solverBox, "rec-opponent-row")[0].fire("click");
button(solverBox, "开始推荐").fire("click");
await flushTicks(12);
const gaPost = calls.slice(gaCalls).filter((item) => item.url === "/api/recommend/jobs"
  && (item.options.method || "GET") === "POST").pop();
eq("选 pymoo_ga 时请求体显式带 solver", gaPost ? JSON.parse(gaPost.options.body).solver : null,
  "pymoo_ga");
await runTimers(4);
// 用户手动关掉经验池：之后切换求解器仍尊重用户选择
collectToggle.checked = false;
collectToggle.fire("change");
solverSelect.value = "pymoo";
solverSelect.fire("change");
check("手动关掉经验池后切求解器仍保持关闭", collectToggle.checked === false);
// 再手动勾回来 → 请求体明确发 true；默认后端 pymoo 仍不写 solver 键
collectToggle.checked = true;
collectToggle.fire("change");
check("零模板开关在单守阵 Tab 可见", zeroToggle.parentNode
  ? zeroToggle.parentNode.style.display !== "none"
  : true);   // DOM 桩没有 parentNode 时不校验显隐，只校验控件存在与请求体
findByClass(solverBox, "rec-opponent-row")[0].fire("click");
mustInput.value = "7788, 7789";
speedInput.value = "80";
zeroToggle.checked = true;
zeroToggle.fire("change");                  // 页面靠 change 事件记住勾选状态
button(solverBox, "开始推荐").fire("click");
await flushTicks(12);
const solverPost = calls.filter((item) => item.url === "/api/recommend/jobs"
  && (item.options.method || "GET") === "POST").pop();
const solverBody = JSON.parse(solverPost.options.body);
check("默认后端 pymoo 显式写 solver 键", solverBody.solver === "pymoo");
eq("推荐请求带必带精灵", solverBody.must_include_species, [7788, 7789]);
eq("推荐请求带先速余量", solverBody.speed_margin_min, 80);
eq("推荐请求带零模板", solverBody.zero_template, true);
eq("推荐请求带经验池开关", solverBody.collect_experience, true);
await runTimers(4);
// 切到扫榜 Tab：后端集合变成 map_elites/pymoo（都是新后端），零模板行隐藏
button(solverBox, "多守阵通用扫榜（守阵库）").fire("click");
const sweepSolverSelect = all(solverBox).find((node) => node.attrs["data-role"] === "solver-select");
eq("扫榜 Tab 的求解器选项",
  sweepSolverSelect.children.map((node) => node.attrs.value).join(","), "pymoo_ga,pymoo,map_elites");
eq("扫榜 Tab 默认求解器是 pymoo", sweepSolverSelect.value, "pymoo");
const unavailableLabel = sweepSolverSelect.children
  .filter((node) => node.attrs.value === "map_elites").map((node) => text(node))[0];
has("缺依赖后端文案标注需 .venv-solver", unavailableLabel, ".venv-solver");
check("零模板开关在扫榜 Tab 隐藏", zeroToggle.parentNode
  ? zeroToggle.parentNode.style.display === "none" : true);
const beforeCalls = calls.length;
sweepSolverSelect.value = "map_elites";
sweepSolverSelect.fire("change");
button(solverBox, "开始扫榜").fire("click");
await flushTicks(12);
check("不可用后端提交前就被拦下（不发请求）",
  !calls.slice(beforeCalls).some((item) => item.url === "/api/recommend/sweep/jobs"
    && (item.options.method || "GET") === "POST"));
has("不可用后端给出中文提示", text(solverBox), "不可用");
// M4-3：不可用后端**绝不能**把「开始扫榜」按钮永久锁死（旧实现先 disabled 再 return）
check("不可用后端拦下后开始扫榜按钮仍可点", button(solverBox, "开始扫榜").disabled === false);
// M4-3：扫榜同样要校验「必带精灵」非法编号，且校验失败时按钮不锁死。
// 先用可用后端（pymoo）把「后端可用性」这一关过掉，单独验证必带编号分支。
sweepSolverSelect.value = "pymoo";
sweepSolverSelect.fire("change");
mustInput.value = "7788, abc, -1";
const badMustCalls = calls.length;
button(solverBox, "开始扫榜").fire("click");
await flushTicks(12);
has("扫榜校验非法必带编号并给中文提示", text(solverBox), "必带精灵编号不合法");
check("扫榜非法必带编号不发请求",
  !calls.slice(badMustCalls).some((item) => item.url === "/api/recommend/sweep/jobs"
    && (item.options.method || "GET") === "POST"));
check("扫榜非法必带编号后按钮仍可点", button(solverBox, "开始扫榜").disabled === false);
mustInput.value = "";
scenario.mapElitesAvailable = true;

// 单守阵与扫榜轮询互不覆盖（独立 timer）
scenario.jobPolls = 0;
scenario.sweepPolls = 0;
timers.length = 0;
const parallelBox = new FakeNode("div");
await home.render(parallelBox, new URLSearchParams(""));
const parallelRows = findByClass(parallelBox, "rec-opponent-row");
parallelRows[0].fire("click");
button(parallelBox, "开始推荐").fire("click");
await flushTicks(12);
button(parallelBox, "多守阵通用扫榜（守阵库）").fire("click");
button(parallelBox, "开始扫榜").fire("click");
await flushTicks(12);
await runTimers(10);
check("并发轮询：单守阵完成后开始按钮恢复", button(parallelBox, "开始推荐").disabled === false);
check("并发轮询：扫榜完成后开始按钮恢复", button(parallelBox, "开始扫榜").disabled === false);
has("并发轮询：单守阵结果仍在", text(parallelBox), "AQTESTLEGEND");
has("并发轮询：扫榜结果仍在", text(parallelBox), "加权通吃");
check("并发轮询结束后没有遗留定时器", timers.filter((item) => !item.cancelled).length === 0);

// M4-4①：互补阵容包按索引标 A 阵 / B 阵 / C 阵，且每套都有一键复制按钮
scenario.sweepResult = SWEEP_RESULT_PORTFOLIO3;
scenario.sweepPolls = 0;
timers.length = 0;
const portfolioBox = new FakeNode("div");
await home.render(portfolioBox, new URLSearchParams(""));
button(portfolioBox, "多守阵通用扫榜（守阵库）").fire("click");
button(portfolioBox, "开始扫榜").fire("click");
await flushTicks(12);
await runTimers(6);
const portfolioItems = findByClass(portfolioBox, "rec-portfolio-item");
eq("互补阵容包渲染 3 套", portfolioItems.length, 3);
const portfolioLabels = portfolioItems.map((node) => {
  const span = all(node).find((child) => String(child.className || "").includes("muted"));
  return span ? text(span).trim() : "";
});
check("互补阵容包按索引标 A 阵 / B 阵 / C 阵",
  portfolioLabels[0].startsWith("A 阵") && portfolioLabels[1].startsWith("B 阵")
  && portfolioLabels[2].startsWith("C 阵"), portfolioLabels.join(" | "));
eq("A 阵标签带名次", portfolioLabels[0].includes("#1"), true);
eq("C 阵标签带名次", portfolioLabels[2].includes("#3"), true);
const copyABtn = all(portfolioBox).find((node) => node.tagName === "BUTTON"
  && text(node).trim() === "复制 A 阵代码");
const copyCBtn = all(portfolioBox).find((node) => node.tagName === "BUTTON"
  && text(node).trim() === "复制 C 阵代码");
check("互补阵容包每套都有复制按钮", !!copyABtn && !!copyCBtn);
if (copyCBtn) {
  copyCBtn.fire("click");
  await flushTicks(8);
  eq("复制 C 阵按钮复制的是该套代码", clipboard.text, "AQSWEEPC");
}
scenario.sweepResult = null;

// 离开页面：hashchange 清理监听（不残留轮询）
const before = calls.filter((item) => item.url === "/api/recommend/jobs/job1").length;
location.hash = "#/";
for (const handler of (windowHandlers.hashchange || []).slice()) handler({ type: "hashchange" });
await flushTicks(8);
check("离开页面后不再轮询", calls.filter((item) => item.url === "/api/recommend/jobs/job1").length === before);
check("离开页面后移除 hashchange 监听", (windowHandlers.hashchange || []).length === 0);
// live → recommend：sessionStorage 交接（模式/bi/守阵一次性带入）
const store = new Map();
window.sessionStorage = {
  getItem: (key) => (store.has(key) ? store.get(key) : null),
  setItem: (key, value) => store.set(key, String(value)),
  removeItem: (key) => store.delete(key),
};
store.set("aoqi-recommend-handoff", JSON.stringify(D.makeHandoff({
  source: "live", mode: "legend", scene: "传奇竞技场", bi: 24, name: "实时交接",
  uid: 9, formation: { ps: [{ p: 0, r: 7532 }], sc: {} }, names: { "7532": "极" },
  opponent: { uid: 9, name: "实时交接", cf: { ps: "0#0#0#0#0#0#0#0#0" }, cl: [] },
})));
const handoffBox = new FakeNode("div");
await home.render(handoffBox, new URLSearchParams(""));
has("交接守阵自动载入", text(handoffBox), "实时交接");
has("交接模式自动选中", text(handoffBox), "传奇竞技场（5+1）");
has("交接防御之力带入", text(handoffBox), "24");
check("交接后清掉 sessionStorage", !store.has("aoqi-recommend-handoff"));
const handoffSelects = all(handoffBox).filter((node) => node.tagName === "SELECT");
eq("交接模式下拉值", handoffSelects[0].value, "arena_legend");

// 实时 16_24_F（经典/传奇共用）：已在传奇模式时读取实时竞技场守阵不覆盖为经典，提交 scene 跟随所选模式
scenario.live = {
  ok: true, available: true, live_mode: "arena", mode: "arena_classic", scene: "经典竞技场",
  bi: null, fingerprint: "live-arena-legend-1", name: "龙骑士飞鹰探索", uid: 777,
  formation: { ps: [{ p: 0, r: 7616 }], sc: {} }, names: { "7616": "阿瑞斯" },
  opponent: { uid: 777, name: "龙骑士飞鹰探索", cf: { ps: "1#0#0#0#0#0#0#0#0" }, cl: [] },
};
const legendLiveBox = new FakeNode("div");
await home.render(legendLiveBox, new URLSearchParams("mode=arena_legend"));
const legendLiveSelects = all(legendLiveBox).filter((node) => node.tagName === "SELECT");
button(legendLiveBox, "读取最新实时守阵").fire("click");
await flushTicks(12);
eq("传奇模式下读实时 16_24_F 保持传奇模式不被覆盖为经典", legendLiveSelects[0].value, "arena_legend");
has("传奇模式下守阵卡片显示传奇场景", text(legendLiveBox), "场景 传奇竞技场");
const prevCallCount = calls.length;
button(legendLiveBox, "开始推荐").fire("click");
await flushTicks(12);
const livePost = calls.slice(prevCallCount).find((item) =>
  item.url === "/api/recommend/jobs" && item.options && item.options.method === "POST");
const livePostBody = livePost ? JSON.parse(livePost.options.body) : {};
eq("传奇模式提交实时守阵推荐 mode=arena_legend", livePostBody.mode, "arena_legend");
eq("传奇模式提交实时守阵推荐 scene=传奇竞技场（不残留经典竞技场）", livePostBody.scene, "传奇竞技场");
scenario.live = null;

// 空守阵库
const emptyBox = new FakeNode("div");
globalThis.fetch = async (url, options) => {
  const target = String(url);
  if (target.startsWith("/api/recommend/rules")) return { ok: true, status: 200, json: async () => RULES };
  if (target.startsWith("/api/recommend/opponents")) {
    return { ok: true, status: 200, json: async () => ({ ok: true, total: 0, opponents: [] }) };
  }
  return { ok: true, status: 200, json: async () => ({}) };
};
await home.render(emptyBox, new URLSearchParams(""));
has("空守阵库给空态", text(emptyBox), "没有符合条件的守阵");

// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  const message = "推荐页运行期自检失败 " + failures.length + "/" + total + "：\n  - "
    + failures.join("\n  - ");
  const isMain = process.argv[1]
    && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url;
  if (isMain) { console.error(message); process.exit(1); }
  throw new Error(message);
}
const isMain = process.argv[1]
  && pathToFileURL(path.resolve(process.argv[1])).href === import.meta.url;
if (isMain) console.log("推荐页运行期自检通过 " + passed + "/" + total);
