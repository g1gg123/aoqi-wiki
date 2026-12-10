// 更新数据页的运行期自检（Node + 最小 DOM 桩 + fetch 桩，不连网络、不读真实数据）：
//   node web/js/data/pages.selftest.mjs
// 驱动真实模块 web/js/data/home.js 的 render：三张工具卡（守阵 / 背包 / 精灵头像）的表单与请求体、
// 第 4 张「新精灵检测与自动建模」卡的状态摘要与缺口明细、三个模型按钮的禁用态与请求体、
// 轮询与状态、合并后的最近任务表、日志尾部、离开页面停轮询。只断言接线与渲染结果，不测样式。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

// ---------------------------------------------------------------- DOM 桩
// 非 FakeNode 的子节点按浏览器语义转成文字（`null` 会变成字符串 "null"）：
// 这样「裸 null 被插成文字」的回归才测得到。
const asChild = (node) => (node instanceof FakeNode ? node : String(node));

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
  // 与浏览器一致：非 Node 的子节点会被转成文字插进去（所以裸 null/undefined 必须被断言抓到）
  append(...nodes) { this.children.push(...nodes.map(asChild)); }
  replaceChildren(...nodes) { this.children = nodes.map(asChild); }
  querySelector(selector) {
    // 只支持表单用到的那一种选择器（真实浏览器里同组单选只有一个 checked，自检里手动维护）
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
const winHandlers = {};
globalThis.window = {
  addEventListener(type, fn) { (winHandlers[type] = winHandlers[type] || []).push(fn); },
  removeEventListener(type, fn) { winHandlers[type] = (winHandlers[type] || []).filter((item) => item !== fn); },
};
const fireWindow = (type) => { for (const fn of (winHandlers[type] || []).slice()) fn({}); };
globalThis.location = { hash: "#/data", reload() { globalThis.location.reloaded = true; } };

function all(node, out) {
  const list = out || [];
  list.push(node);
  for (const child of node.children || []) if (child instanceof FakeNode) all(child, list);
  return list;
}
const directText = (node) => (node.children || []).filter((c) => !(c instanceof FakeNode)).join("");
const text = (node) => directText(node) + " " + (node.children || [])
  .filter((c) => c instanceof FakeNode).map(text).join(" ");
const findText = (root, needle) => all(root).filter((node) => directText(node).includes(needle));
const buttons = (root, needle) => findText(root, needle).filter((node) => node.tagName === "button");
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const flush = async (rounds) => { for (let index = 0; index < (rounds || 8); index += 1) await tick(); };

// ---------------------------------------------------------------- 桩数据与 fetch
const CODE = "AQ" + "合成".repeat(3) + "LEGEND";
const KINDS = { pilot: "5 人试点（经典战区1前5）", sweep_all: "全量（经典/传奇各3战区前50 + 排位前100）",
  task: "单个任务", fill_missing: "按已有数据补漏", dry_run: "只预览全量计划（不抓包、不需要管理员）" };
const ROSTER_KINDS = { roster: "更新背包与仓库灵初精灵（重新登录游戏或点开仓库精灵，管理员抓包）" };
const TASKS = [{ key: "classic-zone1", name: "经典·战区1（希望）" }, { key: "paiwei", name: "排位赛·传说榜" }];
const ARENA_ID = "20261019-120000";
const ROSTER_ID = "20261019-121500";
const RUNNING_ARENA = { job_id: ARENA_ID, kind: "task", state: "等待提权", pending: true, pid: null,
  finished: null, exit_code: null, started: 1792400000, args: { kind: "task", task: "classic-zone1" } };
const DONE_ARENA = Object.assign({}, RUNNING_ARENA, { pending: false, pid: 4321, finished: 1792400600,
  exit_code: 0, state: "已结束" });
const RUNNING_ROSTER = { job_id: ROSTER_ID, kind: "roster", state: "等待提权", pending: true, pid: null,
  finished: null, exit_code: null, started: 1792400100, args: { kind: "roster", code: CODE } };
const FAILED_ROSTER = Object.assign({}, RUNNING_ROSTER, { pending: false, pid: 4322, finished: 1792400700,
  exit_code: 1, state: "失败" });

// 第 4 张卡（新精灵检测与自动建模）的桩：默认全覆盖、dsh 可用、没有在跑的任务
const MODEL_SCAN_ID = "20261124-160000";
const MODEL_BUILD_ID = "20261124-161000";
function modelStatus(extra) {
  return Object.assign({
    auto_scan_enabled: true,
    dsh: { available: true, reason: null, script: "d.sh", bridge: "b.json" },
    running: null,
    jobs: [],
    kinds: { scan: "刷新官方资源并扫描新精灵建模缺口", build: "调用 dsh 自动生成待验证 JSON 插件并过门禁" },
    scan: {
      known: true,
      state: { known: true, version: "v-20261124", checked_at: "2026-11-24T15:00:00",
        total: 190, covered: 190, partial: 0, unmodeled: 0,
        auto_candidates: 0, manual_only: 0, added_races: [], offline_fallback: false },
      report: null,
      gaps: { auto_candidates: [], manual_only: [] },
    },
    last_build: null,
    reload: { version: 0, job_id: null, reloaded_at: null },
    notes: [],
    job_dir: "C:/合成/cache/model-jobs",
  }, extra || {});
}
function gapModel() {
  const auto = [
    { race_id: 7692, name: "幻月绽星·诺雅", quality: "SS", is_new: true,
      clauses: ["攻击1位精灵，造成200%攻击伤害", "出手后，获得50点气势"],
      entries: ["光影轮回之门"], hero_gaps: [{ skill_id: 307690, name: "新英雄技", desc: "出手后…" }] },
    { race_id: 7690, name: "果宝特攻·果宝战神", quality: "SS", is_new: true,
      clauses: ["某条未建模子句"], entries: [], hero_gaps: [] },
  ];
  const manual = [
    { race_id: 7692, name: "幻月绽星·诺雅", quality: "SS", is_new: true,
      reasons: ["元素技 507999 需要人工同步登记 inputs.ELEMENT_PLUGIN_SKILLS / ELEMENT_EMPOWERMENT_SKILLS"],
      element_gaps: [{ skill_id: 507999 }], psychic_gaps: [], almighty_gaps: [] },
  ];
  return modelStatus({
    scan: {
      known: true,
      state: { known: true, version: "v-20261124", checked_at: "2026-11-24T17:00:00",
        total: 192, covered: 189, partial: 1, unmodeled: 2,
        auto_candidates: 2, manual_only: 1, added_races: [7692, 7690], offline_fallback: false },
      report: null,
      gaps: { auto_candidates: auto, manual_only: manual },
    },
  });
}
function runningModel(kind, text) {
  return Object.assign(gapModel(), {
    running: { job_id: kind === "build" ? MODEL_BUILD_ID : MODEL_SCAN_ID, kind,
      state: "运行中", text },
  });
}

// 场景由测试自己摆：在跑的/已完成的任务与列表分开控制，避免依赖轮询次数
const scenario = {
  arena: { kinds: KINDS, tasks: TASKS, jobs: [], running: null },
  roster: { kinds: ROSTER_KINDS, jobs: [], running: null },
  model: modelStatus(),
  live: { phase: "watching", supported: true, auto_enabled: true, pid: 4242, window_title: "Air奥奇传说",
    roster_path: "C:/合成/output/roster.json", poll_seconds: 4.0, last_scan_at: "2026-12-10T11:52:10",
    last_sync_at: "2026-12-10T11:51:42", roster_generated_at: "2026-12-10T11:51:42",
    roster_count: 142, warehouse_pending_count: 3,
    session_stats: { scans: 12, frames: 5, writes: 2, updated: 8, added: 1 },
    last_summary: "本次更新 6 只、新增 1 只（背包 6 / 仓库 1），保留未变动 135 只", notes: [], error: null },
};
const calls = [];
globalThis.fetch = async (url, options) => {
  const target = String(url);
  calls.push({ url: target, options });
  let body;
  if (target.startsWith("/api/model/sync/log")) {
    body = { job_id: MODEL_BUILD_ID, lines: ["==== 自动建模 开始 ====", "模型行"] };
  } else if (target.startsWith("/api/model/scan/start")) {
    scenario.model = runningModel("scan", "正在扫描建模缺口…");
    body = { job_id: MODEL_SCAN_ID, kind: "scan", state: "启动中" };
  } else if (target.startsWith("/api/model/build/start")) {
    scenario.model = runningModel("build", "正在dsh 自动建模…");
    body = { job_id: MODEL_BUILD_ID, kind: "build", state: "启动中" };
  } else if (target.startsWith("/api/model/reload")) {
    scenario.model = Object.assign({}, scenario.model, { reload: { version: 3, job_id: "b9" } });
    body = { reload: { version: 3, job_id: "b9", reloaded_at: 1792400000 }, notes: [] };
  } else if (target.startsWith("/api/model/status")) {
    body = scenario.model;
  } else if (target.startsWith("/api/arena/jobs/log")) {
    body = { job_id: ARENA_ID, lines: ["==== 5 人试点 开始 ====", "守阵行"] };
  } else if (target.startsWith("/api/roster/live/scan")) {
    body = { ok: true, synced: true, reason: "scanned", state: scenario.live };
  } else if (target.startsWith("/api/roster/live/start")) {
    scenario.live = Object.assign({}, scenario.live, { phase: "watching" });
    body = scenario.live;
  } else if (target.startsWith("/api/roster/live/stop")) {
    scenario.live = Object.assign({}, scenario.live, { phase: "stopped" });
    body = scenario.live;
  } else if (target.startsWith("/api/roster/live")) {
    body = scenario.live;
  } else if (target.startsWith("/api/roster/jobs/log")) {
    body = { job_id: ROSTER_ID, lines: ["==== 更新背包与仓库灵初精灵 开始 ====", "背包行"] };
  } else if (target.startsWith("/api/arena/jobs/start")) {
    scenario.arena.running = RUNNING_ARENA;      // 后端会先写占位状态，所以立刻能在列表里看到它
    body = { job_id: ARENA_ID, state: "等待提权" };
  } else if (target.startsWith("/api/roster/jobs/start")) {
    scenario.roster.running = RUNNING_ROSTER;
    body = { job_id: ROSTER_ID, state: "等待提权" };
  } else if (target.startsWith("/api/arena/jobs")) {
    body = Object.assign({ job_dir: "C:/合成/capture/arena-jobs" }, scenario.arena);
  } else if (target.startsWith("/api/roster/jobs")) {
    body = Object.assign({ job_dir: "C:/合成/capture/roster-jobs" }, scenario.roster);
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

// ---------------------------------------------------------------- 页面
const page = await load("home.js");
const box = new FakeNode("div");
await page.render(box, new URLSearchParams(""));
const pageText = () => text(box);

check("标题是更新数据", pageText().includes("更新数据"));
check("有返回查看器链接", all(box).some((node) => node.tagName === "a" && node.attrs.href === "#/"));
check("两张工具卡都在（pktmon 兜底标题已更新）", pageText().includes("更新排行榜守阵")
  && pageText().includes("背包与仓库抓包更新（pktmon 管理员兜底，含 Excel 导出）"));
check("内存同步卡在最前且在跑", pageText().includes("背包与仓库内存自动同步（免管理员，推荐）")
  && pageText().includes("监听中") && pageText().includes("142 只"));
check("内存同步卡有扫一次与暂停按钮", buttons(box, "立即扫一次").length === 1 && buttons(box, "暂停同步").length === 1);
check("顶部说明提到 UAC 与同时只跑一个", pageText().includes("UAC") && pageText().includes("同一时间只能跑一个任务"));
check("守阵卡列出全部抓取种类", Object.keys(KINDS).every((key) => pageText().includes(KINDS[key])));
check("背包卡提醒要在控制台里操作", pageText().includes("控制台窗口")
  && pageText().includes("重新登录游戏") && pageText().includes("精灵仓库"));
check("背包卡提醒按回车", pageText().includes("按回车") && pageText().includes("并入已有导出"));
check("默认选中试点", all(box).some((node) => node.tagName === "input"
  && node.attrs.value === "pilot" && node.checked));
check("有任务下拉（7 个任务之一）", all(box).some((node) => node.tagName === "select"
  && all(node).some((item) => directText(item) === "经典·战区1（希望）")));
const taskBox = all(box).find((node) => node.tagName === "span" && directText(node).includes("名次"));
const onlyBox = all(box).find((node) => node.tagName === "span" && directText(node).includes("只扫"));
check("默认不显示任务/名次输入", taskBox.style.display === "none");
check("默认不显示只扫下拉", onlyBox.style.display === "none");
check("空任务时表格提示", pageText().includes("还没有更新任务"));
check("空任务时日志区给提示", pageText().includes("选一条任务看日志尾部"));
check("显示两个任务目录", pageText().includes("任务目录：C:/合成/capture/arena-jobs")
  && pageText().includes("C:/合成/capture/roster-jobs"), pageText().slice(0, 300));
// 桩按浏览器语义把非 Node 子节点转成文字：裸 null/undefined 会渲染成 "null"/"undefined"
check("页面文字里没有 null/undefined", !/null|undefined/.test(pageText()), pageText().slice(0, 300));
check("打开页面就开始轮询", timers.handles.length === 1 && timers.handles[0].ms === 3000);

// 切到「单个任务」：任务/名次出现、只扫仍然隐藏；再切「全量」：反过来
const pilotRadio = all(box).find((node) => node.tagName === "input"
  && node.attrs.value === "pilot" && node.checked);
pilotRadio.checked = false;
const taskRadio = all(box).find((node) => node.tagName === "input" && node.attrs.value === "task");
taskRadio.checked = true;
taskRadio.fire("change");
check("选单个任务后显示任务/名次", taskBox.style.display === "");
check("选单个任务后仍不显示只扫", onlyBox.style.display === "none");
const taskSelect = all(box).find((node) => node.tagName === "select"
  && all(node).some((item) => directText(item) === "经典·战区1（希望）"));
taskSelect.value = "classic-zone1";              // 浏览器里 select.value 默认是第一个选项

const startedBefore = calls.filter((item) => item.url.endsWith("/start")).length;
const arenaStart = buttons(box, "开始抓取")[0];
check("守阵卡有开始抓取按钮", Boolean(arenaStart));
arenaStart.fire("click");
await flush();
const arenaPosted = calls.filter((item) => item.url.startsWith("/api/arena/jobs/start"));
eq("守阵只发一次抓取请求", arenaPosted.length, startedBefore + 1);
eq("守阵请求体是选中的种类", JSON.parse(arenaPosted[0].options.body).kind, "task");
eq("守阵请求体带上任务 key", JSON.parse(arenaPosted[0].options.body).task, "classic-zone1");
check("启动后占位任务出现在页面与按钮上", pageText().includes(ARENA_ID)
  && buttons(box, "运行中").some((node) => directText(node).includes(ARENA_ID)));

// 背包更新：阵型代码格式不对 → 不发请求、给中文错误
const codeInput = all(box).find((node) => node.tagName === "input" && String(node.attrs.placeholder).includes("阵型代码"));
check("背包卡有阵型代码输入框", Boolean(codeInput));
const rosterStart = buttons(box, "开始更新")[0];
check("背包卡有开始更新按钮", Boolean(rosterStart));
const rosterPostedBefore = calls.filter((item) => item.url.startsWith("/api/roster/jobs/start")).length;
codeInput.value = "不是代码";
rosterStart.fire("click");
await flush();
eq("代码非法时不发请求", calls.filter((item) => item.url.startsWith("/api/roster/jobs/start")).length, rosterPostedBefore);
check("代码非法时给中文提示", pageText().includes("阵型代码应以 AQ 开头"));

codeInput.value = "  " + CODE + " ";
rosterStart.fire("click");
await flush();
const rosterPosted = calls.filter((item) => item.url.startsWith("/api/roster/jobs/start"));
eq("代码合法时发一次请求", rosterPosted.length, rosterPostedBefore + 1);
eq("背包请求体带 rtrim 后的代码", JSON.parse(rosterPosted[0].options.body).code, CODE);
eq("背包请求体的种类", JSON.parse(rosterPosted[0].options.body).kind, "roster");
check("背包启动后占位任务出现在页面与按钮上", pageText().includes(ROSTER_ID)
  && buttons(box, "运行中").some((node) => directText(node).includes(ROSTER_ID)));

// 轮询：两个都在跑 → 两个按钮都禁用，各自显示运行中的任务 id
scenario.arena.running = RUNNING_ARENA;
scenario.roster.running = RUNNING_ROSTER;
timers.handles[0].fn();
await flush();
check("守阵按钮显示运行中的任务", buttons(box, "运行中").some((node) => directText(node).includes(ARENA_ID)));
check("背包按钮显示运行中的任务", buttons(box, "运行中").some((node) => directText(node).includes(ROSTER_ID)));
check("运行中时守阵按钮禁用", buttons(box, "运行中")[0].disabled === true);
check("运行中时背包按钮禁用", buttons(box, "运行中")[1].disabled === true);
check("运行中显示任务摘要", pageText().includes("正在更新：") && pageText().includes("等待提权"));
check("运行中补一句 UAC/控制台提示", pageText().includes("还没弹出 UAC"));
check("运行中自动显示日志尾部", all(box).some((node) => node.tagName === "pre"
  && directText(node).includes("守阵行")));

// 轮询：都结束 → 两个卡片各给「更新完成，点此刷新数据」，表格里两种工具都有
scenario.arena.running = null;
scenario.arena.jobs = [DONE_ARENA];
scenario.roster.running = null;
scenario.roster.jobs = [FAILED_ROSTER];
timers.handles[0].fn();
await flush();
const settled = pageText();
check("守阵跑完提示刷新数据", settled.includes("更新完成") && settled.includes("点此刷新数据"));
check("背包失败时横幅写「更新失败」而不是「更新完成」",
  settled.includes("更新失败（退出码 1），") && settled.includes("点此刷新数据"));
check("守阵按钮恢复可用", buttons(box, "开始抓取")[0].disabled === false);
check("背包按钮恢复可用", buttons(box, "开始更新")[0].disabled === false);
check("最近任务表列出守阵任务", settled.includes(ARENA_ID) && settled.includes("已结束（退出码 0）"));
check("最近任务表列出背包任务", settled.includes(ROSTER_ID) && settled.includes("失败（退出码 1）"));
check("表里标明工具", settled.includes("守阵抓取") && settled.includes("背包更新"));
check("表里显示种类说明", settled.includes(KINDS.task) && settled.includes(ROSTER_KINDS.roster));
const rows = all(box).filter((node) => node.tagName === "tr");
eq("表头 + 两条任务", rows.length, 3);
check("两条任务按开始时间倒序（背包更晚）",
  text(rows[1]).includes(ROSTER_ID) && text(rows[2]).includes(ARENA_ID),
  text(rows[1]) + " | " + text(rows[2]));

// 点背包那一行：读的是 /api/roster/jobs/log，日志区换成它的内容
const rosterRow = rows.find((row) => text(row).includes(ROSTER_ID));
rosterRow.fire("click");
await flush();
check("点行后读对应工具的日志", calls.some((item) => item.url.startsWith("/api/roster/jobs/log?id=" + ROSTER_ID)));
check("日志区显示背包日志", all(box).some((node) => node.tagName === "pre"
  && directText(node).includes("背包行")));
check("选中行高亮", rosterRow.className === "arena-active");

// 连点两行：只认最后一次（旧响应不许覆盖新日志，与 sim/hero.js 的既有做法一致）
const arenaRow = rows.find((row) => text(row).includes(ARENA_ID));
arenaRow.fire("click");
rosterRow.fire("click");
await flush();
check("连点两行只显示最后一次的日志",
  all(box).some((node) => node.tagName === "pre" && directText(node).includes("背包行"))
  && !all(box).some((node) => node.tagName === "pre" && directText(node).includes("守阵行")));

// ---------------------------------------------------------------- 第 4 张卡：新精灵检测与自动建模
check("第 4 张卡：新精灵检测与自动建模", pageText().includes("新精灵检测与自动建模"));
check("模型卡：资源版本与上次扫描", pageText().includes("资源版本：v-20261124")
  && pageText().includes("上次扫描：2026-11-24T15:00:00"));
check("模型卡：覆盖数与可自动/人工计数", pageText().includes("已覆盖 190/190")
  && pageText().includes("可一键自动建模 0 只　需人工跟进 0 只"), pageText().slice(-600));
check("模型卡：热重载版本 v0", pageText().includes("热重载版本：v0"));
check("模型卡：dsh 桥接可用", pageText().includes("dsh 桥接：可用"));
check("模型卡有扫描/建模/热重载三个按钮", buttons(box, "立即扫描新精灵").length === 1
  && buttons(box, "一键自动建模").length === 1 && buttons(box, "热重载插件").length === 1);
check("全覆盖时建模按钮禁用", buttons(box, "一键自动建模")[0].disabled === true);
check("全覆盖时建模按钮 title 说明原因",
  String(buttons(box, "一键自动建模")[0].attrs.title).includes("全部已覆盖"));
check("全覆盖时说明没有未建模技能", pageText().includes("没有未建模技能：全部已覆盖"));
check("模型卡有「启用智能体团队协作」复选框",
  all(box).some((node) => node.tagName === "label"
    && directText(node).includes("启用智能体团队协作")));

// 切到「有缺口」：明细（NEW 标 / raceId / 中文摘要）出现，建模按钮启用
scenario.model = gapModel();
timers.handles[0].fn();
await flush();
const gapText = pageText();
check("有缺口时列出两张清单", gapText.includes("缺口明细：可一键 2 只、需人工 1 只"));
check("可一键清单标出 NEW", all(box).some((node) => node.tagName === "span" && directText(node) === "NEW"));
check("缺口行带 raceId 与名称", gapText.includes("#7692 幻月绽星·诺雅"));
check("缺口行带自动摘要", gapText.includes("缺词条：光影轮回之门")
  && gapText.includes("缺英雄技 307690"));
check("人工项带中文原因", gapText.includes("元素技需人工登记"));
check("有缺口时建模按钮启用", buttons(box, "一键自动建模")[0].disabled === false);

// 点「一键自动建模」：默认不带 agent_team；运行中按钮变「建模中…」
buttons(box, "一键自动建模")[0].fire("click");
await flush();
const buildPosted = calls.filter((item) => item.url.startsWith("/api/model/build/start"));
eq("点建模只发一次请求", buildPosted.length, 1);
eq("建模默认不启用智能体团队", JSON.parse(buildPosted[0].options.body), {});
check("建模启动后页面显示任务 id", pageText().includes(MODEL_BUILD_ID));
check("运行中建模按钮变「建模中…」并禁用", buttons(box, "建模中…")[0].disabled === true);
check("运行中扫描按钮禁用", buttons(box, "立即扫描新精灵")[0].disabled === true);
check("运行中显示当前阶段", pageText().includes("正在dsh 自动建模"));
check("运行中自动显示模型日志", all(box).some((node) => node.tagName === "pre"
  && directText(node).includes("模型行")));

// 勾选「启用智能体团队协作」再建模：请求体带 agent_team
scenario.model = gapModel();
timers.handles[0].fn();
await flush();
const teamLabel = all(box).find((node) => node.tagName === "label"
  && directText(node).includes("启用智能体团队协作"));
const teamCheck = all(teamLabel).find((node) => node.tagName === "input");
check("团队协作复选框存在", Boolean(teamCheck));
teamCheck.checked = true;
buttons(box, "一键自动建模")[0].fire("click");
await flush();
const teamPosted = calls.filter((item) => item.url.startsWith("/api/model/build/start"));
eq("勾选后建模请求带 agent_team",
  JSON.parse(teamPosted[teamPosted.length - 1].options.body).agent_team, true);

// 点「立即扫描新精灵」：请求体带 force:true；扫描中按钮变「扫描中…」
scenario.model = gapModel();
timers.handles[0].fn();
await flush();
buttons(box, "立即扫描新精灵")[0].fire("click");
await flush();
const scanPosted = calls.filter((item) => item.url.startsWith("/api/model/scan/start"));
eq("点扫描只发一次请求", scanPosted.length, 1);
eq("扫描请求体带 force", JSON.parse(scanPosted[0].options.body), { force: true });
check("扫描启动后显示扫描任务", pageText().includes(MODEL_SCAN_ID) && pageText().includes("扫描中…"));

// 点「热重载插件」：调接口并显示已重载版本号
scenario.model = gapModel();
timers.handles[0].fn();
await flush();
buttons(box, "热重载插件")[0].fire("click");
await flush();
check("点热重载调接口", calls.some((item) => item.url.startsWith("/api/model/reload")));
check("热重载后显示已重载版本号", pageText().includes("已热重载插件，当前版本 v3"));
check("热重载后摘要显示 v3", pageText().includes("热重载版本：v3"));

// 最近建模任务列表：点一行读它的日志
scenario.model = Object.assign(gapModel(), {
  jobs: [
    { job_id: MODEL_BUILD_ID, kind: "build", state: "已结束", exit_code: 0,
      started: 1792402000, text: "已结束" },
    { job_id: "20261124-150000", kind: "scan", state: "失败", exit_code: 5,
      started: 1792401000, text: "失败：官方资源不可用" },
  ],
});
timers.handles[0].fn();
await flush();
check("列出最近建模任务", pageText().includes("最近建模任务（点一行看日志）"));
const modelRows = all(box).filter((node) => String(node.className || "").includes("model-job-row"));
eq("最近建模任务列出两条", modelRows.length, 2);
modelRows[0].fire("click");
await flush();
check("点建模任务行读它的日志",
  calls.some((item) => item.url.startsWith("/api/model/sync/log?id=" + MODEL_BUILD_ID)));
check("模型卡整段渲染没有 null/undefined", !/null|undefined/.test(pageText()));

// 离开页面（hashchange）→ 停轮询
fireWindow("hashchange");
eq("离开页面后清除定时器", timers.cleared >= 1, true);
check("清掉的是那个定时器", timers.handles[0].cleared === true);
check("离开页面后摘掉监听", (winHandlers["hashchange"] || []).length === 0);

// 首次 refresh 还没回来就切走：不能再起轮询（过期视图不许继续拉接口）
scenario.arena.running = null;
scenario.roster.running = null;
const raceBox = new FakeNode("div");
const rendering = page.render(raceBox, new URLSearchParams(""));
fireWindow("hashchange");                 // render 还在等赠两个接口，这时用户切走了
await rendering;
eq("切走后不再新增定时器", timers.handles.length, 1);
check("切走后页面已停止（监听也摘了）", (winHandlers["hashchange"] || []).length === 0);

// 内存同步按钮：点「立即扫一次」发 POST /scan 并就地回显；点「暂停同步」切到已暂停文案
const liveScanPostedBefore = calls.filter((item) => item.url.startsWith("/api/roster/live/scan")).length;
buttons(box, "立即扫一次")[0].fire("click");
await flush();
eq("点立即扫一次只发一次请求", calls.filter((item) => item.url.startsWith("/api/roster/live/scan")).length, liveScanPostedBefore + 1);
check("扫一次后就地回显已刷新", pageText().includes("已刷新") && pageText().includes("本次更新 6 只"));
buttons(box, "暂停同步")[0].fire("click");
await flush();
check("暂停后按钮变开启且状态已暂停", buttons(box, "开启自动同步").length === 1 && pageText().includes("已暂停"));
buttons(box, "开启自动同步")[0].fire("click");
await flush();
check("开启后回到监听中", pageText().includes("监听中") && buttons(box, "暂停同步").length === 1);
// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);
