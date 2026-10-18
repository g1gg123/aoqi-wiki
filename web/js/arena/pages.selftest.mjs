// 排行榜守阵页面的运行期自检（Node + 最小 DOM 桩 + fetch 桩，不连网络、不读真实数据）：
//   node web/js/arena/pages.selftest.mjs
// 驱动真实模块：arena/stats.js 的 render（出场统计页）与 arena/home.js 的 render（含「自动抓取…」面板）。
// 只断言页面接线与渲染结果，不测样式。退出码 0 = 全部通过。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

// ---------------------------------------------------------------- DOM 桩
class FakeNode {
  constructor(tag) {
    this.tagName = tag;
    this.children = [];
    this.attrs = {};
    this.style = {};
    this.handlers = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.className = "";
  }
  // 与浏览器一致：textContent 赋值会替换全部子节点
  get textContent() { return (this.children || []).filter((c) => !(c instanceof FakeNode)).join(""); }
  set textContent(value) { this.children = value === "" || value === null || value === undefined ? [] : [String(value)]; }
  setAttribute(key, value) {
    this.attrs[key] = value;
    if (key === "value") this.value = value;
    if (key === "checked") this.checked = true;
  }
  addEventListener(type, fn) { (this.handlers[type] = this.handlers[type] || []).push(fn); }
  removeEventListener(type, fn) {
    this.handlers[type] = (this.handlers[type] || []).filter((item) => item !== fn);
  }
  append(...nodes) { this.children.push(...nodes); }
  replaceChildren(...nodes) { this.children = nodes.slice(); }
  querySelector(selector) {
    // 只支持抓取面板用到的这一种选择器（真实浏览器里同组单选只有一个 checked，自检里手动维护）
    const match = /^input\[name="([^"]+)"\]:checked$/.exec(selector);
    if (!match) return null;
    return all(this).find((node) => node.tagName === "input"
      && node.attrs.name === match[1] && node.checked) || null;
  }
  fire(type, event) { for (const fn of (this.handlers[type] || []).slice()) fn(event || {}); }
}

globalThis.Node = FakeNode;
globalThis.document = { createElement: (tag) => new FakeNode(tag) };

const timers = { handles: [], cleared: 0 };
globalThis.setInterval = (fn, ms) => { const handle = { fn, ms }; timers.handles.push(handle); return handle; };
globalThis.clearInterval = (handle) => { if (handle) { timers.cleared += 1; handle.cleared = true; } };
globalThis.window = { addEventListener() {}, removeEventListener() {} };
globalThis.location = { hash: "", reload() { globalThis.location.reloaded = true; } };
// 复制按钮走 navigator.clipboard；自检里只记下复制内容（Node 24 的 navigator 是只读 getter）
const clipboard = { text: null };
Object.defineProperty(globalThis, "navigator", { configurable: true, writable: true,
  value: { clipboard: { writeText: async (text) => { clipboard.text = text; } } } });

function all(node, out) {
  const list = out || [];
  list.push(node);
  for (const child of node.children || []) if (child instanceof FakeNode) all(child, list);
  return list;
}
const directText = (node) => (node.children || []).filter((c) => !(c instanceof FakeNode)).join("");
const text = (node) => directText(node) + " " + (node.children || [])
  .filter((c) => c instanceof FakeNode).map(text).join(" ");
function findText(root, needle) {
  return all(root).filter((node) => directText(node).includes(needle));
}
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const flush = async (rounds) => { for (let index = 0; index < (rounds || 8); index += 1) await tick(); };

// ---------------------------------------------------------------- 桩数据与 fetch
const INDEX = {
  capture_dir: "C:/合成/capture",
  files: [{ name: "capture/roster-classic-zone1-rank-data.json", mtime: 1792290500, format: "rank-data",
    job: null, stats: { ranks: 1, defends: 2 }, error: null }],
  tasks: [
    { key: "classic-zone1", name: "经典·战区1（希望）", kind: "arena", field: "classic", zone: 1,
      zone_name: "希望", scene: "经典竞技场", top: 50, rank_count: 1, defend_count: 2,
      coverage: { top: 50, got: 1, missing: [2], rank_linked: 1 } },
    { key: "paiwei", name: "排位赛·传说榜", kind: "paiwei", field: null, zone: null, zone_name: null,
      scene: "排位赛", top: 100, rank_count: 1, defend_count: 1,
      coverage: { top: 100, got: 1, missing: [], rank_linked: 1 } },
  ],
  warnings: [],
};
const STATS = {
  task: "all", task_name: "全部任务", group: "base", total_defends: 3, total_pets: 10, distinct: 2,
  notes: ["合成提示"],
  rows: [
    { key: 6984, name: "雷", count: 3, rate: 1, roles: { 主精灵: 3, 契约精灵: 0, 同格附属: 1 },
      skins: [{ race_id: 7433, name: "皮肤名", count: 2 }], tasks: { "classic-zone1": 2, paiwei: 1 } },
    { key: 7577, name: "[灵初]乙", count: 1, rate: 0.3333333333333333,
      roles: { 主精灵: 1, 契约精灵: 0, 同格附属: 0 }, skins: [], tasks: { paiwei: 1 } },
  ],
};
const TASK_VIEW = {
  task: INDEX.tasks[0], warnings: [],
  ranks: [{ rank: 1, username: "甲", nick_name: "甲", ever_max_zdl: 500000 }],
  defends: [{ uid: 101, name: "甲", rank: 1, rank_source: "rank_list", speed: 1200, power: 409707,
    pets_count: 1, file: "capture/roster-classic-zone1-rank-data.json" }],
};
const DEFEND = {
  task: { key: "classic-zone1", name: "经典·战区1（希望）", scene: "经典竞技场" },
  file: "capture/roster-classic-zone1-rank-data.json", rank: 1, uid: 101, name: "甲", speed: 1200,
  power: 409707, formation: { ps: [{ p: 0, r: 6984, a: { p: 8, r: 6990 } }], sc: {} },
  // 后端按图鉴 groupRaceId 换算过：names 与 pets[].name 都已经是本体名
  names: { "6984": "雷本体", "6990": "契约本体" }, base_applied: true,
  extra: { affix: 6, hero_skill: 306362, psychic_skill: null, element_skill_id: null, tsd: "" },
  code: "AQ合成LEGEND",
  pets: [{ slot: 0, instance_id: 11, race_id: 6984, name: "雷本体", base_race_id: 6984, level: 120,
    power: 30000, contract: false, companion_to: null }], warnings: [],
};
// 配置里那一只是皮肤（记录名「雷皮肤」、本体「雷本体」、玩家昵称「小雷」）：
// 页面只能显示本体名 + 昵称，绝不出现「皮肤名 ｜ 本体：…」
const CONFIG = { available: true, affix: { id: 6, desc: "命中率+20%" }, hero_skill: null,
  psychic_skill: null, transform_skills: [], warnings: [], unknown: {},
  pets: { 11: { role: "主精灵", name: "雷皮肤", base_name: "雷本体", is_skin: true,
    custom_name: "小雷", element_name: "神火", jobs: "利爪", carry_kind: null,
    panel: null, equipment: null, skills: null, unknown: {} } } };
const KINDS = { pilot: "5 人试点（经典战区1前5）", sweep_all: "全量（经典/传奇各3战区前50 + 排位前100）",
  task: "单个任务", fill_missing: "按已有数据补漏", dry_run: "只预览全量计划（不抓包、不需要管理员）" };
const JOBS = {
  kinds: KINDS,
  tasks: [{ key: "classic-zone1", name: "经典·战区1（希望）" }, { key: "paiwei", name: "排位赛·传说榜" }],
  jobs: [], running: null, job_dir: "C:/合成/capture/arena-jobs", warnings: [],
};
const JOB_ID = "20261018-120000";
const RUNNING_JOB = { job_id: JOB_ID, kind: "task", state: "等待提权", pending: true, pid: null,
  finished: null, exit_code: null, started: 1792290500, args: { kind: "task", task: "classic-zone1" } };
const FINISHED_JOB = Object.assign({}, RUNNING_JOB, { pending: false, pid: 4321, finished: 1792290600,
  exit_code: 0, state: "已结束" });

let jobsPolls = 0;
const calls = [];
// 详情场景：`/api/arena/defend` 按调用顺序给响应，配置接口可挂起或直接失败
const scenario = { details: [DEFEND], index: 0, configError: null, configPending: false };
const gates = { release: null };
globalThis.fetch = async (url, options) => {
  const target = String(url);
  calls.push({ url: target, options });
  let body;
  if (target.startsWith("/api/arena/index")) body = INDEX;
  else if (target.startsWith("/api/arena/stats")) body = STATS;
  else if (target.startsWith("/api/arena/task")) body = TASK_VIEW;
  else if (target.startsWith("/api/arena/defend-config")) {
    if (scenario.configError) {
      return { ok: false, status: 503, json: async () => ({ error: scenario.configError }) };
    }
    if (scenario.configPending) {
      return new Promise((resolve) => {
        gates.release = () => resolve({ ok: true, status: 200, json: async () => CONFIG });
      });
    }
    body = CONFIG;
  } else if (target.startsWith("/api/arena/defend")) {
    body = scenario.details[Math.min(scenario.index, scenario.details.length - 1)];
    scenario.index += 1;
  } else if (target.startsWith("/api/arena/jobs/log")) {
    body = { job_id: JOB_ID, lines: ["==== 单个任务 开始 ====", "第一行", "==== 退出码 0 ===="] };
  } else if (target.startsWith("/api/arena/jobs/start")) {
    body = { job_id: JOB_ID, state: "等待提权" };
  } else if (target.startsWith("/api/arena/jobs")) {
    jobsPolls += 1;
    if (jobsPolls === 1) body = JOBS;                                   // 面板刚打开：还没有任务
    else if (jobsPolls === 2) body = Object.assign({}, JOBS, { running: RUNNING_JOB });
    else body = Object.assign({}, JOBS, { jobs: [FINISHED_JOB], running: null });
  } else {
    throw new Error("自检没有准备这个接口：" + target);
  }
  return { ok: true, status: 200, json: async () => body };
};

// ---------------------------------------------------------------- 断言框架
const failures = [];
let passed = 0;
function check(name, ok, extra) {
  if (ok) { passed += 1; return; }
  failures.push(name + (extra === undefined ? "" : "：" + String(extra)));
}
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual));

// ---------------------------------------------------------------- 出场统计页
const statsPage = await load("stats.js");
const homePage = await load("home.js");

const statsBox = new FakeNode("div");
await statsPage.render(statsBox, new URLSearchParams("task=all"));
const statsText = text(statsBox);
const rowsOf = () => all(statsBox).filter((node) => node.tagName === "tr").slice(1);
check("统计页显示摘要", statsText.includes("样本 3 条守阵、10 只精灵记录、2 种精灵"), statsText.slice(0, 140));
check("统计页显示 notes", statsText.includes("合成提示"));
check("统计页显示口径与数据源", statsText.includes("口径：按本体") && statsText.includes("数据源：合并全部"));
check("页签带样本数", Boolean(findText(statsBox, "全部任务 3").length)
  && Boolean(findText(statsBox, "经典·战区1（希望） 2").length)
  && Boolean(findText(statsBox, "排位赛·传说榜 1").length));
check("给出返回守阵页链接", all(statsBox).some((node) => node.tagName === "a"
  && node.attrs.href.startsWith("#/arena")));
check("外观明细在精灵名下面", statsText.includes("皮肤名#7433×2"));
check("各任务列（0 的不列）", statsText.includes("经典·战区1（希望）:2 排位赛·传说榜:1"));
eq("表格数据行数", rowsOf().length, 2);
check("默认按次数降序：第 1 行是雷", text(rowsOf()[0]).includes("雷"), text(rowsOf()[0]));
check("出场率保留一位小数", text(rowsOf()[1]).includes("33.3%"), text(rowsOf()[1]));
check("身份次数分列", text(rowsOf()[0]).includes("3") && text(rowsOf()[0]).includes("1"));

const nameHead = all(statsBox).find((node) => node.tagName === "th" && directText(node).startsWith("精灵"));
nameHead.fire("click");
check("按名称升序后第 1 行换成乙", text(rowsOf()[0]).includes("[灵初]乙"), text(rowsOf()[0]));
const nameHeadAfter = all(statsBox).find((node) => node.tagName === "th" && directText(node).startsWith("精灵"));
check("表头显示排序方向", directText(nameHeadAfter).includes("▲"), directText(nameHeadAfter));

// ---------------------------------------------------------------- 守阵页 + 抓取面板
const homeBox = new FakeNode("div");
await homePage.render(homeBox, new URLSearchParams("task=classic-zone1"));
const homeText = text(homeBox);
check("守阵页有自动抓取入口", homeText.includes("自动抓取…"));
check("守阵页有出场统计链接（带 task 与 file 之外的参数）", all(homeBox).some((node) => node.tagName === "a"
  && directText(node).includes("精灵出场统计")
  && node.attrs.href.startsWith("#/arena/stats?task=classic-zone1")));
check("守阵页仍渲染出守阵详情", homeText.includes("布阵信息") && homeText.includes("复制阵型代码"));
check("说明文字提示按本体匹配背包", homeText.includes("游戏导入时按本体匹配你的背包精灵"));
// base_applied 为真：只有一份代码、一个复制按钮，页面上不出现皮肤名或「本体：」字样
const copyBtns = all(homeBox).filter((node) => node.tagName === "button" && directText(node).includes("复制"));
eq("只有一个复制按钮", copyBtns.length, 1);
const copyMain = copyBtns[0];
copyMain.fire("click");
await flush(2);
check("复制阵型代码复制的是 detail.code", clipboard.text === DEFEND.code, clipboard.text);
check("名称列显示本体名与昵称", homeText.includes("雷本体（昵称 小雷）"), homeText.slice(0, 200));
check("页面不出现「本体：」", !homeText.includes("本体："), homeText.slice(0, 200));
check("页面不出现「｜ 本体」", !homeText.includes("｜ 本体"));
check("页面不出现「去皮肤」", !homeText.includes("去皮肤"));

const jobsButton = findText(homeBox, "自动抓取…").find((node) => node.tagName === "button");
check("抓取面板按钮存在", Boolean(jobsButton));
jobsButton.fire("click");
await flush();
const panelText = text(homeBox);
check("面板显示 UAC 与游戏状态提醒", panelText.includes("UAC") && panelText.includes("游戏已登录并停在大厅"));
check("面板列出全部抓取种类", Object.keys(KINDS).every((key) => panelText.includes(KINDS[key])));
check("种类默认选中试点", all(homeBox).some((node) => node.tagName === "input"
  && node.attrs.value === "pilot" && node.checked));
check("面板有任务下拉", all(homeBox).some((node) => node.tagName === "select"
  && all(node).some((item) => directText(item) === "经典·战区1（希望）")));
check("面板打开就开始轮询", timers.handles.length >= 1);

// 选「单个任务」（模拟浏览器：同组单选互斥、select.value 默认取第一个选项）→ 点开始抓取
const pilotRadio = all(homeBox).find((node) => node.tagName === "input"
  && node.attrs.value === "pilot" && node.checked);
pilotRadio.checked = false;
const taskRadio = all(homeBox).find((node) => node.tagName === "input" && node.attrs.value === "task");
taskRadio.checked = true;
taskRadio.fire("change");
const taskSelect = all(homeBox).find((node) => node.tagName === "select"
  && all(node).some((item) => directText(item) === "经典·战区1（希望）"));
taskSelect.value = "classic-zone1";        // 浏览器里 select.value 默认是第一个选项
const startButton = findText(homeBox, "开始抓取").find((node) => node.tagName === "button");
check("开始抓取按钮存在", Boolean(startButton));
startButton.fire("click");
await flush();
const posted = calls.filter((item) => item.url.startsWith("/api/arena/jobs/start"));
eq("发起了抓取请求", posted.length, 1);
eq("请求体是选中的种类", JSON.parse(posted[0].options.body).kind, "task");
eq("请求体带上任务 key", JSON.parse(posted[0].options.body).task, "classic-zone1");
check("面板显示正在抓取的任务", text(homeBox).includes("正在抓取：" + JOB_ID), text(homeBox).slice(0, 200));
check("运行中时按钮显示任务 id", all(homeBox).some((node) => node.tagName === "button"
  && directText(node).includes("运行中：" + JOB_ID)));
check("运行中时开始按钮禁用", startButton.disabled === true);
check("日志尾部用 pre 文本节点显示", all(homeBox).some((node) => node.tagName === "pre"
  && directText(node).includes("第一行")));

// 下一次轮询：任务已结束 → 提示刷新数据；最近任务列表显示状态与退出码
timers.handles[0].fn();
await flush();
check("任务结束后提示刷新数据", text(homeBox).includes("抓取完成")
  && text(homeBox).includes("点此刷新数据"));
check("最近任务列表显示状态与退出码", text(homeBox).includes(JOB_ID)
  && text(homeBox).includes("已结束（退出码 0）"));

jobsButton.fire("click");                 // 收起面板 → 停止轮询
eq("收起面板后清除定时器", timers.cleared >= 1, true);

// ---------------------------------------------------------------- 详情：本体换算的三种状态
// 记录原样的详情（官方资源还没加载时后端给的就是这一份）
const SKIN_DEFEND = Object.assign({}, DEFEND, {
  names: { "6984": "雷皮肤", "6990": "契约皮肤" }, base_applied: false,
  pets: [Object.assign({}, DEFEND.pets[0], { name: "雷皮肤", base_race_id: null })],
});
// 资源加载后同一份详情的本体版本（后端再取一次给的就是它）
const BASE_DEFEND = Object.assign({}, DEFEND, {
  names: { "6984": "雷本体", "6990": "契约本体" }, base_applied: true,
  pets: [Object.assign({}, DEFEND.pets[0], { name: "雷本体", base_race_id: 6984 })],
});
const copyButtons = (box) => all(box).filter((node) => node.tagName === "button"
  && directText(node).includes("复制阵型代码"));

// ① 配置还在路上 + base_applied 为假：复制按钮禁用，文字提示正在换算本体
scenario.details = [SKIN_DEFEND, BASE_DEFEND];
scenario.index = 0;
scenario.configPending = true;
const loadingBox = new FakeNode("div");
const rendering = homePage.render(loadingBox, new URLSearchParams("task=classic-zone1"));
await flush();
const loadingCopy = copyButtons(loadingBox);
eq("配置加载中只有一个复制按钮", loadingCopy.length, 1);
check("配置加载中复制按钮禁用", loadingCopy[0].disabled === true);
check("配置加载中提示换算本体中", directText(loadingCopy[0]).includes("换算本体中"),
  directText(loadingCopy[0]));
gates.release();
await rendering;
scenario.configPending = false;

// ② 配置成功但第一次详情不是本体版本：会再取一次详情，并用第二次的结果渲染
eq("第一次详情不是本体版本时会再取一次详情", scenario.index, 2);
const basedText = text(loadingBox);
check("第二次详情渲染出本体名", basedText.includes("雷本体") && !basedText.includes("雷皮肤"),
  basedText.slice(0, 200));
check("换算本体后复制按钮可用", copyButtons(loadingBox)[0].disabled === false);
check("换算本体后没有「可能含皮肤」提示", !basedText.includes("可能含皮肤"));

// ③ 配置接口失败（资源不可用）：按钮可用、复制的还是记录原样的代码，并提示可能含皮肤
scenario.details = [SKIN_DEFEND];
scenario.index = 0;
scenario.configError = "官方资源加载失败（需要能访问官方资源或已有缓存）";
const errorBox = new FakeNode("div");
await homePage.render(errorBox, new URLSearchParams("task=classic-zone1"));
const errorText = text(errorBox);
const errorCopy = copyButtons(errorBox);
eq("配置失败时只有一个复制按钮", errorCopy.length, 1);
check("配置失败时复制按钮可用", errorCopy[0].disabled === false);
check("配置失败时不提示换算本体中", !directText(errorCopy[0]).includes("换算本体中"),
  directText(errorCopy[0]));
check("配置失败时提示可能含皮肤", errorText.includes("可能含皮肤"), errorText.slice(0, 200));
errorCopy[0].fire("click");
await flush(2);
check("配置失败时复制的是详情里的代码", clipboard.text === SKIN_DEFEND.code, clipboard.text);
scenario.configError = null;

// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);
