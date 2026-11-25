// PVP 基准导出页的运行期自检（Node + 最小 DOM 桩 + fetch 桩，不连网络、不读真实数据）：
//   node web/js/pvp-export/pages.selftest.mjs
// 驱动真实模块 web/js/pvp-export/home.js 的 render：说明与状态、四块功能区、记录表格与详情/补录、
// capture 守阵搜索与关联、同步预演/正式、2 秒轮询与离开页面停、XSS 文本不变成元素。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

// ---------------------------------------------------------------- DOM 桩
class FakeNode {
  constructor(tag) {
    this.tagName = String(tag).toUpperCase();
    this.children = [];
    this.attrs = {};
    this.handlers = {};
    this.value = "";
    this.checked = false;
    this.disabled = false;
    this.className = "";
    this.style = { cssText: "" };
    this.parentNode = null;
  }
  get textContent() {
    return this.children.map((c) => (c instanceof FakeNode ? c.textContent : String(c))).join("");
  }
  set textContent(value) { this.children = [String(value)]; }
  append(...nodes) {
    for (const node of nodes) {
      const child = node instanceof FakeNode ? node : String(node);
      if (child instanceof FakeNode) child.parentNode = this;
      this.children.push(child);
    }
  }
  replaceChildren(...nodes) { this.children = []; this.append(...nodes); }
  setAttribute(key, value) {
    this.attrs[key] = String(value);
    if (key === "value") this.value = String(value);
    if (key === "checked") this.checked = true;
    if (key === "class") this.className = String(value);
  }
  getAttribute(key) { return key in this.attrs ? this.attrs[key] : null; }
  addEventListener(type, handler) { (this.handlers[type] = this.handlers[type] || []).push(handler); }
  removeEventListener(type, handler) {
    this.handlers[type] = (this.handlers[type] || []).filter((item) => item !== handler);
  }
  fire(type, extra) {
    for (const handler of (this.handlers[type] || []).slice()) {
      handler(Object.assign({ type, preventDefault() {} }, extra || {}));
    }
  }
  querySelector() { return null; }
}

const created = [];
globalThis.Node = FakeNode;
globalThis.document = {
  createElement(tag) { const node = new FakeNode(tag); created.push(node); return node; },
  getElementById(id) {
    return created.find((node) => node.getAttribute("id") === id) || null;
  },
};

const windowHandlers = {};
globalThis.window = {
  addEventListener(type, handler) { (windowHandlers[type] = windowHandlers[type] || []).push(handler); },
  removeEventListener(type, handler) {
    windowHandlers[type] = (windowHandlers[type] || []).filter((item) => item !== handler);
  },
};
const fireWindow = (type) => {
  for (const handler of (windowHandlers[type] || []).slice()) handler({});
};

// setTimeout/clearTimeout 桩：页面轮询就是靠它，自检里手动「跑一拍」
const timers = { queue: [], cleared: 0, scheduled: 0 };
globalThis.setTimeout = (fn, ms) => {
  const handle = { fn, ms, cancelled: false };
  timers.queue.push(handle);
  timers.scheduled += 1;
  return handle;
};
globalThis.clearTimeout = (handle) => {
  timers.cleared += 1;
  if (handle) handle.cancelled = true;
};
const pendingTimers = () => timers.queue.filter((handle) => !handle.cancelled).length;
const runNextTimer = async () => {
  while (timers.queue.length) {
    const handle = timers.queue.shift();
    if (handle.cancelled) continue;
    await handle.fn();
    return true;
  }
  return false;
};

// ---------------------------------------------------------------- 断言
const results = [];
function check(name, ok, extra) {
  results.push({ name, ok: !!ok, extra });
  console.log((ok ? "通过 " : "失败 ") + name + (ok || !extra ? "" : "：" + extra));
}
const EVIL = '<img src=x onerror="alert(1)">';
const flush = async (rounds) => {
  for (let index = 0; index < (rounds || 8); index += 1) {
    await new Promise((resolve) => setImmediate(resolve));
  }
};
const all = (node, out) => {
  const list = out || [];
  if (!(node instanceof FakeNode)) return list;
  list.push(node);
  for (const child of node.children) all(child, list);
  return list;
};
const textOf = (node) => all(node).map((item) => item.textContent).join("\n");
const buttons = (root, label) => all(root)
  .filter((node) => node.tagName === "BUTTON" && node.textContent.includes(label));
const byPlaceholder = (root, placeholder) => all(root)
  .find((node) => node.getAttribute("placeholder") === placeholder) || null;
const byTag = (root, tag) => all(root).filter((node) => node.tagName === tag);
const selectOptions = (root) => (root ? all(root).filter((node) => node.tagName === "OPTION") : []);
const selectByLabel = (root, label) => {
  const labelNode = all(root).find((node) => node.tagName === "LABEL"
    && node.textContent.includes(label));
  if (!labelNode) return null;
  return all(labelNode).find((node) => node.tagName === "SELECT") || null;
};

// ---------------------------------------------------------------- 桩数据
function statusPayload(overrides) {
  return Object.assign({
    benchmark_dir: "C:/repo/data/pvp_benchmarks",
    calibration_dir: "C:/repo/data/pvp_calibration",
    capture_dir: "C:/repo/capture",
    roster_path: "C:/repo/output/roster.json",
    index_path: "C:/repo/data/pvp_benchmarks/index.json",
    summary: {
      total: 7, by_scene: { arena: 3, legend: 1, rank: 2, unknown: 1 },
      by_scene_labels: {}, calibration_ready: 4, calibration_blocked: 3,
      missing: { defender: 2, attacker_formation_code: 3, scene: 1 }, missing_labels: {},
      by_source: { live: 1 }, by_scene_confidence: { command: 1 },
      exists: true, index_present: true, index_stale: false, recent: [], warnings: [],
    },
    live: {
      running: false, started_at: null, stopped_at: null, pid: null, window_title: null,
      poll: null, scene: "auto", code: null, auto_sync_calibration: false,
      defender_cache_count: 0, pending_battles_count: 0, exported_count: 0,
      duplicate_count: 0, rounds: 0, last_scan_at: null, last_error: null, recent_events: [],
    },
    watch: {
      running: false, started_at: null, stopped_at: null, watch_dir: null, poll: null,
      scene: "auto", code: null, auto_sync_calibration: false, processed_count: 0,
      exported_count: 0, duplicate_count: 0, ready_count: 0, failed_count: 0, rounds: 0,
      last_scan_at: null, last_error: null, recent_events: [],
    },
    viewer_live_running: true,
    viewer_live: { available: true, running: true },
    notices: [
      "只读内存扫描：只用 PROCESS_VM_READ 读游戏下行帧，游戏一个字节都不会被改。",
      "只存本机：战报与守阵只落在本机 data/pvp_benchmarks/，不入库、不外发。",
      "4 条回顾命令 16_6_25 / 16_24_H / 16_6_12 / 16_6_29 目前没有实机样本。",
      "已知限制：defender.json 的 records 键在 JSON 里必然是字符串。",
    ],
    limits: { max_upload_bytes: 33554432, records_limit_default: 200 },
    generated_at: "2026-11-25T20:00:00+08:00",
  }, overrides || {});
}

const RECORDS = {
  total: 1,
  filters: { scene: "all", ready: "all", q: "", limit: 200 },
  records: [{
    record_key: "bi_1", battle_id: 9001, created_at: "2026-11-25T20:00:00+08:00",
    updated_at: "2026-11-25T20:00:00+08:00", update_count: 0, scene: "arena",
    scene_label: "经典竞技场", scene_source: "command", winner: 0, winner_label: "我方胜",
    opponent: { uid: null, name: EVIL, player_name: EVIL, matched: false },
    opponent_name: EVIL, player_name: "我",
    defender: { matched: false, uid: null, name: "", source: null, defense_buff: null, records: 0 },
    attacker_formation_code: null, attacker_formation_code_present: false,
    calibration_ready: false, missing_fields: ["defender", "attacker_formation_code"],
    missing_labels: [], missing_notes: [], source_kind: "live", command: "16_24_E",
    protocol_verified: false, tags: [], notes: [], calibration_sync: null,
  }],
};

function detailPayload() {
  return {
    record_key: "bi_1",
    record: {
      record_key: "bi_1", battle_id: 9001, scene: "arena", scene_source: "command",
      winner: 0, actual_winner: 0, created_at: "2026-11-25T20:00:00+08:00",
      updated_at: "2026-11-25T20:00:00+08:00", update_count: 0,
      source_info: { kind: "live", command: "16_24_E", protocol_verified: false },
      attacker_formation_code: null, calibration_ready: false,
      missing_fields: ["defender", "attacker_formation_code"],
      missing_notes: ["对手守阵（没抓到 16_24_F / 16_6_2）：守阵池里没有玩家"],
      notes: [], tags: ["air-pvp-export"], calibration_sync: null,
    },
    defender: null,
    defender_summary: null,
    attacker_summary: {
      team_id: 0, player_name: "我", fighter_count: 1,
      fighters: [{ name: EVIL, race_id: 7631, slot: 0, hp: 1000, max_hp: 1200 }],
    },
    battle_summary: {
      available: true, path: "battle-inspection.json", size_bytes: 1048576, rounds: 3,
      round_count: 3, player_rounds: 2, actions: 53, fighters: 1,
      action_counts: { skill: 53 }, protocol_status: "client_mapped_unverified",
      command: "16_24_E", reported_winner: 0, judgment_dimensions: null,
      unknown_report_units: [], warnings: [],
      units: [{ fighter_id: 1001, race_id: 7631, name: EVIL, team_id: 0, player_name: "我",
        slot: 0, hp: 1000, max_hp: 1200, vigour: 100 }],
      unit_total: 1,
      action_preview: [{ index: 1, kind: "skill", team_id: 0, fighter_id: 1001,
        player_name: "我", skill_id: 107631, round: 1, player_round: 1, targets: 1 }],
      action_preview_total: 53,
      note: "只提炼计数、参战单位与行动概览；完整文件用 ?include_inspection=1 取回。",
    },
    record_dir: "C:/repo/data/pvp_benchmarks/battles/bi_1",
    links: { viewer_replay: null, note: "查看器没有直接打开 battle-inspection.json 的重放路由。" },
  };
}

const CAPTURE = {
  capture_dir: "C:/repo/capture", q: "", limit: 30, total: 1, shown: 1, warnings: [],
  items: [{ uid: 200429530, name: "对手甲", scene: "经典竞技场", task: "classic-zone1",
    task_name: "经典·战区1（希望）", kind: "arena", power: 400000, pet_count: 8, rank: 1 }],
  note: "只读列出 capture/ 里已抓到的守阵。",
};

const IMPORT_RESULT = {
  benchmark_dir: "C:/repo/data/pvp_benchmarks", files: 1, sources: 1, added: 1, updated: 0,
  duplicate: 0, pve: 0, failed: 0, ready: 0, incomplete: 1, errors: [],
  warnings: ["批次提示：x"], records: [{ record_key: "bi_1", action: "created",
    calibration_ready: false, missing_fields: ["defender"] }], sync: null,
  uploaded: [], local_path: "C:/tmp/a.json", log: [],
};

const SYNC_RESULT = {
  dry_run: true, benchmark_dir: "C:/repo/data/pvp_benchmarks",
  calibration_dir: "C:/repo/data/pvp_calibration", scene: null, total: 7, candidates: 4,
  added: 4, duplicate: 0, skipped_not_ready: 3, invalid: 0,
  details: { samples: [{ record_key: "bi_1", status: "created", sample_id: "s1",
    fingerprint: "f1" }], errors: [] },
  log: [], note: "dry_run=true：只校验与统计，没有创建/写入校准目录",
};

const state = { liveRunning: false, watchRunning: false, patchBodies: [], importBodies: [], syncBodies: [] };

function jsonResponse(data, status) {
  return { ok: (status || 200) < 400, status: status || 200, async json() { return data; } };
}

const calls = [];
globalThis.fetch = async (url, options) => {
  const method = (options && options.method) || "GET";
  const body = options && options.body ? JSON.parse(options.body) : null;
  const text = String(url);
  calls.push({ url: text, method, body });
  const pathname = text.split("?")[0];
  if (method === "GET") {
    if (pathname === "/api/pvp-export/status") {
      return jsonResponse(statusPayload({
        live: Object.assign(statusPayload().live, { running: state.liveRunning }),
        watch: Object.assign(statusPayload().watch, { running: state.watchRunning }),
      }));
    }
    if (pathname === "/api/pvp-export/records") return jsonResponse(RECORDS);
    if (pathname === "/api/pvp-export/records/bi_1") return jsonResponse(detailPayload());
    if (pathname === "/api/pvp-export/capture-defenders") return jsonResponse(CAPTURE);
    return jsonResponse({ error: "未知接口：" + pathname }, 404);
  }
  if (pathname === "/api/pvp-export/live/start") {
    state.liveRunning = true;
    return jsonResponse(Object.assign(statusPayload().live, { running: true, pid: 4000 }));
  }
  if (pathname === "/api/pvp-export/live/stop") {
    state.liveRunning = false;
    return jsonResponse(statusPayload().live);
  }
  if (pathname === "/api/pvp-export/watch/start") {
    state.watchRunning = true;
    return jsonResponse(Object.assign(statusPayload().watch, { running: true, watch_dir: body && body.watch_dir }));
  }
  if (pathname === "/api/pvp-export/watch/stop") {
    state.watchRunning = false;
    return jsonResponse(statusPayload().watch);
  }
  if (pathname === "/api/pvp-export/import") {
    state.importBodies.push(body);
    return jsonResponse(IMPORT_RESULT);
  }
  if (pathname === "/api/pvp-export/sync-calibration") {
    state.syncBodies.push(body);
    return jsonResponse(Object.assign({}, SYNC_RESULT, { dry_run: Boolean(body && body.dry_run) }));
  }
  if (pathname === "/api/pvp-export/records/bi_1/patch") {
    state.patchBodies.push(body);
    if (body && body.attacker_formation_code === "NOPE") {
      return jsonResponse({ error: "阵型码不是合法代码（FormationCodeError）：bad prefix" }, 400);
    }
    const payload = detailPayload();
    payload.patch = { changed: ["场景"], calibration_ready: false, missing_fields: ["defender"] };
    return jsonResponse(payload);
  }
  return jsonResponse({ error: "未知接口：" + pathname }, 404);
};

// ---------------------------------------------------------------- 主流程
async function main() {
  const home = await load("home.js");
  check("能真实加载 home.js", typeof home.render === "function");

  const host = new FakeNode("div");
  await home.render(host, new URLSearchParams(""));
  await flush();

  const pageText = textOf(host);
  check("页面有标题与四块功能区", pageText.includes("PVP 基准导出")
    && pageText.includes("A · 实时只读采集")
    && pageText.includes("B1 · 手动导入")
    && pageText.includes("B2 · 目录监听")
    && pageText.includes("C · 基准库总览")
    && pageText.includes("D · 已导出战报"));
  check("说明含只读与不入库", pageText.includes("只读内存扫描") && pageText.includes("不入库"));
  check("说明含 4 条回顾命令", pageText.includes("16_6_25") && pageText.includes("16_24_H"));
  check("查看器 /api/live 同时运行有提示", pageText.includes("互不锁进程"));
  check("状态栏显示场数", pageText.includes("共 7 场，就绪 4，待补 3"));
  check("统计卡显示总场数与缺失徽标", pageText.includes("总场数") && pageText.includes("缺阵型码 3"));
  check("live 状态显示未运行", pageText.includes("未运行"));
  check("记录表里有 record_key 与 battle_id", pageText.includes("bi_1") && pageText.includes("battle 9001"));
  check("记录表显示缺失项", pageText.includes("缺守阵、阵型码"));
  check("对手名里的尖括号原样当文字", pageText.includes(EVIL));
  check("没有被注入的元素（img/script）",
    byTag(host, "IMG").length === 0 && byTag(host, "SCRIPT").length === 0);
  check("初始排了一拍轮询", pendingTimers() >= 1);
  // 通查：初始渲染出来的每个 <select> 都必须真的有 <option> 子元素（区 C 曾漏过一次 .map）
  const initialSelects = byTag(host, "SELECT");
  check("初始渲染的所有 select 都有 option 子元素", initialSelects.length >= 6
    && initialSelects.every((node) => selectOptions(node).length > 0),
    initialSelects.map((node) => selectOptions(node).length).join(","));

  // —— 区 A：启动/停止实时采集
  const startLive = buttons(host, "启动实时采集")[0];
  startLive.fire("click");
  await flush();
  const liveStartCall = calls.filter((item) => item.method === "POST"
    && item.url.endsWith("/api/pvp-export/live/start")).pop();
  check("启动实时采集发 POST /live/start", Boolean(liveStartCall));
  check("启动体带默认标题与自动场景", liveStartCall && liveStartCall.body.title === "Air奥奇传说"
    && liveStartCall.body.scene === "auto" && liveStartCall.body.use_capture_fallback === true);
  check("启动后状态显示采集中", textOf(host).includes("采集中"));
  const stopLive = buttons(host, "停止采集")[0];
  stopLive.fire("click");
  await flush();
  check("停止实时采集发 POST /live/stop",
    calls.some((item) => item.method === "POST" && item.url.endsWith("/api/pvp-export/live/stop")));

  // —— 区 B2：目录监听（空目录先报错，再正常启动）
  const watchBtn = buttons(host, "启动目录监听")[0];
  watchBtn.fire("click");
  await flush();
  check("空监听目录给中文错误", textOf(host).includes("请填写要监听的导出目录"));
  const watchDirInput = byPlaceholder(host, "例如 C:\\Users\\你\\Downloads 或 bench-inbox");
  check("找到监听目录输入框", Boolean(watchDirInput));
  watchDirInput.value = "C:\\inbox";
  watchBtn.fire("click");
  await flush();
  const watchCall = calls.filter((item) => item.method === "POST"
    && item.url.endsWith("/api/pvp-export/watch/start")).pop();
  check("启动目录监听发对请求体", watchCall && watchCall.body.watch_dir === "C:\\inbox"
    && watchCall.body.scene === "auto");
  check("监听启动后状态显示监听中", textOf(host).includes("监听中"));

  // —— 区 B1：本地路径导入
  const pathInput = byPlaceholder(host, "或填本机路径（.json / .aoqireplay / .pcapng）");
  check("找到本地路径输入框", Boolean(pathInput));
  pathInput.value = " C:\\tmp\\a.json ";
  buttons(host, "导入到基准库")[0].fire("click");
  await flush();
  check("导入发 POST /import 带 local_path", state.importBodies.length === 1
    && state.importBodies[0].local_path === "C:\\tmp\\a.json");
  check("导入结果摘要", textOf(host).includes("新增 1") && textOf(host).includes("待补 1"));
  check("导入结果表里有记录键", textOf(host).includes("bi_1"));

  // —— 区 C：预演 / 正式同步
  const previewBtn = buttons(host, "预演同步")[0];
  const realBtn = buttons(host, "正式同步到校准集")[0];
  check("正式同步默认禁用", realBtn && realBtn.disabled === true);
  previewBtn.fire("click");
  await flush();
  check("预演发 dry_run=true", state.syncBodies.length === 1 && state.syncBodies[0].dry_run === true);
  check("预演结果摘要", textOf(host).includes("预演（未写盘）"));
  const confirmBox = byTag(host, "INPUT").find((node) => node.checked === false
    && node.getAttribute("type") === "checkbox"
    && all(host).some((label) => label.tagName === "LABEL"
      && label.textContent.includes("我已确认要写入校准集目录") && all(label).includes(node)));
  check("找到正式同步的确认复选框", Boolean(confirmBox));
  if (confirmBox) {
    confirmBox.checked = true;
    confirmBox.fire("change");
    await flush();
    check("勾选后正式同步可用", realBtn.disabled === false);
    realBtn.fire("click");
    await flush();
    check("正式同步发 dry_run=false", state.syncBodies.length === 2 && state.syncBodies[1].dry_run === false);
  }

  // 区 C 场景下拉：必须真的是 4 个 option；选中 rank 后预演/正式同步都要带 scene
  const syncSelect = selectByLabel(host, "只同步该场景");
  check("找到区 C「只同步该场景」下拉", Boolean(syncSelect));
  if (syncSelect) {
    const syncOptions = selectOptions(syncSelect);
    check("区 C 场景下拉渲染 4 个 option", syncOptions.length === 4
      && syncOptions.map((node) => node.getAttribute("value")).join(",") === "all,arena,legend,rank",
      syncOptions.map((node) => node.getAttribute("value")).join(","));
    check("区 C 场景下拉文字完整", syncOptions.map((node) => node.textContent).join(",")
      === "全部场景,经典竞技场,传奇竞技场,排位赛");
    syncSelect.value = "rank";
    const syncCountBefore = state.syncBodies.length;
    previewBtn.fire("click");
    await flush();
    const rankedPreview = state.syncBodies[state.syncBodies.length - 1];
    check("选中 rank 后预演带 scene=rank", state.syncBodies.length === syncCountBefore + 1
      && rankedPreview.dry_run === true && rankedPreview.scene === "rank",
      JSON.stringify(rankedPreview));
    realBtn.fire("click");
    await flush();
    const rankedReal = state.syncBodies[state.syncBodies.length - 1];
    check("选中 rank 后正式同步带 scene=rank", rankedReal.dry_run === false
      && rankedReal.scene === "rank", JSON.stringify(rankedReal));
  }

  // —— 区 D：详情 / 补录
  const detailBtn = buttons(host, "详情/补录")[0];
  detailBtn.fire("click");
  await flush();
  const detailText = textOf(host);
  check("详情里有记录键与战报概览", detailText.includes("记录详情") && detailText.includes("回合")
    && detailText.includes("行动数"));
  check("详情显示参战单位与行动", detailText.includes("参战单位") && detailText.includes("107631"));
  check("详情显示己方上阵摘要", detailText.includes("己方上阵摘要"));
  check("详情里守阵为未配对提示", detailText.includes("还没有配对到守阵"));
  check("详情里对手名仍是文字", detailText.includes(EVIL) && byTag(host, "IMG").length === 0);
  check("详情里有完整 JSON 链接", all(host).some((node) => node.tagName === "A"
    && String(node.getAttribute("href") || "").includes("include_inspection=1")));

  // 场景改成传奇竞技场 → 保存
  const sceneSelect = all(host).filter((node) => node.tagName === "SELECT"
    && all(node).some((option) => option.textContent === "清空场景")).pop();
  check("找到补录场景下拉", Boolean(sceneSelect));
  sceneSelect.value = "legend";
  const saveBtn = buttons(host, "保存补录")[0];
  saveBtn.fire("click");
  await flush();
  check("保存补录发 POST patch 带 scene", state.patchBodies.length === 1
    && state.patchBodies[0].scene === "legend");
  check("保存后提示已保存", textOf(host).includes("已保存："));

  // 非法阵型码：服务端 400 的错误要原样回显
  const codeInput = byPlaceholder(host, "AQ…LEGEND（服务端会严格解码校验）");
  check("找到阵型码输入框", Boolean(codeInput));
  const saveAgain = buttons(host, "保存补录")[0];
  codeInput.value = "NOPE";
  saveAgain.fire("click");
  await flush();
  check("非法阵型码的 400 错误回显", textOf(host).includes("阵型码不是合法代码"));
  check("补录请求确实发了非法码", state.patchBodies.some((body) => body.attacker_formation_code === "NOPE"));

  // capture 守阵搜索 + 关联
  const capSearch = buttons(host, "搜索守阵")[0];
  capSearch.fire("click");
  await flush();
  check("搜索 capture 守阵发 GET", calls.some((item) => item.method === "GET"
    && item.url.startsWith("/api/pvp-export/capture-defenders")));
  check("候选下拉里有玩家名与 UID", textOf(host).includes("对手甲 · UID 200429530"));
  const linkBtn = buttons(host, "关联所选守阵")[0];
  linkBtn.fire("click");
  await flush();
  check("关联守阵发 capture_defender_uid", state.patchBodies.some((body) => body.capture_defender_uid === 200429530));

  // —— 轮询：跑一拍会再拉一次 /status；离开页面后不再排新的一拍
  const statusCallsBefore = calls.filter((item) => item.url === "/api/pvp-export/status").length;
  const ran = await runNextTimer();
  await flush();
  const statusCallsAfter = calls.filter((item) => item.url === "/api/pvp-export/status").length;
  check("手动跑一拍会刷新状态", ran && statusCallsAfter > statusCallsBefore);
  check("跑完又排了下一拍", pendingTimers() >= 1);
  fireWindow("hashchange");
  const clearedBefore = timers.cleared;
  check("离开页面清掉定时器", timers.cleared > clearedBefore || timers.cleared >= 1);
  const scheduledBefore = timers.scheduled;
  await runNextTimer();
  await flush();
  check("离开页面后不再排新的一拍", timers.scheduled === scheduledBefore);

  const failed = results.filter((item) => !item.ok);
  console.log("");
  console.log("通过 " + (results.length - failed.length) + "/" + results.length);
  if (failed.length) process.exitCode = 1;
}

// 顶层 await：被 tools/frontend_selftest.js import 时也要等这一份跑完（否则统计到「没有输出」）
try {
  await main();
} catch (err) {
  console.error("自检脚本执行失败：" + (err && err.stack ? err.stack : err));
  process.exitCode = 1;
}
