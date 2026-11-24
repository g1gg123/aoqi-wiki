#!/usr/bin/env node
// 新精灵检测与自动建模的前端自检（web/js/model-sync.js）。
//
// 覆盖：gapCounts（含「未知保留 null」与 state/report 互补）、gapRows（两类中文摘要与 NEW 标）、
// canStartBuild（运行中/无 dsh/未扫描/无缺口/可建模）、bannerState（运行中/热重载/缺口/零噪音）、
// buildSummaryText（完成/回滚/门禁/DSH 会话）、banner 渲染、mountModelBanner 的首次拉取、
// 3 秒轮询、结束即停、onReload 只触发一次、dispose 与 hashchange 清理。
// 全部 DOM / window / 定时器都是桩：**不联网、不读真实数据、零真实定时器**。
//   node web/js/model-sync.selftest.mjs      退出码 0 = 全部通过
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

// ---------------------------------------------------------------- 最小 DOM / window 桩
let htmlWrites = 0;              // 产品代码若走 DOM 字符串注入，这里会涨（断言必须为 0）
class StubNode {}
class StubElement extends StubNode {
  constructor(tag) {
    super();
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.parentNode = null;
    this.className = "";
    this.style = { cssText: "" };
    this._attributes = {};
    this._listeners = {};
  }
  get textContent() { return this.childNodes.map((c) => (c instanceof StubNode ? c.textContent : String(c))).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  set innerHTML(v) { htmlWrites += 1; }
  append(...children) {
    for (const child of children) {
      const node = child instanceof StubNode ? child : String(child);
      if (node instanceof StubNode) node.parentNode = this;
      this.childNodes.push(node);
    }
  }
  replaceChildren(...children) {
    for (const child of this.childNodes) if (child instanceof StubNode) child.parentNode = null;
    this.childNodes = [];
    this.append(...children);
  }
  addEventListener(type, handler) { (this._listeners[type] = this._listeners[type] || []).push(handler); }
  removeEventListener(type, handler) {
    this._listeners[type] = (this._listeners[type] || []).filter((fn) => fn !== handler);
  }
  setAttribute(key, value) {
    this._attributes[key] = String(value);
    if (key === "class") this.className = String(value);
  }
  getAttribute(key) { return key in this._attributes ? this._attributes[key] : null; }
}

globalThis.Node = StubNode;
globalThis.document = { createElement: (tag) => new StubElement(tag) };

const windowListeners = {};
globalThis.window = {
  addEventListener(type, fn) { (windowListeners[type] = windowListeners[type] || []).push(fn); },
  removeEventListener(type, fn) {
    windowListeners[type] = (windowListeners[type] || []).filter((item) => item !== fn);
  },
};
const fireWindow = (type) => { for (const fn of (windowListeners[type] || []).slice()) fn({}); };

// 假定时器：只记账，不真跑（自检要求「零真实定时器」）
const timers = { handles: [], cleared: 0 };
const setIntervalStub = (fn, ms) => {
  const handle = { fn, ms, cleared: false };
  timers.handles.push(handle);
  return handle;
};
const clearIntervalStub = (handle) => {
  timers.cleared += 1;
  if (handle) handle.cleared = true;
};

const load = (name) => import(pathToFileURL(path.join(here, name)).href);
const sync = await load("model-sync.js");

// ---------------------------------------------------------------- 断言脚手架
const results = [];
const check = (name, ok, extra) => results.push({ name, ok: !!ok, why: ok ? "" : String(extra === undefined ? "" : extra) });
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual) + " 期望 " + JSON.stringify(expected));
const contains = (name, text, needle) => check(name, String(text || "").includes(needle),
  "「" + text + "」里没有「" + needle + "」");
const tick = () => new Promise((resolve) => setTimeout(resolve, 0));
const flush = async (rounds) => { for (let i = 0; i < (rounds || 6); i += 1) await tick(); };

// ---------------------------------------------------------------- 夹具
function stateOf(extra) {
  return Object.assign({
    auto_scan_enabled: true,
    dsh: { available: true, reason: null, script: "d.sh", bridge: "b.json" },
    running: null,
    jobs: [],
    kinds: { scan: "扫描", build: "建模" },
    scan: {
      known: true,
      state: { known: true, version: "v1", checked_at: "2026-11-24T16:00:00",
        total: 190, covered: 190, partial: 0, unmodeled: 0,
        auto_candidates: 0, manual_only: 0, added_races: [], offline_fallback: false },
      report: null,
      gaps: { auto_candidates: [], manual_only: [] },
    },
    last_build: null,
    reload: { version: 0, job_id: null, reloaded_at: null },
    notes: [],
  }, extra || {});
}

function gapStatus() {
  const auto = [
    { race_id: 7692, name: "幻月绽星·诺雅", quality: "SS", is_new: true,
      clauses: ["攻击1位精灵，造成200%攻击伤害", "出手后，获得50点气势"],
      entries: ["光影轮回之门"],
      hero_gaps: [{ skill_id: 307690, name: "新英雄技", desc: "出手后…" }] },
    { race_id: 7690, name: "果宝特攻·果宝战神", quality: "SS", is_new: true,
      clauses: ["某条未建模子句"], entries: [], hero_gaps: [] },
  ];
  const manual = [
    { race_id: 7692, name: "幻月绽星·诺雅", quality: "SS", is_new: true,
      reasons: ["元素技 507999 需要人工同步登记 inputs.ELEMENT_PLUGIN_SKILLS / ELEMENT_EMPOWERMENT_SKILLS"],
      element_gaps: [{ skill_id: 507999 }], psychic_gaps: [], almighty_gaps: [] },
    { race_id: 7688, name: "万圣奇境·卡拉", quality: "S", is_new: true,
      reasons: ["通灵技「亡魂」解析不了"], element_gaps: [], psychic_gaps: ["亡魂"], almighty_gaps: [] },
  ];
  return stateOf({
    scan: {
      known: true,
      state: { known: true, version: "v2", checked_at: "2026-11-24T17:00:00",
        total: 192, covered: 189, partial: 1, unmodeled: 2,
        auto_candidates: 2, manual_only: 2, added_races: [7692, 7690, 7688],
        offline_fallback: true },
      report: null,
      gaps: { auto_candidates: auto, manual_only: manual },
    },
  });
}

// ---------------------------------------------------------------- gapCounts
{
  const none = sync.gapCounts({});
  eq("gapCounts：完全没有扫描数据时 known=false", none.known, false);
  eq("gapCounts：未知数字一律 null（不伪造 0）",
    [none.total, none.covered, none.partial, none.unmodeled, none.autoCount, none.manualCount,
      none.addedCount], [null, null, null, null, null, null, null]);
  eq("gapCounts：未知的版本/时间/离线标记也是 null",
    [none.version, none.checkedAt, none.offlineFallback], [null, null, null]);
}
{
  const filled = sync.gapCounts(stateOf());
  eq("gapCounts：全覆盖时数字照实给", [filled.total, filled.covered, filled.autoCount], [190, 190, 0]);
  eq("gapCounts：版本与扫描时间取自 scan.state", [filled.version, filled.checkedAt],
    ["v1", "2026-11-24T16:00:00"]);
  eq("gapCounts：离线标记是布尔值", filled.offlineFallback, false);
  eq("gapCounts：known 跟随 scan.known", filled.known, true);
}
{
  // state 只有一部分（模拟旧 scan-state），其余从上次报告补；不伪造 0
  const mixed = sync.gapCounts({
    scan: {
      known: true,
      state: { total: 10, checked_at: "t-state", version: "v9" },
      report: { covered: 8, auto_candidates: 3, manual_only: 1, added_races: [7001, 7002],
        offline_fallback: true, checked_at: "t-report", version: "v8" },
    },
  });
  eq("gapCounts：state 缺的键从 report 补", [mixed.total, mixed.covered, mixed.autoCount, mixed.manualCount],
    [10, 8, 3, 1]);
  eq("gapCounts：state 没有的字段仍为 null（partial/unmodeled）", [mixed.partial, mixed.unmodeled], [null, null]);
  eq("gapCounts：addedCount 是新增 race 的条数", mixed.addedCount, 2);
  eq("gapCounts：state 优先于 report（版本/时间）", [mixed.version, mixed.checkedAt], ["v9", "t-state"]);
  eq("gapCounts：state 没有离线标记时用 report 的", mixed.offlineFallback, true);
}
{
  const reportOnly = sync.gapCounts({ scan: { known: true, state: null,
    report: { total: 5, covered: 4, auto_candidates: 1, manual_only: 0, added_races: [7003] } } });
  eq("gapCounts：只有 report 时也能读", [reportOnly.known, reportOnly.total, reportOnly.autoCount], [true, 5, 1]);
}

// ---------------------------------------------------------------- gapRows
{
  const rows = sync.gapRows(gapStatus());
  eq("gapRows：两条可自动 + 两条人工 = 4 行", rows.length, 4);
  const first = rows[0];
  eq("gapRows：自动行字段", [first.raceId, first.name, first.quality, first.isNew, first.kind],
    [7692, "幻月绽星·诺雅", "SS", true, "auto"]);
  contains("gapRows：自动摘要带未建模子句条数", first.summary, "未建模子句 2 条");
  contains("gapRows：自动摘要带缺词条", first.summary, "缺词条：光影轮回之门");
  contains("gapRows：自动摘要带缺英雄技", first.summary, "缺英雄技 307690");
  eq("gapRows：自动行的明细是子句原文", first.details.length, 2);
  const manual = rows[2];
  eq("gapRows：人工行字段", [manual.raceId, manual.kind, manual.isNew], [7692, "manual", true]);
  contains("gapRows：人工摘要带元素技", manual.summary, "元素技需人工登记");
  contains("gapRows：人工明细是后端给的原因", manual.details[0], "元素技 507999");
  contains("gapRows：通灵技缺口也有中文摘要", rows[3].summary, "通灵技需人工补规则");
  eq("gapRows：没有 gaps 明细时返回空数组", sync.gapRows(stateOf()), []);
  eq("gapRows：status 完全为空也安全", sync.gapRows(null), []);
}
{
  const rows = sync.gapRows({ scan: { gaps: {
    auto_candidates: [{ race_id: 1, name: "", quality: "", is_new: false, clauses: [], entries: [] }],
    manual_only: [{ race_id: 2, name: "", quality: "", reasons: [], element_gaps: [], psychic_gaps: [], almighty_gaps: [] }],
  } } });
  eq("gapRows：raceId 缺失时名称退回 #raceId", rows[0].name, "#1");
  eq("gapRows：品质缺失时显示破折号", rows[0].quality, "—");
  eq("gapRows：没有子句/词条/英雄技时有兜底摘要", rows[0].summary, "有未建模技能");
  eq("gapRows：人工行没有分类时兜底摘要", rows[1].summary, "需要人工处理");
}

// ---------------------------------------------------------------- canStartBuild
{
  const ok = sync.canStartBuild(gapStatus());
  eq("canStartBuild：有可自动缺口 + dsh 可用 → 允许", ok, { ok: true, reason: null });
  const running = sync.canStartBuild(stateOf({ running: { job_id: "20261124-1", state: "运行中" } }));
  eq("canStartBuild：有任务在跑 → 禁用", running.ok, false);
  contains("canStartBuild：禁用原因带任务 id", running.reason, "20261124-1");
  const starting = sync.canStartBuild(stateOf({ running: { job_id: "j2", state: "启动中" } }));
  eq("canStartBuild：启动中同样算在跑", starting.ok, false);
  const noDsh = sync.canStartBuild(stateOf({ dsh: { available: false, reason: "找不到 dsh 派发脚本" } }));
  eq("canStartBuild：dsh 不可用 → 禁用", noDsh.ok, false);
  contains("canStartBuild：禁用原因用后端给的中文", noDsh.reason, "找不到 dsh 派发脚本");
  const noDshNoReason = sync.canStartBuild(stateOf({ dsh: {} }));
  contains("canStartBuild：后端没给原因也有兜底", noDshNoReason.reason, "本机没有可用的 dsh");
  const unscanned = sync.canStartBuild({ dsh: { available: true }, scan: { known: false } });
  eq("canStartBuild：还没扫描 → 禁用", unscanned.ok, false);
  contains("canStartBuild：提示先扫描", unscanned.reason, "立即扫描新精灵");
  const covered = sync.canStartBuild(stateOf());
  eq("canStartBuild：全覆盖 → 禁用", covered.ok, false);
  contains("canStartBuild：全覆盖的原因", covered.reason, "全部已覆盖");
  const manualOnly = sync.gapCounts(gapStatus());
  const onlyManual = stateOf({
    scan: {
      known: true,
      state: Object.assign({}, manualOnly, { auto_candidates: 0, manual_only: 2 }),
      gaps: { auto_candidates: [], manual_only: gapStatus().scan.gaps.manual_only },
    },
  });
  const manual = sync.canStartBuild(onlyManual);
  eq("canStartBuild：只有人工项 → 禁用", manual.ok, false);
  contains("canStartBuild：说明剩下的要人工处理", manual.reason, "需要人工处理");
}

// ---------------------------------------------------------------- bannerState
{
  eq("bannerState：全覆盖且无任务 → null（零噪音）", sync.bannerState(stateOf(), 0), null);
  const busy = sync.bannerState(stateOf({ running: { job_id: "j1", state: "运行中",
    text: "正在扫描建模缺口…" } }), 0);
  eq("bannerState：运行中 tone=info", busy.tone, "info");
  contains("bannerState：运行中文案用后端 text", busy.text, "正在扫描建模缺口…");
  eq("bannerState：运行中给 #/data 链接", [busy.linkHref, busy.linkText], ["#/data", "查看进度"]);
  eq("bannerState：运行中 reloaded=false", busy.reloaded, false);
  const starting = sync.bannerState(stateOf({ running: { job_id: "j2", state: "启动中" } }), 0);
  contains("bannerState：启动中也有文案", starting.text, "正在启动自动建模任务");
  const warn = sync.bannerState(gapStatus(), 0);
  eq("bannerState：有缺口 tone=warn", warn.tone, "warn");
  contains("bannerState：缺口只数按 raceId 去重（7692/7690/7688 三只）", warn.text, "发现 3 只精灵存在未建模技能");
  contains("bannerState：缺口文案带可自动只数", warn.text, "（其中 2 只可一键自动建模）");
  eq("bannerState：缺口链接去更新数据页", [warn.linkHref, warn.linkText], ["#/data", "去更新数据页处理"]);
  const newManualBanner = sync.bannerState({ scan: { known: true,
    state: { auto_candidates: 0, manual_only: 1 },
    gaps: { auto_candidates: [], manual_only: [{ race_id: 7688, name: "卡拉", is_new: true, reasons: ["x"] }] } } }, 0);
  contains("bannerState：新增精灵只有人工项时提示需要人工处理", newManualBanner.text, "发现 1 只新增精灵存在未建模技能（需要人工处理）");
  const oldManualBanner = sync.bannerState({ scan: { known: true,
    state: { auto_candidates: 0, manual_only: 14 },
    gaps: { auto_candidates: [], manual_only: [{ race_id: 7648, name: "弥娅", is_new: false, reasons: ["元素技"] }] } } }, 0);
  eq("bannerState：仅历史遗留人工项（非新增、无可自动）→ null 零噪音", oldManualBanner, null);
}
{
  const built = stateOf({
    last_build: { exit_code: 0, changed: true, added_files: ["plugins/spirits/SS/7692-a.json"],
      modified_files: [], dsh_session_id: "s-1",
      gates: { scope: true, static: true, pytest: true, coverage: true } },
    reload: { version: 1, job_id: "b1", reloaded_at: 1000 },
  });
  const hot = sync.bannerState(built, 0);
  eq("bannerState：reload 版本增加 + 上次 build 成功 → tone=ok", hot.tone, "ok");
  contains("bannerState：热重载文案说已热加载（待验证）", hot.text, "已热加载进模拟器（待验证）");
  eq("bannerState：热重载 reloaded=true", hot.reloaded, true);
  eq("bannerState：版本没变就不再提示热重载", sync.bannerState(built, 1), null);
  const failedBuild = stateOf({
    last_build: { exit_code: 6, changed: false, added_files: [], modified_files: [],
      error: "回归测试失败" },
    reload: { version: 2, job_id: "b2", reloaded_at: 2000 },
  });
  eq("bannerState：上次 build 失败 → 不报「已热加载」", sync.bannerState(failedBuild, 1), null);
  const noChange = stateOf({ last_build: { exit_code: 0, changed: false, added_files: [], modified_files: [] },
    reload: { version: 3, job_id: "b3" } });
  eq("bannerState：上次 build 没变更 → 不报「已热加载」", sync.bannerState(noChange, 2), null);
  eq("bannerState：第一次看（无上一拍版本）不报热重载（全域已覆盖 → null）",
    sync.bannerState(built, null), null);
}

// ---------------------------------------------------------------- buildSummaryText
{
  eq("buildSummaryText：没有任务返回 null", sync.buildSummaryText(null), null);
  const ok = sync.buildSummaryText({ exit_code: 0, added_files: ["a.json", "b.json"], modified_files: ["c.json"],
    dsh_session_id: "s-9", gates: { scope: true, static: true, pytest: true, coverage: false } });
  contains("buildSummaryText：完成文案", ok, "建模完成");
  contains("buildSummaryText：新增/修改文件数", ok, "新增 2 个、修改 1 个「待验证」插件");
  contains("buildSummaryText：门禁结果", ok, "门禁 写面通过、静态通过、回归通过、覆盖率未通过");
  contains("buildSummaryText：DSH 会话 ID", ok, "DSH 会话 s-9");
  const empty = sync.buildSummaryText({ exit_code: 0, added_files: [], modified_files: [] });
  contains("buildSummaryText：没有文件变更时如实说", empty, "没有新增或修改");
  const rollback = sync.buildSummaryText({ exit_code: 6, error: "回归测试失败" });
  contains("buildSummaryText：失败文案带回滚原因（门禁 6）", rollback, "门禁校验不通过（已回滚）");
  contains("buildSummaryText：失败文案带后端原因", rollback, "回归测试失败");
  const scope = sync.buildSummaryText({ exit_code: 3 });
  contains("buildSummaryText：写面越界（退出码 3）", scope, "写面越界（已回滚）");
  const unknown = sync.buildSummaryText({ exit_code: 9 });
  contains("buildSummaryText：未知退出码照样说清", unknown, "退出码 9");
  const noCode = sync.buildSummaryText({});
  contains("buildSummaryText：没有退出码时说状态未知", noCode, "状态未知");
}

// ---------------------------------------------------------------- banner 渲染
{
  const root = new StubElement("div");
  const node = sync.banner(root, { tone: "info", text: "正在 dsh 自动建模…", linkHref: "#/data", linkText: "查看进度" });
  contains("banner：同步中类名 is-busy", node.className, "is-busy");
  contains("banner：文案原样输出", node.textContent, "正在 dsh 自动建模…");
  eq("banner：给了 root 就换掉子节点", root.childNodes.length, 1);
  check("banner：换进 root 的就是返回的节点", root.childNodes[0] === node);
  const link = node.childNodes.find((child) => child instanceof StubNode && child.tagName === "A");
  check("banner：链接指向 #/data", link && link.getAttribute("href") === "#/data");
  const warnNode = sync.banner(null, { tone: "warn", text: "有缺口" });
  contains("banner：警告类名 is-warn", warnNode.className, "is-warn");
  const okNode = sync.banner(null, { tone: "ok", text: "已热加载" });
  contains("banner：完成类名 is-done", okNode.className, "is-done");
  const errNode = sync.banner(null, { tone: "err", text: "失败" });
  contains("banner：错误类名 is-error", errNode.className, "is-error");
  eq("banner：没有内容时返回 null", sync.banner(null, null), null);
  eq("banner：没有内容时清空 root", sync.banner(root, null), null);
  eq("banner：清空后 root 没有子节点", root.childNodes.length, 0);
  eq("banner：渲染全程没有写 DOM 字符串", htmlWrites, 0);
}

// ---------------------------------------------------------------- mountModelBanner
async function mountCase() {
  const scenario = { status: stateOf() };
  const calls = { status: 0 };
  const apiStub = {
    modelStatus: async () => { calls.status += 1; return scenario.status; },
  };
  const box = new StubElement("div");
  const reloads = [];
  const handle = sync.mountModelBanner(box, {
    api: apiStub,
    setInterval: setIntervalStub,
    clearInterval: clearIntervalStub,
    onReload: (status) => reloads.push(status.reload.version),
  });
  return { scenario, calls, apiStub, box, reloads, handle };
}

{
  timers.handles.length = 0;
  timers.cleared = 0;
  const ctx = await mountCase();
  await ctx.handle.ready;
  eq("mountModelBanner：首次拉一次 status", ctx.calls.status, 1);
  eq("mountModelBanner：全覆盖时不渲染任何东西（不占位置）", ctx.box.childNodes.length, 0);
  eq("mountModelBanner：没有在跑的任务就不起轮询", timers.handles.length, 0);
  eq("mountModelBanner：polling() 如实反映", ctx.handle.polling(), false);
  ctx.handle.dispose();
  eq("mountModelBanner：dispose 后摘掉 hashchange 监听", (windowListeners["hashchange"] || []).length, 0);
}
{
  // 运行中：渲染 info 行并起 3 秒轮询；任务结束后清掉定时器
  timers.handles.length = 0;
  timers.cleared = 0;
  const ctx = await mountCase();
  ctx.scenario.status = stateOf({ running: { job_id: "j1", state: "运行中", text: "正在 dsh 自动建模…" } });
  await ctx.handle.refresh();
  contains("mountModelBanner：运行中渲染提示条", ctx.box.textContent, "正在 dsh 自动建模…");
  eq("mountModelBanner：运行中起一个 3 秒定时器", [timers.handles.length, timers.handles[0].ms], [1, 3000]);
  eq("mountModelBanner：polling() 为真", ctx.handle.polling(), true);
  // 定时器每拍再拉一次；任务结束 → 停轮询
  ctx.scenario.status = stateOf();
  timers.handles[0].fn();
  await flush();
  eq("mountModelBanner：轮询会再拉 status", ctx.calls.status, 3);
  check("mountModelBanner：任务结束后清掉定时器", timers.handles[0].cleared);
  eq("mountModelBanner：结束后 polling() 为假", ctx.handle.polling(), false);
  eq("mountModelBanner：结束后提示条清空", ctx.box.childNodes.length, 0);
  ctx.handle.dispose();
}
{
  // 热重载：版本从 1 → 2 触发一次 onReload；同一版本不重复
  timers.handles.length = 0;
  const ctx = await mountCase();
  await ctx.handle.ready;                       // 基线版本 0
  ctx.scenario.status = stateOf({ reload: { version: 1, job_id: "b1" },
    last_build: { exit_code: 0, changed: true, added_files: ["a.json"], modified_files: [] } });
  await ctx.handle.refresh();
  eq("mountModelBanner：版本增大触发一次 onReload", ctx.reloads, [1]);
  contains("mountModelBanner：热重载后提示「已热加载」", ctx.box.textContent, "已热加载进模拟器（待验证）");
  await ctx.handle.refresh();
  eq("mountModelBanner：同一版本号不重复触发 onReload", ctx.reloads, [1]);
  ctx.scenario.status = stateOf({ reload: { version: 2, job_id: "b2" },
    last_build: { exit_code: 0, changed: true, added_files: ["b.json"], modified_files: [] } });
  await ctx.handle.refresh();
  eq("mountModelBanner：下一次重载再触发一次", ctx.reloads, [1, 2]);
  eq("mountModelBanner：渲染里没有裸 null", /null|undefined/.test(ctx.box.textContent), false);
  ctx.handle.dispose();
}
{
  // 有缺口 → warn 行；请求失败 → 灰字，不抛
  timers.handles.length = 0;
  const ctx = await mountCase();
  ctx.scenario.status = gapStatus();
  await ctx.handle.refresh();
  contains("mountModelBanner：有缺口渲染警告", ctx.box.textContent, "发现 3 只精灵存在未建模技能");
  contains("mountModelBanner：警告类名 is-warn", ctx.box.childNodes[0].className, "is-warn");
  eq("mountModelBanner：渲染里没有裸 null", /null|undefined/.test(ctx.box.textContent), false);
  ctx.handle.dispose();

  const broken = sync.mountModelBanner(new StubElement("div"), {
    api: { modelStatus: async () => { throw new Error("连不上"); } },
    setInterval: setIntervalStub, clearInterval: clearIntervalStub,
  });
  await broken.ready;
  eq("mountModelBanner：接口失败时不更新 lastStatus（不抛错）", broken.status(), null);
  eq("mountModelBanner：失败不起轮询", broken.polling(), false);
  broken.dispose();
  const brokenBox = new StubElement("div");
  const broken2 = sync.mountModelBanner(brokenBox, {
    api: { modelStatus: async () => { throw new Error("连不上"); } },
    setInterval: setIntervalStub, clearInterval: clearIntervalStub,
  });
  await broken2.ready;
  contains("mountModelBanner：失败时提示「模拟页照常可用」", brokenBox.textContent, "模拟页照常可用");
  broken2.dispose();
}
{
  // hashchange → 自动 dispose（页面切换清理定时器）
  timers.handles.length = 0;
  timers.cleared = 0;
  const ctx = await mountCase();
  ctx.scenario.status = stateOf({ running: { job_id: "j3", state: "启动中" } });
  await ctx.handle.refresh();
  eq("mountModelBanner：注册了一个 hashchange 监听", (windowListeners["hashchange"] || []).length, 1);
  fireWindow("hashchange");
  eq("mountModelBanner：切页面后摘掉监听", (windowListeners["hashchange"] || []).length, 0);
  check("mountModelBanner：切页面后清掉定时器", timers.handles[0].cleared);
  eq("mountModelBanner：切页面后 polling() 为假", ctx.handle.polling(), false);
  const before = ctx.calls.status;
  timers.handles[0].fn();                       // 即使有人误调旧拍也不会再请求
  await flush();
  eq("mountModelBanner：dispose 后的旧拍不再请求接口", ctx.calls.status, before);
}
{
  // poll:false（自检/特殊页面）：只拉一次，不起定时器
  timers.handles.length = 0;
  const box = new StubElement("div");
  const handle = sync.mountModelBanner(box, {
    api: { modelStatus: async () => stateOf({ running: { job_id: "j4", state: "运行中" } }) },
    setInterval: setIntervalStub, clearInterval: clearIntervalStub, poll: false,
  });
  await handle.ready;
  eq("mountModelBanner：poll=false 不起定时器", timers.handles.length, 0);
  contains("mountModelBanner：poll=false 仍渲染提示条", box.textContent, "正在扫描建模缺口");
  handle.dispose();
}

// ---------------------------------------------------------------- 收尾
const failed = results.filter((item) => !item.ok);
for (const item of failed) console.error("失败：" + item.name + (item.why ? "　" + item.why : ""));
console.log("新精灵检测与自动建模前端自检：通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
