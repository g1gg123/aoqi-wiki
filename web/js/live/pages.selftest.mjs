// 实时对手页（#/live）的运行期自检（Node + 最小 DOM 桩 + fetch 桩，不连网络、不读真实数据）：
//   node web/js/live/pages.selftest.mjs
// 驱动真实模块 web/js/live/home.js 的 render：状态卡与开始/停止监听、1 秒轮询与离开页面停、
// 对手列表与自动选中 latest（手动选中后不打断）、九宫格/布阵信息/阵型代码与复制、
// 官方配置懒加载与 503 提示、载入试用模拟器敌方、下载对手 JSON、页面文字里没有 null。
// 只断言接线与渲染结果，不测样式。退出码 0 = 全部通过。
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
    this.textContentValue = null;
  }
  // 与浏览器一致：textContent 赋值会替换全部子节点
  get textContent() {
    if (this.textContentValue !== null) return this.textContentValue;
    return (this.children || []).filter((c) => !(c instanceof FakeNode)).join("");
  }
  set textContent(value) {
    this.textContentValue = value === "" || value === null || value === undefined ? "" : String(value);
    this.children = this.textContentValue === "" ? [] : [this.textContentValue];
  }
  setAttribute(key, value) {
    this.attrs[key] = value;
    if (key === "value") this.value = value;
    if (key === "checked") this.checked = true;
  }
  addEventListener(type, fn) { (this.handlers[type] = this.handlers[type] || []).push(fn); }
  removeEventListener(type, fn) {
    this.handlers[type] = (this.handlers[type] || []).filter((item) => item !== fn);
  }
  append(...nodes) { this.children.push(...nodes.map(asChild)); }
  replaceChildren(...nodes) { this.textContentValue = null; this.children = nodes.map(asChild); }
  querySelector() { return null; }
  fire(type, event) { for (const fn of (this.handlers[type] || []).slice()) fn(event || {}); }
}

globalThis.Node = FakeNode;
globalThis.document = { createElement: (tag) => new FakeNode(tag) };

// setTimeout 换成可手动驱动的桩；flush 用真的 setTimeout（先存下来）
const realSetTimeout = globalThis.setTimeout;
const timers = { handles: [], cleared: 0, next: 1 };
globalThis.setTimeout = (fn, ms) => {
  const handle = { id: timers.next, fn, ms, cleared: false };
  timers.next += 1;
  timers.handles.push(handle);
  return handle;
};
globalThis.clearTimeout = (handle) => { if (handle) { handle.cleared = true; timers.cleared += 1; } };

const winHandlers = {};
globalThis.window = {
  addEventListener(type, fn) { (winHandlers[type] = winHandlers[type] || []).push(fn); },
  removeEventListener(type, fn) { winHandlers[type] = (winHandlers[type] || []).filter((item) => item !== fn); },
};
const fireWindow = (type) => { for (const fn of (winHandlers[type] || []).slice()) fn({}); };
globalThis.location = { hash: "#/live" };
// 复制按钮走 navigator.clipboard；自检里只记下复制内容（Node 的 navigator 是只读 getter）
const clipboard = { text: null, fail: false };
Object.defineProperty(globalThis, "navigator", { configurable: true, writable: true,
  value: { clipboard: { writeText: async (text) => {
    if (clipboard.fail) throw new Error("不允许写剪贴板");
    clipboard.text = text;
  } } } });
// Blob 下载：Node 里有 URL.createObjectURL，缺了就补一个假的
if (typeof URL.createObjectURL !== "function") URL.createObjectURL = () => "blob:live-selftest";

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
const rowsOf = (root) => all(root).filter((node) => node.tagName === "tr");
const tick = () => new Promise((resolve) => realSetTimeout(resolve, 0));
const flush = async (rounds) => { for (let index = 0; index < (rounds || 10); index += 1) await tick(); };

// ---------------------------------------------------------------- 桩数据
const TIME = 1792400000;
const SNAP_A = { key: "k1", cmd: "16_24_F", mode: "arena", uid: 101, name: "甲", found_at: TIME,
  power: 409707, formation: { ps: [{ p: 0, r: 6984 }], sc: {} }, names: { "6984": "雷" },
  code: "AQrawALEGEND", base_applied: false };
const SNAP_B = { key: "k2", cmd: "16_6_11", mode: "paiwei", uid: 102, name: "乙", found_at: TIME + 120,
  power: 500000, formation: { ps: [{ p: 0, r: 7577 }, { p: 4, r: 7578 }], sc: {} },
  names: { "7577": "乙一号", "7578": "乙二号" }, code: "AQrawBLEGEND", base_applied: false };
const SNAP_C = { key: "k3", cmd: "16_24_F", mode: "arena", uid: 103, name: "丙", found_at: TIME + 300,
  power: 520000, formation: { ps: [{ p: 0, r: 6984 }], sc: {} }, names: { "6984": "雷" },
  code: "AQrawCLEGEND", base_applied: false };

const STATE_STOPPED = { running: false, phase: "stopped", pid: null, title: "", started_at: null,
  last_frame_at: null, stats: { scans: 0, frames: 0, regions: 0, bytes: 0, denied: 0 }, commands: {},
  snapshots: [], latest: null, notes: ["只读采集：不会点击游戏、不会发送上行包"], error: null };
const STATE_RUNNING = { running: true, phase: "watching", pid: 4242, title: "My奥奇传说Pro  Ver3.4.1",
  started_at: TIME, last_frame_at: TIME + 70,
  stats: { scans: 12, frames: 34, regions: 2, bytes: 2048, denied: 1 },
  commands: { "16_24_F": 1, "16_6_11": 1 }, snapshots: [SNAP_A, SNAP_B], latest: "k2",
  notes: ["只读采集：没有发送上行包"], error: null };
const STATE_LATEST_C = Object.assign({}, STATE_RUNNING, {
  snapshots: [SNAP_A, SNAP_B, SNAP_C], latest: "k3", last_frame_at: TIME + 310 });

const PET_A = { slot: 0, instance_id: 21, race_id: 6984, name: "雷", base_race_id: 6984, level: 120,
  power: 30000, contract: false, companion_to: null };
const PET_B = { slot: 0, instance_id: 31, race_id: 7577, name: "乙一号", base_race_id: 7577, level: 120,
  power: 40000, contract: false, companion_to: null };

function detailPayload(snap, pet, extra) {
  return {
    snapshot: snap,
    message: { uid: snap.uid, name: snap.name, cf: { ps: [{ p: 0, r: pet.race_id }] }, cl: [{ i: 1 }, { i: 2 }] },
    detail: { uid: snap.uid, name: snap.name, speed: 1200, power: snap.power,
      formation: snap.formation, names: snap.names, code: snap.code, base_applied: false,
      extra: extra || { affix: 3, hero_skill: 306363, psychic_skill: null, element_skill_id: null, tsd: "" },
      pets: [pet], warnings: [] },
  };
}

const DETAILS = {
  k1: detailPayload(SNAP_A, PET_A, { affix: 3, hero_skill: 306363, psychic_skill: null, element_skill_id: null, tsd: "" }),
  k2: detailPayload(SNAP_B, PET_B),
  k3: detailPayload(SNAP_C, PET_A),
};
const CONFIGS = {
  k1: { available: true, affix: { id: 3, desc: "双防 +10%" }, hero_skill: { id: 306363, name: "英雄技甲", desc: "说明甲" },
    psychic_skill: null, transform_skills: [], warnings: [], unknown: {}, code_base: "AQbaseALEGEND",
    base_applied: true, pets: {} },
  k2: { available: true, affix: { id: 6, desc: "命中率+20%" },
    hero_skill: { id: 306363, name: "英雄技甲", desc: "说明甲" },
    psychic_skill: { id: 306364, name: "通灵技乙", desc: "说明乙" },
    transform_skills: [], warnings: [], unknown: { affix: "官方表里没有这一档" },
    code_base: "AQbaseBLEGEND", base_applied: true,
    pets: { 31: { role: "主精灵", name: "乙皮肤", base_name: "乙本体", is_skin: true, custom_name: "小乙",
      element_name: "神火", jobs: "利爪", carry_kind: null,
      panel: { "生命": 1000000, "速度": 1200, "超物攻": 250000, "超魔攻": 0, "超物防": 100000, "超魔防": 100000,
        "暴击率": 0.2, "防暴率": 0.1, "命中率": 1, "闪避率": 0, "破击率": 0, "格挡率": 0,
        "强化之力": 0, "抵抗之力": 0, "起始气势": 50 },
      equipment: null, skills: null, unknown: {} } } },
};

// ---------------------------------------------------------------- fetch 桩
const calls = [];
const scenario = { state: STATE_RUNNING, statePending: false, configError: "", configPending: false,
  detailError: "" };
const gates = { releaseState: null, releaseConfig: null };
globalThis.fetch = async (url, options) => {
  const target = String(url);
  calls.push({ url: target, options });
  const ok = (body) => ({ ok: true, status: 200, json: async () => body });
  const fail = (status, error) => ({ ok: false, status, json: async () => ({ error }) });
  if (target.startsWith("/api/live/state")) {
    if (scenario.statePending) {
      return new Promise((resolve) => { gates.releaseState = () => resolve(ok(scenario.state)); });
    }
    return ok(scenario.state);
  }
  if (target.startsWith("/api/live/start")) {
    scenario.state = Object.assign({}, STATE_RUNNING, { phase: "starting", pid: null, title: "",
      started_at: TIME, snapshots: [], latest: null });
    return ok(scenario.state);
  }
  if (target.startsWith("/api/live/stop")) {
    scenario.state = Object.assign({}, STATE_STOPPED, { notes: ["已停止监听"] });
    return ok(scenario.state);
  }
  if (target.startsWith("/api/live/detail")) {
    if (scenario.detailError) return fail(500, scenario.detailError);
    const key = new URL("http://x" + target).searchParams.get("key");
    return ok(DETAILS[key]);
  }
  if (target.startsWith("/api/live/config")) {
    if (scenario.configError) return fail(503, scenario.configError);
    const key = new URL("http://x" + target).searchParams.get("key");
    if (scenario.configPending) {
      return new Promise((resolve) => { gates.releaseConfig = () => resolve(ok(CONFIGS[key])); });
    }
    return ok(CONFIGS[key]);
  }
  throw new Error("自检没有准备这个接口：" + target);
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
const countCalls = (prefix) => calls.filter((item) => item.url.startsWith(prefix)).length;

// ---------------------------------------------------------------- 页面：运行中
const page = await load("home.js");
const store = await load("../sim/store.js");
const box = new FakeNode("div");
await page.render(box, new URLSearchParams(""));
await flush();
const pageText = () => text(box);

check("标题是实时对手", pageText().includes("实时对手"));
check("有返回查看器链接", all(box).some((node) => node.tagName === "a" && node.attrs.href === "#/"));
check("说明本页只读", pageText().includes("只读") && pageText().includes("不发送上行包"));
check("状态卡显示正在监听", pageText().includes("正在监听"));
check("状态卡显示进程 pid", pageText().includes("pid 4242"));
check("状态卡显示窗口标题", pageText().includes("My奥奇传说Pro"));
check("状态卡显示帧数", pageText().includes("帧数") && pageText().includes("34"));
check("状态卡显示最后一条时间", pageText().includes("最后一条"));
check("状态卡显示命令中文名", pageText().includes("竞技场对手阵容") && pageText().includes("排位匹配成功"));
check("状态卡显示 notes", pageText().includes("只读采集：没有发送上行包"));
check("运行中开始按钮禁用", buttons(box, "开始监听")[0].disabled === true);
check("运行中停止按钮可用", buttons(box, "停止监听")[0].disabled === false);
check("提示告诉用户去竞技场/排位", pageText().includes("竞技场") && pageText().includes("排位赛"));
// 口径：竞技场要点「查看守阵」才有，排位是匹配成功推送——状态卡在监听期间一直显示，不能承诺「一进就有」
check("状态卡提示竞技场要点「查看守阵」", pageText().includes("竞技场需要点开对手的「查看守阵」"));
check("状态卡提示排位匹配成功后才出现", pageText().includes("排位赛在匹配成功后自动出现"));
check("状态卡提示只算开始监听之后的消息", pageText().includes("只统计开始监听之后"));

const listRoot = all(box).find((node) => node.className === "arena-list");
const listRows = rowsOf(listRoot).slice(1);
eq("对手列表两条", listRows.length, 2);
check("新到在前：乙在上", text(listRows[0]).includes("乙"), text(listRows[0]));
check("列表带命令中文名", pageText().includes("排位匹配成功"));
check("列表带场景中文名", pageText().includes("排位赛"));
check("列表带 UID", text(listRows[0]).includes("102"), text(listRows[0]));

eq("自动选中 latest 并取详情", countCalls("/api/live/detail"), 1);
check("详情请求的是最新那条（k2）", calls.some((item) => item.url.startsWith("/api/live/detail?key=k2")));
check("详情显示玩家名", pageText().includes("乙"));
check("详情说明命令与场景", pageText().includes("命令：") && pageText().includes("排位匹配成功"));
check("九宫格显示对手精灵名", pageText().includes("乙一号") && pageText().includes("乙二号"));
check("九宫格空格写 —", all(box).some((node) => node.className === "arena-cell empty"));
check("布阵信息有阵型加成（只有编号）", pageText().includes("阵型加成") && pageText().includes("3 档"));
check("布阵信息有英雄技编号", pageText().includes("英雄技") && pageText().includes("306363"));
check("加载官方配置前提示只有技能号", pageText().includes("只显示技能号"));
check("阵型代码显示原样代码", pageText().includes("AQrawBLEGEND"));
check("阵型代码带复制按钮", buttons(box, "复制阵型代码").length === 1);
check("有载入试用模拟器敌方按钮", buttons(box, "载入试用模拟器敌方").length === 1);
check("有下载对手 JSON 链接", all(box).some((node) => node.tagName === "a"
  && directText(node).includes("下载对手 JSON")
  && String(node.attrs.download || "").startsWith("live-paiwei-乙-")));
check("页面文字里没有 null/undefined", !/null|undefined/.test(pageText()), pageText().slice(0, 300));
check("运行中每 1 秒轮询", timers.handles.length === 1 && timers.handles[0].ms === 1000,
  timers.handles.length ? timers.handles[0].ms : "没有定时器");

// 复制阵型代码（记录原样代码）
const copyBtn = buttons(box, "复制阵型代码")[0];
copyBtn.fire("click");
await flush();
check("复制的是记录原样代码", clipboard.text === "AQrawBLEGEND", clipboard.text);

// 复制失败给中文提示（不抛错）
clipboard.fail = true;
copyBtn.fire("click");
await flush();
check("复制失败时按钮写中文原因", directText(copyBtn).includes("复制失败"), directText(copyBtn));
clipboard.fail = false;

// ---------------------------------------------------------------- 官方配置懒加载
const configBtn = buttons(box, "加载官方配置")[0];
check("配置按钮默认可用", configBtn.disabled === false);
configBtn.fire("click");
await flush();
check("点按钮才请求配置", countCalls("/api/live/config") === 1
  && calls.some((item) => item.url.startsWith("/api/live/config?key=k2")), countCalls("/api/live/config"));
check("配置回来显示本体代码", pageText().includes("AQbaseBLEGEND"));
check("配置回来两条代码（原样 + 本体）", buttons(box, "复制阵型代码").length === 1
  && buttons(box, "复制本体代码").length === 1);
check("配置回来有技能名", pageText().includes("英雄技甲") && pageText().includes("通灵技乙"));
check("配置回来阵型加成用官方文字", pageText().includes("命中率+20%"));
check("配置回来显示逐只配置表头", pageText().includes("属性/职业") && pageText().includes("身份"));
check("配置回来显示本体名与昵称", pageText().includes("乙本体（昵称 小乙）"));
check("配置回来显示属性与职业", pageText().includes("神火") && pageText().includes("利爪"));
check("配置回来显示面板表", pageText().includes("面板") && pageText().includes("1,000,000"));
check("配置的未知字段照实列出", pageText().includes("官方表里没有这一档"));
buttons(box, "复制本体代码")[0].fire("click");
await flush();
check("复制本体代码拿到的是 code_base", clipboard.text === "AQbaseBLEGEND", clipboard.text);

// ---------------------------------------------------------------- 官方资源不可用（503）
scenario.configError = "官方资源加载失败（需要能访问官方资源或已有缓存）";
const copied = buttons(box, "加载官方配置")[0];
copied.fire("click");
await flush();
check("503 时给中文提示", pageText().includes("官方资源不可用") && pageText().includes("只显示编号"));
check("503 时仍显示编号", pageText().includes("306363"));
check("503 后按钮恢复可用", buttons(box, "加载官方配置")[0].disabled === false);
scenario.configError = "";

// ---------------------------------------------------------------- 手动点选：新快照不打断
const rowA = rowsOf(all(box).find((node) => node.className === "arena-list"))
  .find((row) => text(row).includes("甲"));
rowA.fire("click");
await flush();
check("点选后请求该条详情", calls.some((item) => item.url.startsWith("/api/live/detail?key=k1")));
check("点选后详情换成甲", pageText().includes("甲") && pageText().includes("AQrawALEGEND"));
const activeRow = rowsOf(all(box).find((node) => node.className === "arena-list"))
  .find((row) => text(row).includes("甲"));
check("点选后选中行高亮", activeRow.className === "arena-active", activeRow.className);

// 新快照到达（latest 变成 k3）：列表多一条，但不打断已手动选中的 k1
scenario.state = STATE_LATEST_C;
const detailBefore = countCalls("/api/live/detail");
await timers.handles[timers.handles.length - 1].fn();
await flush();
const newRows = rowsOf(box).filter((row) => text(row).includes("丙"));
eq("新快照出现在列表里", newRows.length, 1);
eq("新快照不打断手动选中（不再取详情）", countCalls("/api/live/detail"), detailBefore);
check("详情仍是甲", pageText().includes("AQrawALEGEND"));

// 没有选中时（用户从没点过）会自动跟最新：重开页面即自动选 k3
const autoBox = new FakeNode("div");
await page.render(autoBox, new URLSearchParams(""));
await flush();
check("重开页面自动选最新（k3）", calls.some((item) => item.url.startsWith("/api/live/detail?key=k3")));
check("自动选中后详情是丙", text(autoBox).includes("AQrawCLEGEND"));

// `#/live?key=k1` 可以直选某一条（不被 latest 抢走）
const keyBox = new FakeNode("div");
await page.render(keyBox, new URLSearchParams("key=k1"));
await flush();
check("?key= 直选指定快照", text(keyBox).includes("AQrawALEGEND"));

// ---------------------------------------------------------------- 载入试用模拟器敌方
scenario.state = STATE_RUNNING;
const simBox = new FakeNode("div");
await page.render(simBox, new URLSearchParams(""));
await flush();
buttons(simBox, "载入试用模拟器敌方")[0].fire("click");
const right = store.getState().right;
eq("右阵带上原始对手消息", right.pvp.message, DETAILS.k2.message);
eq("右阵带上名称表", right.pvp.names, SNAP_B.names);
eq("右阵 pvp 标签写实时对手", right.pvp.label, { player: "乙", scene: "实时对手" });
eq("右阵阵型（站位）与详情一致", right.formation.ps, SNAP_B.formation.ps);
eq("右阵阵型（技能段）与详情一致", right.formation.sc, SNAP_B.formation.sc);
eq("右阵加成取自详情 extra", right.affix, 3);
eq("跳转试用模拟器", globalThis.location.hash, "#/sim");
check("右阵不带 pvp.code", !("code" in right.pvp));

// ---------------------------------------------------------------- 停止 / 开始监听
const stopBtn = buttons(simBox, "停止监听")[0];
stopBtn.fire("click");
await flush();
check("停止监听发了 POST", calls.some((item) => item.url === "/api/live/stop"
  && item.options && item.options.method === "POST"));
eq("停止后 POST 请求体是空对象", JSON.parse(calls.filter((item) => item.url === "/api/live/stop").pop().options.body), {});
check("停止后状态卡显示未监听", text(simBox).includes("未监听"));
check("停止后开始按钮可用", buttons(simBox, "开始监听")[0].disabled === false);
check("停止后按 3 秒放慢轮询", timers.handles[timers.handles.length - 1].ms === 3000,
  timers.handles[timers.handles.length - 1].ms);

const titleInput = all(simBox).find((node) => node.tagName === "input" && node.attrs.type === "text");
check("状态卡有窗口标题输入框", Boolean(titleInput));
const placeholder = String(titleInput.attrs.placeholder || "");
check("标题输入框提示可留空自动识别 Air/My",
  placeholder.includes("自动识别") && placeholder.includes("Air/My"), placeholder);
titleInput.value = "  My奥奇传说Pro  ";
buttons(simBox, "开始监听")[0].fire("click");
await flush();
const startCalls = calls.filter((item) => item.url === "/api/live/start");
check("开始监听发了 POST", startCalls.length === 1);
eq("开始监听请求体带窗口标题", JSON.parse(startCalls[0].options.body), { title: "My奥奇传说Pro" });
check("开始后状态卡显示正在开始", text(simBox).includes("正在开始"));
check("开始后回到 1 秒轮询", timers.handles[timers.handles.length - 1].ms === 1000);

// ---------------------------------------------------------------- 客户端快捷下拉框
const clientSelect = all(simBox).find((node) => node.tagName === "select");
check("状态卡有客户端快捷下拉框", Boolean(clientSelect));
const optionText = (node) => directText(node);
eq("下拉框三个选项（留空自动识别 / Air / My）",
  (clientSelect.children || []).filter((node) => node instanceof FakeNode).map(optionText),
  ["自动识别（My/Air）", "Air奥奇传说", "My奥奇传说Pro"]);
eq("下拉框的值与显示一一对应",
  (clientSelect.children || []).filter((node) => node instanceof FakeNode).map((node) => node.value),
  ["", "Air奥奇传说", "My奥奇传说Pro"]);
check("运行中快捷下拉框也禁用", clientSelect.disabled === true);

const startCount = () => calls.filter((item) => item.url === "/api/live/start").length;
buttons(simBox, "停止监听")[0].fire("click");
await flush();
check("停止后快捷下拉框恢复可用", clientSelect.disabled === false);

// 选 Air奥奇传说 → 点开始监听：发出的 POST 体带该标题
clientSelect.value = "Air奥奇传说";
clientSelect.fire("change");
eq("下拉框选择同步写入标题输入框", titleInput.value, "Air奥奇传说");
const beforeAir = startCount();
buttons(simBox, "开始监听")[0].fire("click");
await flush();
eq("快捷下拉框选 Air 后点开始只发一次 POST", startCount(), beforeAir + 1);
eq("快捷下拉框选 Air 后发出的请求体",
  JSON.parse(calls.filter((item) => item.url === "/api/live/start").pop().options.body),
  { title: "Air奥奇传说" });
check("选 Air 开始后下拉框禁用", clientSelect.disabled === true);

// 选回空串（自动识别）→ 点开始监听：发出的 POST 体是空对象
buttons(simBox, "停止监听")[0].fire("click");
await flush();
clientSelect.value = "";
clientSelect.fire("change");
eq("下拉框选自动识别时标题输入框被清空", titleInput.value, "");
const beforeAuto = startCount();
buttons(simBox, "开始监听")[0].fire("click");
await flush();
eq("快捷下拉框选自动识别后点开始只发一次 POST", startCount(), beforeAuto + 1);
eq("快捷下拉框选自动识别后发出的请求体",
  JSON.parse(calls.filter((item) => item.url === "/api/live/start").pop().options.body), {});

// ---------------------------------------------------------------- 上一拍没回来就跳过
const handlesBefore = timers.handles.length;
const requestsBefore = countCalls("/api/live/state");
scenario.statePending = true;
const slowHandle = timers.handles[timers.handles.length - 1];
const firstPoll = slowHandle.fn();
const skipped = slowHandle.fn();               // 上一拍还没回来：这一拍跳过
await skipped;
eq("上一拍没回来时不叠请求", countCalls("/api/live/state"), requestsBefore + 1);
gates.releaseState();
await firstPoll;
await flush();
scenario.statePending = false;

// ---------------------------------------------------------------- 详情接口失败
scenario.detailError = "快照已经过期";
scenario.state = STATE_RUNNING;
const failBox = new FakeNode("div");
await page.render(failBox, new URLSearchParams(""));
await flush();
check("详情失败时给中文错误", text(failBox).includes("快照已经过期"));
scenario.detailError = "";

// ---------------------------------------------------------------- 未开始时也有空状态指引
scenario.state = STATE_STOPPED;
const emptyBox = new FakeNode("div");
await page.render(emptyBox, new URLSearchParams(""));
await flush();
check("空状态说明竞技场怎么触发", text(emptyBox).includes("点开对手"));
check("空状态说明竞技场要点「查看守阵」", text(emptyBox).includes("查看守阵"));
check("空状态说明竞技场不会主动下发", text(emptyBox).includes("不会主动下发"));
check("空状态说明排位匹配后推送", text(emptyBox).includes("匹配成功") && text(emptyBox).includes("推送"));
check("空状态说明只算开始监听之后", text(emptyBox).includes("开始监听之后"));
check("空状态说明本页只读", text(emptyBox).includes("不点击游戏"));
check("空状态文字里没有 null", !/null|undefined/.test(text(emptyBox)), text(emptyBox).slice(0, 200));

// ---------------------------------------------------------------- 离开页面停轮询
const clearedBefore = timers.cleared;
fireWindow("hashchange");
check("离开页面清掉了定时器", timers.cleared === clearedBefore + 1, timers.cleared);
check("清掉的是当前那个定时器", timers.handles[timers.handles.length - 1].cleared === true);
check("离开页面摘掉 hashchange 监听", (winHandlers["hashchange"] || []).length === 0);

// 首次 refresh 还没回来就切走：不能再起轮询
scenario.state = STATE_STOPPED;
const beforeRace = timers.handles.length;
scenario.statePending = true;
const raceBox = new FakeNode("div");
const rendering = page.render(raceBox, new URLSearchParams(""));
fireWindow("hashchange");
gates.releaseState();
await rendering;
await flush();
scenario.statePending = false;
eq("切走后不再新增定时器", timers.handles.length, beforeRace);
check("切走后页面已停止（监听也摘了）", (winHandlers["hashchange"] || []).length === 0);

// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);

