#!/usr/bin/env node
// 前端自检（Node + 最小 DOM stub）：真实执行 web/js/diagnostics.js 与 replay.js/detail.js 的接线并断言。
//
// 用法：node tools/frontend_selftest.js      （不安装任何依赖，只用 Node 内置能力）
// 说明：stub 只实现前端用到的最小 DOM 接口（createElement / append / replaceChildren / addEventListener /
// className / setAttribute / style.cssText / textContent / querySelector / dispatchEvent）。innerHTML 的
// setter 故意抛错：前端一律用 textContent 与 el()，未知字符串绝不能当 HTML 插入。
// 附注：仓库没有 package.json（前端本来就是无构建步骤的原生 ES 模块），Node 会对每个 web/js/*.js 打印一次
// MODULE_TYPELESS_PACKAGE_JSON 提示后按 ESM 语法探测加载；这只是 Node 的提示，不影响自检结果。
"use strict";
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

// ---------- 最小 DOM stub ----------
function escapeHtml(text) {
  return String(text).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;");
}

function parseSimple(part) {
  const tag = (part.match(/^[A-Za-z][A-Za-z0-9-]*/) || [null])[0];
  const classes = [...part.matchAll(/\.([A-Za-z0-9_-]+)/g)].map((m) => m[1]);
  const attrs = [...part.matchAll(/\[([A-Za-z0-9_-]+)(?:=["']?([^\]"']*)["']?)?\]/g)]
    .map((m) => [m[1], m[2]]);
  return { tag: tag ? tag.toUpperCase() : null, classes, attrs };
}

class StubNode {}

class StubElement extends StubNode {
  constructor(tagName) {
    super();
    this.tagName = String(tagName).toUpperCase();
    this.childNodes = [];
    this.parentNode = null;
    this.className = "";
    this.style = { cssText: "" };
    this.value = "";
    this._listeners = {};
    this._attributes = {};
    this._connected = false;
    this.checked = false;
  }

  // 真实 DOM 里 checked 是「属性缺省即未勾选」的属性，前端大量用 el("input", {checked: ...})：
  // stub 必须同样把属性与属性值联动，自检才能断言默认勾选状态
  get checked() {
    return Object.prototype.hasOwnProperty.call(this._attributes || {}, "checked");
  }
  set checked(value) {
    if (value) this._attributes.checked = "";
    else delete this._attributes.checked;
  }

  get children() { return this.childNodes.filter((c) => c instanceof StubNode); }
  get isConnected() {
    let node = this;
    while (node) { if (node._connected) return true; node = node.parentNode; }
    return false;
  }
  get textContent() {
    return this.childNodes.map((c) => (c instanceof StubNode ? c.textContent : String(c))).join("");
  }
  set textContent(value) { this.replaceChildren(String(value)); }
  get innerHTML() {
    return this.childNodes.map((c) => (c instanceof StubNode ? c.outerHTML : escapeHtml(String(c)))).join("");
  }
  set innerHTML(value) {
    throw new Error("前端不应使用 innerHTML：请用 el()/textContent（收到 " + value + "）");
  }
  get outerHTML() {
    return "<" + this.tagName.toLowerCase() + ' class="' + escapeHtml(this.className) + '">' +
      this.innerHTML + "</" + this.tagName.toLowerCase() + ">";
  }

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
  addEventListener(type, handler) {
    (this._listeners[type] = this._listeners[type] || []).push(handler);
  }
  dispatchEvent(event) {
    const ev = Object.assign({ type: "click", target: this, bubbles: false, preventDefault() {} }, event);
    let node = this;
    while (node) {
      for (const handler of (node._listeners[ev.type] || []).slice()) handler.call(node, ev);
      node = ev.bubbles ? node.parentNode : null;
    }
    return true;
  }
  setAttribute(key, value) {
    this._attributes[key] = String(value);
    if (key === "class") this.className = String(value);
  }
  getAttribute(key) { return key in this._attributes ? this._attributes[key] : null; }
  scrollIntoView() {}
  querySelector(selector) { return queryAll(this, selector)[0] || null; }
  querySelectorAll(selector) { return queryAll(this, selector); }
}

function matches(el, part) {
  if (!(el instanceof StubElement)) return false;
  const { tag, classes, attrs } = parseSimple(part);
  if (tag && el.tagName !== tag) return false;
  const own = String(el.className || "").split(/\s+/).filter(Boolean);
  if (!classes.every((c) => own.includes(c))) return false;
  return attrs.every(([key, value]) => (key in el._attributes) &&
    (value === undefined || el._attributes[key] === value));
}

function matchesChain(el, parts) {
  if (!matches(el, parts[parts.length - 1])) return false;
  let node = el.parentNode;
  for (let i = parts.length - 2; i >= 0; i--) {
    let found = false;
    while (node) {
      if (matches(node, parts[i])) { found = true; node = node.parentNode; break; }
      node = node.parentNode;
    }
    if (!found) return false;
  }
  return true;
}

function queryAll(root, selector) {
  const groups = String(selector).split(",").map((s) => s.trim()).filter(Boolean)
    .map((s) => s.split(/\s+/).filter(Boolean));
  const found = [];
  const walk = (node) => {
    for (const child of node.childNodes) {
      if (!(child instanceof StubElement)) continue;
      if (groups.some((parts) => matchesChain(child, parts)) && !found.includes(child)) found.push(child);
      walk(child);
    }
  };
  walk(root);
  return found;
}

const byId = new Map();
const documentStub = {
  body: new StubElement("body"),
  createElement: (tag) => new StubElement(tag),
  createTextNode: (text) => String(text),
  addEventListener: () => {},
  // 自检页会取 #out（写结果）与 #host（挂载重放页）：这里按需造好并保持同一个节点
  getElementById: (id) => {
    if (!byId.has(id)) {
      const node = new StubElement(id === "host" ? "div" : "pre");
      node._connected = true;
      byId.set(id, node);
      documentStub.body.append(node);
    }
    return byId.get(id);
  },
  querySelector: (selector) => queryAll(documentStub.body, selector)[0] || null,
  querySelectorAll: (selector) => queryAll(documentStub.body, selector),
};
documentStub.body._connected = true;

globalThis.document = documentStub;
globalThis.Node = StubNode;
globalThis.MouseEvent = class MouseEvent {
  constructor(type, init) { Object.assign(this, { type, bubbles: false }, init || {}); }
};

// ---------- 断言 ----------
const results = [];
function check(name, ok, extra) {
  results.push({ name, ok: !!ok, extra });
  console.log((ok ? "通过 " : "失败 ") + name + (ok || !extra ? "" : "：" + extra));
}

const EVIL = '<img src=x onerror="alert(1)">';

function replayData() {
  return {
    battle_id: "自检-1", status: "诊断（对照模式）",
    units: [{ uid: "0:1", team: 0, slot: 0, name: "甲", initial: { max_hp: 100, hp: 100, vigour: 50 } }],
    log: [{ type: "开战" }, { type: "状态", unit: "0:1", name: "免疫", outcome: "added", record: 1 }],
    checks: [{ key: "observation_sync", name: "观察同步（不计入一致率）", matched: 0, checked: 0,
      skipped: {}, differences: [] }],
    damage_samples: [],
    protocol_diagnostics: {
      prediction_supported: false, observation_label: "战报观察，不计入预测一致率",
      note: "结构化协议诊断：不写入 log、不进棋盘，也不计入任何一致率",
      dimensions_note: "isse、ishit、isIm、ses 是不同维度，不合成「攻击成功/必定失败」",
      skill_execute_source: "调用方传入的 SkillExecuteXML 快照（2 条返回码）",
      counts: { records: 2, records_with_diagnostics: 1, ses_known: 1 },
      records: [
        { record: 1, path: "$/br/fr/0/rl/0", kind: "skill", unit: "0:1", skill_id: 207510,
          execute_code: 1, has_diagnostics: true,
          skill_execute: { code: 1, name: "正常执行示例", effect_id: 3, type: 1, type_name: "正常执行",
            legal: true, known: true, source: "SkillExecuteXML（服务器技能执行返回码表）" },
          display_buffs: [{ field: "ad_bfs", path: "$/br/fr/0/rl/0/trl/0/tn/ad_bfs", role: "目标",
            target_uid: "1:2", items: [{ raw: "9_777_" + EVIL, path: "$/br/fr/0/rl/0/trl/0/tn/ad_bfs",
              display_type: 9, display_type_name: "未知显示类型", display_type_known: false, buff_id: 777,
              rest: [EVIL], target_uid: "1:2" }] }],
          identity_changes: [{ record: 1, path: "$/br/fr/0/rl/0/cn/rl/0", unit: "0:1", role: "来源",
            timing: 1, timing_name: "技能前", timing_confirmed: true, engine_morph: false,
            before: { race_id: 6855, face_id: 6855 }, after: { race_id: 7654, note: EVIL } }],
          dimensions: { ses: 1, targets: [{ uid: "1:2", isse: true, ishit: true, isIm: null }],
            note: "isse、ishit、isIm、ses 是不同维度，不合成结论" } },
        { record: 2, path: "$/br/fr/0/rl/1", kind: "skill", unit: "0:1", skill_id: 101,
          execute_code: null, has_diagnostics: false, skill_execute: null, display_buffs: [],
          identity_changes: [], dimensions: null },
      ],
    },
  };
}

async function main() {
  const base = path.join(__dirname, "..", "web", "js");
  const load = (name) => import(pathToFileURL(path.join(base, name)).href);
  const diag = await load("diagnostics.js");
  const replayMod = await load("replay.js");
  const state = await load("state.js");
  check("能真实加载 web/js/diagnostics.js 与 replay.js",
    typeof diag.buildDiagnostics === "function" && typeof replayMod.mountReplay === "function");

  // ---- 纯函数：正常数据、旧 JSON、异常字段 ----
  const built = diag.buildDiagnostics(replayData());
  check("正常数据造出诊断行",
    built.available && built.records.length === 2 && built.shown.length === 1 && built.empty === false);
  check("没有可显示字段的记录不刷行",
    built.records[1].items.length === 0 && built.records[1].hasItems === false);
  check("计数与观察口径带到界面",
    built.counts.ses_known === 1 && built.label === diag.OBSERVATION_LABEL && built.predictionSupported === false);
  check("ses 解释包含官方名称与类型",
    built.records[0].items[0].value.includes("正常执行示例") && built.records[0].items[0].value.includes("正常执行"));
  check("批次/显示串与身份变化都进诊断",
    (built.records[0].displayBuffs.length > 0 || diag.changesetLines(built.records[0]).length > 0) &&
    built.records[0].items.some((i) => i.label.includes("身份变化") && i.value.includes("before")));

  // 真实后端为空记录仍输出 dimensions，而不是夹具中的 null。
  const emptyRecord = { record: 1, execute_code: null, has_diagnostics: false,
    skill_execute: null, display_buffs: [], identity_changes: [],
    dimensions: { ses: null, targets: [{ uid: "1:2", isse: null, ishit: null, isIm: null }],
      note: "四个判定维度彼此独立" } };
  const emptyBuilt = diag.buildDiagnostics({ protocol_diagnostics: { records: [emptyRecord], empty: true } });
  check("真实结构的空判定容器不刷诊断行", emptyBuilt.empty && emptyBuilt.shown.length === 0);
  const judgedRecord = Object.assign({}, emptyRecord, { dimensions: { ses: null,
    targets: [{ uid: "1:2", isse: false, ishit: 0, isIm: false }] } });
  const judgedBuilt = diag.buildDiagnostics({ protocol_diagnostics: { records: [judgedRecord], empty: true } });
  check("仅有目标判定也保留诊断且不丢失false和0",
    judgedBuilt.shown.length === 1 && judgedBuilt.shown[0].items.some((item) =>
      item.label === "判定维度" && item.value.includes("isse=false") && item.value.includes("ishit=0")));

  const old = diag.buildDiagnostics({ battle_id: "旧", log: [] });
  check("旧 JSON 不崩且标记为没有诊断字段",
    old.available === false && old.empty === true && old.records.length === 0);
  check("旧 JSON 的说明点名原因", old.note.includes("旧版 replay.json"));
  const broken = diag.buildDiagnostics({ protocol_diagnostics: { records: [null, 3, { record: 1, display_buffs: "bad" }] } });
  check("字段类型异常不崩", broken.records.length === 1 && broken.records[0].items.length === 0);
  check("未知值转成文本", diag.text(EVIL) === EVIL && diag.text(undefined) === "—" && diag.text({ a: 1 }) === '{"a":1}');

  // ---- 渲染：未知字符串必须是文本，不能变成 HTML ----
  const box = new StubElement("div");
  diag.renderDiagnostics(box, built, { nameOf: (uid) => uid, locate: () => 0 });
  check("未知字符串没有变成元素", box.querySelector("img") === null && box.querySelector("script") === null);
  check("未知字符串作为文本显示", box.textContent.includes(EVIL));
  check("渲染不使用 innerHTML 注入", box.innerHTML.indexOf("<img") < 0 && box.innerHTML.includes("&lt;img"));
  check("诊断行带记录号且已定位", box.textContent.includes("#1") && !box.textContent.includes("未定位"));

  const oldBox = new StubElement("div");
  diag.renderDiagnostics(oldBox, old, {});
  check("旧 JSON 只留一行说明", oldBox.childNodes.length === 1 && oldBox.textContent.includes("旧版 replay.json"));
  const noneBox = new StubElement("div");
  diag.renderDiagnostics(noneBox, diag.buildDiagnostics({ protocol_diagnostics: { records: [] } }), {});
  check("空诊断区不刷冗余行", noneBox.childNodes.length === 2 && noneBox.textContent.includes("没有可显示的协议诊断"));
  const backendEmptyBox = new StubElement("div");
  diag.renderDiagnostics(backendEmptyBox, emptyBuilt, {});
  check("真实结构空记录渲染为空诊断说明", backendEmptyBox.querySelector(".diag") === null &&
    backendEmptyBox.textContent.includes("没有可显示的协议诊断"));

  // ---- 定位规则 ----
  const log = replayData().log;
  check("按 record 定位到 log 下标", diag.locateRecordIndex(log, 1) === 1);
  check("找不到时返回 -1（界面写未定位）",
    diag.locateRecordIndex([], 99) === -1 && diag.locateRecordIndex([], 1) === -1 &&
    diag.locateRecordIndex(log, null) === -1);

  // ---- 接线：mountReplay ----
  const data = replayData();
  const host = new StubElement("div");
  host._connected = true;
  const logBefore = JSON.stringify(data.log);
  const checksBefore = JSON.stringify(data.checks);
  const stateBefore = JSON.stringify(state.foldState(data.units, data.log, data.log.length - 1));
  replayMod.mountReplay(host, data, { title: "自检" });
  check("页面出现协议诊断区块", host.textContent.includes("协议诊断") && host.querySelector(".diagnostics") !== null);
  check("观察区标明不计入一致率", host.textContent.includes("战报观察，不计入预测一致率"));
  check("诊断没有插入 log", JSON.stringify(data.log) === logBefore && data.log.length === 2);
  check("诊断没有改动一致率数据", JSON.stringify(data.checks) === checksBefore &&
    data.checks[0].checked === 0 && data.checks[0].matched === 0);
  check("诊断不影响 foldState 局面",
    JSON.stringify(state.foldState(data.units, data.log, data.log.length - 1)) === stateBefore);
  check("诊断不进棋盘，但九宫格照常渲染",
    host.querySelector(".board") !== null && host.textContent.includes("SkillExecuteXML"));
  check("log 事件没有混入协议诊断字段",
    !data.log.some((e) => e && ("skill_execute" in e || "protocol_diagnostics" in e || "display_buffs" in e)));

  const diagNode = host.querySelector(".diag");
  check("诊断行可点", !!diagNode);
  if (diagNode) {
    diagNode.dispatchEvent({ type: "click" });
    check("点击后定位到对应记录", host.querySelector(".timeline .event.selected") !== null);
    check("详情面板显示定位结果", host.querySelector(".detail").textContent.includes("已定位到日志"));
    check("详情面板展示 ses 与身份变化",
      host.querySelector(".detail").textContent.includes("正常执行示例") &&
      host.querySelector(".detail").textContent.includes("身份变化"));
  }

  // ---- 协议诊断高度切换按钮与状态持久化 ----
  const sizeToggle = host.querySelector("button.diag-size-toggle");
  const hostDiagBox = host.querySelector(".diagnostics");
  check("诊断区块包含放大按钮", !!sizeToggle && sizeToggle.textContent === "放大");
  check("默认不带 tall 类", hostDiagBox && !hostDiagBox.className.includes("diagnostics-tall"));

  // 模拟用户拖动高度
  if (hostDiagBox) hostDiagBox.style.height = "450px";

  // 点击放大
  if (sizeToggle) sizeToggle.dispatchEvent({ type: "click" });
  check("点击放大后文字为还原且带 tall 类并清掉行内 height",
    sizeToggle && sizeToggle.textContent === "还原" &&
    hostDiagBox && hostDiagBox.className.includes("diagnostics-tall") &&
    hostDiagBox.style.height === "");

  // 再次拖动
  if (hostDiagBox) hostDiagBox.style.height = "550px";

  // 点击还原
  if (sizeToggle) sizeToggle.dispatchEvent({ type: "click" });
  check("再次点击还原为放大且去掉 tall 类并清掉行内 height",
    sizeToggle && sizeToggle.textContent === "放大" &&
    hostDiagBox && !hostDiagBox.className.includes("diagnostics-tall") &&
    hostDiagBox.style.height === "");

  // localStorage 读写与异常兼容
  {
    const storage = new Map();
    const origStorage = globalThis.localStorage;
    globalThis.localStorage = {
      getItem: (k) => storage.get(k) ?? null,
      setItem: (k, v) => storage.set(k, String(v)),
    };
    storage.set("aoqi-diag-tall", "1");
    const tallHost = new StubElement("div");
    replayMod.mountReplay(tallHost, replayData(), {});
    const tallBtn = tallHost.querySelector("button.diag-size-toggle");
    const tallBox = tallHost.querySelector(".diagnostics");
    check("localStorage 为 1 时初始放大",
      tallBtn && tallBtn.textContent === "还原" &&
      tallBox && tallBox.className.includes("diagnostics-tall"));

    if (tallBtn) tallBtn.dispatchEvent({ type: "click" });
    check("点击还原后 localStorage 写入 0",
      storage.get("aoqi-diag-tall") === "0" && tallBtn && tallBtn.textContent === "放大");

    // localStorage 抛错时不崩溃
    globalThis.localStorage = {
      getItem: () => { throw new Error("SecurityError"); },
      setItem: () => { throw new Error("SecurityError"); },
    };
    let errHost = null;
    let noErr = true;
    try {
      errHost = new StubElement("div");
      replayMod.mountReplay(errHost, replayData(), {});
      const errBtn = errHost.querySelector("button.diag-size-toggle");
      if (errBtn) errBtn.dispatchEvent({ type: "click" });
    } catch (e) {
      noErr = false;
    }
    check("localStorage 抛错时照常工作不崩溃", noErr && errHost !== null);

    globalThis.localStorage = origStorage;
  }

  const unlocatedData = replayData();
  unlocatedData.log = [];
  unlocatedData.protocol_diagnostics.records = [Object.assign({}, unlocatedData.protocol_diagnostics.records[0], { record: 99 })];
  const host2 = new StubElement("div");
  replayMod.mountReplay(host2, unlocatedData, {});
  const diagNode2 = host2.querySelector(".diag");
  check("找不到记录时界面写未定位",
    !!diagNode2 && diagNode2.className.includes("unlocated") && host2.textContent.includes("未定位"));
  if (diagNode2) {
    diagNode2.dispatchEvent({ type: "click" });
    check("未定位时不报错且详情说明原因",
      host2.querySelector(".detail").textContent.includes("未定位：日志为空"));
  }

  // ---- 试用模拟的独立运行没有战报：不显示诊断区块 ----
  const simHost = new StubElement("div");
  replayMod.mountReplay(simHost, { battle_id: "模拟", units: [], log: [], checks: [], damage_samples: [] },
    { simulated: true });
  check("试用模拟（没有战报）不显示诊断区块", !simHost.textContent.includes("旧版 replay.json"));

  // ---- 任务 7：前端协议诊断中文翻译与自检 ----
  {
    const EVIL = '<img src=x onerror="alert(1)">';
    const dataWithNames = replayData();
    dataWithNames.buffer_names = {
      "30098": { name: "召唤通用显示buff（动画是空白帧）", effect: "特效", layer: "单位", hidden: false },
      "200047": { name: "通用-回合开始前召唤契约兽", effect: null, layer: "玩家层", hidden: false },
      "500073": { name: null, effect: null, layer: "单位", hidden: true },
      "666": { name: EVIL, effect: null, layer: "单位", hidden: false },
    };
    dataWithNames.race_names = { "7": "终湮魔誓·路因加德" };
    dataWithNames.skill_names = { "200047": "召唤技" };
    dataWithNames.protocol_diagnostics.records[0] = {
      record: 1, path: "$/br/fr/0/rl/0", kind: "representer_event", unit: null, team: 1,
      execute_buffer_id: 200047,
      changesets: [
        { changeset: 1, phase: "结算后", events: [{ type: "变化记录", kind: "summon", t: 3, subject: "1:7", raw: "t=3" }] },
        { changeset: 2, phase: "结算后", events: [{ type: "状态出现", subject: "1:7", buff_id: 30098, raw: "1_30098_2" }] },
        { changeset: 3, phase: "结算后", events: [{ type: "状态清除", subject: "队伍 1 玩家层", buff_id: 200047, raw: "0_200047_3" }] },
      ],
      dimensions_summary: {
        total: 9,
        counts: { isse: { true: 9, false: 0, unobserved: 0 }, ishit: { true: 9, false: 0, unobserved: 0 }, isIm: { true: 0, false: 9, unobserved: 0 } },
        majority: { isse: true, ishit: true, isIm: false },
        outliers: [], outliers_more: 0,
        representer_total: 0,
      },
      display_buffs: [], identity_changes: []
    };

    const nameMap = { "1:7": "终湮魔誓·路因加德" };
    const builtTranslated = diag.buildDiagnostics(dataWithNames);
    const testBox = new StubElement("div");
    diag.renderDiagnostics(testBox, builtTranslated, { nameOf: (uid) => nameMap[uid] || uid });
    const textContent = testBox.textContent;

    check("截图#1 中文代表事件记录头", textContent.includes("队伍 1 · 代表事件「通用-回合开始前召唤契约兽」（200047）"));
    check("截图#1 批次 1 召唤登场翻译", textContent.includes("批次 1 · 结算后") && textContent.includes("「终湮魔誓·路因加德」召唤登场（变化记录 t=3）"));
    check("截图#1 批次 2 特效状态翻译", textContent.includes("批次 2 · 结算后") && textContent.includes("出现状态「召唤通用显示buff（动画是空白帧）」") && textContent.includes("〔特效〕"));
    check("截图#1 批次 3 玩家层清除翻译", textContent.includes("批次 3 · 结算后") && textContent.includes("队伍 1 玩家层 清除状态「通用-回合开始前召唤契约兽」"));
    check("判定维度汇总文字", textContent.includes("作用对象 9 位（精灵）：受击 9/9，命中 9/9，免疫 0/9")
      && !textContent.includes("玩家层 0 位"));
    // 旧 replay.json 没有 representer_total：那时玩家层算进了分母，文案要照实说明
    const legacyDimRec = diag.normalizeRecord({
      record: 99, kind: "skill", unit: "0:1", skill_id: 101,
      dimensions_summary: {
        total: 2,
        counts: { isse: { true: 1, false: 0, unobserved: 1 }, ishit: { true: 1, false: 0, unobserved: 1 },
          isIm: { true: 0, false: 1, unobserved: 1 } },
        majority: { isse: true, ishit: true, isIm: false }, outliers: [], outliers_more: 0,
      },
      display_buffs: [], identity_changes: [],
    }, {});
    const legacyDimItem = legacyDimRec.items.find((x) => x.label === "判定维度汇总");
    check("判定维度汇总：旧产物标出「可能计入分母」",
      !!legacyDimItem && legacyDimItem.value.includes("旧数据：可能计入分母"));
    // 试用回放：team_sides 把队伍号标成左右阵（交换左右时相反）
    for (const [sides, want, wantUnit] of [
      [{ "0": "左阵", "1": "右阵" }, "右阵（队伍 1）", "右阵「终湮魔誓·路因加德」"],
      [{ "0": "右阵", "1": "左阵" }, "左阵（队伍 1）", "左阵「终湮魔誓·路因加德」"]
    ]) {
      const box = new StubElement("div");
      diag.renderDiagnostics(box, diag.buildDiagnostics(Object.assign({}, dataWithNames, { team_sides: sides })),
        { nameOf: (uid) => nameMap[uid] || uid });
      check("左右阵标注 " + want, box.textContent.includes(want + " · 代表事件「通用-回合开始前召唤契约兽」")
        && box.textContent.includes(want + " 玩家层 清除状态"));
      check("批次行单位名标左右阵 " + wantUnit, box.textContent.includes(wantUnit));
    }
    check("没有 team_sides 时仍是「终湮魔誓·路因加德」召唤登场且不含左右阵",
      textContent.includes("「终湮魔誓·路因加德」召唤登场")
      && !textContent.includes("左阵「")
      && !textContent.includes("右阵「"));

    // unitSide 与 unitLabel 纯函数断言
    const namesWithSides = { team_sides: { "0": "左阵", "1": "右阵" } };
    check("unitSide 识别队伍号返回右阵", diag.unitSide("1:7", namesWithSides) === "右阵");
    check("unitSide 玩家层返回 null", diag.unitSide("队伍 1 玩家层", namesWithSides) === null);
    check("unitSide 非法字符串返回 null", diag.unitSide("x", namesWithSides) === null);
    check("unitLabel 带阵营返回右阵书名号", diag.unitLabel("1:7", namesWithSides, (uid) => nameMap[uid] || uid) === "右阵「终湮魔誓·路因加德」");
    check("unitLabel 无阵营返回原书名号", diag.unitLabel("1:7", {}, (uid) => nameMap[uid] || uid) === "「终湮魔誓·路因加德」");

    // 非代表事件记录头断言
    const nonRepRec = {
      record: 2, kind: "skill", unit: "1:7", skill_id: 101,
      changesets: [], unbatched: [], display_buffs: [], identity_changes: []
    };
    const nonRepBoxWithSides = new StubElement("div");
    diag.renderDiagnostics(nonRepBoxWithSides, {
      available: true, empty: false,
      records: [diag.normalizeRecord(nonRepRec, namesWithSides)],
      shown: [diag.normalizeRecord(nonRepRec, namesWithSides)],
      names: namesWithSides
    }, { nameOf: (uid) => nameMap[uid] || uid });
    check("非代表事件记录头带左右阵与书名号", nonRepBoxWithSides.textContent.includes("#2　右阵「终湮魔誓·路因加德」"));

    const nonRepBoxNoSides = new StubElement("div");
    diag.renderDiagnostics(nonRepBoxNoSides, {
      available: true, empty: false,
      records: [diag.normalizeRecord(nonRepRec, {})],
      shown: [diag.normalizeRecord(nonRepRec, {})],
      names: {}
    }, { nameOf: (uid) => nameMap[uid] || uid });
    check("无 team_sides 时非代表事件记录头不带阵营且无书名号",
      nonRepBoxNoSides.textContent.includes("#2　终湮魔誓·路因加德") && !nonRepBoxNoSides.textContent.includes("「终湮魔誓·路因加德」"));

    // 离群目标与身份变化断言
    const outlierAndIdentRec = {
      record: 3,
      dimensions_summary: {
        total: 2,
        counts: { isse: { true: 1 }, ishit: { true: 1 }, isIm: { true: 0 } },
        outliers: [
          { uid: "1:3361", isse: false, ishit: false, isIm: false },
          { uid: "队伍 1 玩家层", isse: false, ishit: false, isIm: true }
        ]
      },
      identity_changes: [{ role: "来源", unit: "1:7", timing_name: "开战前", before: {}, after: {} }]
    };
    const normOutliersWithSides = diag.normalizeRecord(outlierAndIdentRec, namesWithSides);
    const dsItem = normOutliersWithSides.items.find((i) => i.label === "判定维度汇总");
    const idItem = normOutliersWithSides.items.find((i) => i.label.startsWith("身份变化"));
    check("离群目标 uid 带阵营且玩家层 relabelTeams",
      dsItem && dsItem.value.includes("右阵「1:3361」") && dsItem.value.includes("右阵（队伍 1） 玩家层"));
    check("身份变化单位前加上阵营",
      idItem && idItem.value.includes("来源　右阵 1:7"));

    const normOutliersNoSides = diag.normalizeRecord(outlierAndIdentRec, {});
    const dsItemNoSides = normOutliersNoSides.items.find((i) => i.label === "判定维度汇总");
    const idItemNoSides = normOutliersNoSides.items.find((i) => i.label.startsWith("身份变化"));
    check("无 team_sides 时离群目标与身份变化保持原样",
      dsItemNoSides && dsItemNoSides.value.includes("1:3361") && !dsItemNoSides.value.includes("右阵") &&
      idItemNoSides && idItemNoSides.value.includes("来源　1:7") && !idItemNoSides.value.includes("右阵"));

    check("列表行不含 $/br/ 路径串", !testBox.querySelector(".diag-head").textContent.includes("$/br/") && !testBox.querySelector(".diag-line").textContent.includes("$/br/"));
    check("列表行不含原始三段串 0_200047_3", !textContent.includes("0_200047_3"));

    // 1. 旧 replay.json 兼容测试（没有 changesets，只有 display_buffs）
    const legacyRec = {
      record: 10,
      displayBuffs: [
        { phase: "结算后", target_uid: "0:1", items: [{ raw: "1_30098_5", display_type: 1, buff_id: 30098 }] },
        { phase: "结算后", target_uid: "0:1", items: [{ raw: "0_200047_2", display_type: 0, buff_id: 200047 }] }
      ]
    };
    const legacyLines = diag.changesetLines(legacyRec, dataWithNames, (uid) => uid);
    check("旧 replay.json 按第 3 段升序排序", legacyLines.length === 2 && legacyLines[0].changeset === 2 && legacyLines[1].changeset === 5);

    // 2. 未知显示类型照录测试
    const unknownRec = {
      changesets: [{ changeset: 1, phase: "结算后", events: [{ type: "未知显示类型 7", subject: "0:1", buff_id: 30098, raw: "7_30098_1" }] }]
    };
    const unknownLines = diag.changesetLines(unknownRec, dataWithNames, (uid) => uid);
    check("未知显示类型 7 照录", unknownLines[0].text.includes("未知显示类型 7"));

    // 3. EVIL 状态名纯文本显示不抛 innerHTML 错误
    const evilRec = {
      changesets: [{ changeset: 1, phase: "结算后", events: [{ type: "状态出现", subject: "0:1", buff_id: 666, raw: "1_666_1" }] }]
    };
    const evilBox = new StubElement("div");
    const evilBuilt = { available: true, records: [], shown: [diag.normalizeRecord(evilRec, dataWithNames)], names: dataWithNames };
    let evilErr = null;
    try { diag.renderDiagnostics(evilBox, evilBuilt, {}); } catch (e) { evilErr = e; }
    check("EVIL 状态名纯文本显示不抛 innerHTML 错误", evilErr === null && evilBox.textContent.includes(EVIL));

    // 4. 名称表缺失时降级显示「状态 30098」
    const missingCatalogLines = diag.changesetLines(legacyRec, {}, (uid) => uid);
    check("名称表缺失时降级显示状态编号", missingCatalogLines.some((l) => l.text.includes("状态 30098")));
  }

  // ---- 批 C & 批 D 协议诊断定位与攻击结算自检 ----
  {
    // 1. locateRecord 四种 mode
    const logSample = [
      { record: 10, type: "普攻" },
      { record: 20, type: "超杀" },
      { record: 20, report_record: 19, type: "通灵" }
    ];
    check("locateRecord exact", diag.locateRecord(logSample, 10).mode === "exact" && diag.locateRecord(logSample, 10).index === 0);
    check("locateRecord deferred", diag.locateRecord(logSample, 19).mode === "deferred" && diag.locateRecord(logSample, 19).index === 2);
    check("locateRecord nearest", diag.locateRecord(logSample, 15).mode === "nearest" && diag.locateRecord(logSample, 15).index === 1);
    check("locateRecord none on empty", diag.locateRecord([], 10).mode === "none" && diag.locateRecord([], 10).index === -1);
    check("locateRecordIndex 兼容旧调用", diag.locateRecordIndex(logSample, 10) === 0);

    // 2. attackLines #48 样例与判定标签
    const rec48 = {
      record: 48, unit: "0:3384", kind: "skill",
      attack: {
        actor: "0:3384", actor_vigour: [-130], actor_final: { hp: 2552197, vigour: 0 },
        targets: [
          {
            uid: "1:3361", flags: { effect: true, hit: true, critical: false, block: false, immunity: false, counter: false },
            dodge: false, segments: [{ hp: 0, shield: -2586830 }], counter: [],
            total_hp: 0, total_shield: -2586830, final_hp: 3976840, final_vigour: 0, killed: false
          },
          {
            uid: "1:3362", flags: { effect: true, hit: true, critical: true, block: false, immunity: false, counter: false },
            dodge: false, segments: [{ hp: 0, shield: -2458577 }, { hp: -2041247, shield: -447689 }], counter: [],
            total_hp: -2041247, total_shield: -2906266, final_hp: 1933775, final_vigour: 0, killed: false
          },
          {
            uid: "1:3363", flags: { effect: true, hit: false, critical: false, block: false, immunity: false, counter: false },
            dodge: true, segments: [], counter: [],
            total_hp: 0, total_shield: 0, final_hp: 100000, final_vigour: 0, killed: false
          },
          {
            uid: "1:3364", flags: { effect: true, hit: true, critical: false, block: false, immunity: false, counter: false },
            dodge: false, segments: [{ hp: -50000, shield: 0 }], counter: [],
            total_hp: -50000, total_shield: 0, final_hp: 0, final_vigour: 0, killed: true
          }
        ],
        bystanders: 6
      }
    };
    const namesSample = {
      team_sides: { "0": "左阵", "1": "右阵" },
      unit_names: {
        "0:3384": "断界终湮·路因加德",
        "1:3361": "万始归终·极",
        "1:3362": "辉金龙皇·阿瑞斯",
        "1:3363": "闪避精灵",
        "1:3364": "被击杀精灵"
      }
    };
    const lines48 = diag.attackLines(rec48, namesSample, (uid) => namesSample.unit_names[uid] || uid);
    const text48 = lines48.map((l) => l.text).join("\n");
    check("attackLines 包含受击段数与生命灵盾",
      text48.includes("受到 2 段攻击") &&
      text48.includes("第 2 段 灵盾吸收 447689、生命 −2041247") &&
      text48.includes("合计 生命 −2041247、灵盾吸收 2906266") &&
      text48.includes("另有 6 位未受击"));
    check("attackLines 1 段攻击合并成一行",
      lines48.some((l) => l.text.includes("受到 1 段攻击：灵盾吸收 2586830，生命不变；结算后生命 3976840")));
    check("attackLines 判定标签（闪避、暴击、击杀）",
      text48.includes("〔暴击〕") &&
      text48.includes("〔闪避〕：闪避，未造成伤害") &&
      text48.includes("〔击杀〕"));

    // 3. 状态给予者前缀 [推断]
    const recInfer = {
      record: 1, kind: "skill", unit: "0:3384",
      changesets: [{
        changeset: 1, phase: "结算后",
        events: [
          { type: "状态出现", subject: "1:3361", buff_id: 100 },
          { type: "状态出现", subject: "0:3384", buff_id: 100 },  // 自身出手，不加
          { type: "状态清除", subject: "1:3361", buff_id: 100 },  // 清除，不加
        ]
      }]
    };
    const inferLines = diag.changesetLines(recInfer, namesSample, (uid) => namesSample.unit_names[uid] || uid);
    check("给予者带 [推断] 前缀", inferLines[0].text.includes("[推断] 左阵「断界终湮·路因加德」 → "));
    check("自身获得状态不带 [推断]", !inferLines[1].text.includes("[推断]"));
    check("清除状态不带 [推断]", !inferLines[2].text.includes("[推断]"));

    const recRepEvent = {
      record: 2, kind: "representer_event", unit: "0:3384",
      changesets: [{
        changeset: 1, phase: "结算后",
        events: [{ type: "状态出现", subject: "1:3361", buff_id: 100 }]
      }]
    };
    const repLines = diag.changesetLines(recRepEvent, namesSample, (uid) => namesSample.unit_names[uid] || uid);
    check("代表事件不带 [推断] 前缀", !repLines[0].text.includes("[推断]"));

    // 4. 状态汇总 statusSummaryLines
    const recSummary = {
      record: 1, kind: "skill", unit: "0:3384",
      changesets: [{
        changeset: 1, phase: "结算后",
        events: [
          { type: "状态出现", subject: "1:3362", buff_id: 30098 },
          { type: "状态清除", subject: "队伍 1 玩家层", buff_id: 200047 },
          { type: "生命", subject: "1:3361", value: -50000, buff_id: 100 },
        ]
      }]
    };
    const summaryNames = {
      team_sides: namesSample.team_sides,
      unit_names: namesSample.unit_names,
      buffer_names: {
        "30098": { name: "召唤通用显示buff", effect: "特效", desc: "动画是空白帧" },
        "200047": { name: "通用-回合开始前召唤契约兽", effect: "增益", desc: "契约兽登场" },
        "100": { name: "减益状态X", effect: "减益", desc: "扣除生命" }
      }
    };
    const sumLines = diag.statusSummaryLines(recSummary, summaryNames, (uid) => summaryNames.unit_names[uid] || uid, false);
    check("状态汇总包含获得、清除与数值",
      sumLines.some((l) => l.kind === "gain" && l.text.includes("获得 ——") && l.text.includes("[推断]")) &&
      sumLines.some((l) => l.kind === "clear" && l.text.includes("清除 ——")) &&
      sumLines.some((l) => l.kind === "value" && l.text.includes("数值 ——") && l.text.includes("−50000")));

    const sumLinesHidden = diag.statusSummaryLines(recSummary, summaryNames, (uid) => summaryNames.unit_names[uid] || uid, true);
    check("隐藏纯特效后汇总不含特效状态", !sumLinesHidden.some((l) => l.text.includes("召唤通用显示buff")));

    const onlyEffectRec = {
      changesets: [{ changeset: 1, events: [{ type: "状态出现", subject: "1:3362", buff_id: 30098 }] }]
    };
    const sumOnlyEffect = diag.statusSummaryLines(onlyEffectRec, summaryNames, (uid) => uid, true);
    check("全部被隐藏时写只有特效变化", sumOnlyEffect[0].text.includes("只有特效变化（已隐藏 1 项）"));

    // 5. t=4 资源条翻译
    const recT4 = {
      record: 2, kind: "representer_event", unit: null, team: 1,
      changesets: [{
        changeset: 1, phase: "结算后",
        events: [
          { type: "变化记录", kind: "buff_state_change", t: 4, subject: "队伍 1 玩家层",
            buff_id: 220486, old: 5, new: 10, delta: 5, max: 14, consumed: false, capped: false },
          { type: "变化记录", kind: "buff_state_change", t: 4, subject: "队伍 1 玩家层",
            buff_id: 220486, old: 14, new: 14, delta: 0, max: 14, consumed: false, capped: true },
          { type: "变化记录", kind: "buff_state_change", t: 4, subject: "队伍 1 玩家层",
            buff_id: 220486, old: 21, new: 0, delta: -21, max: 14, consumed: true, capped: false }
        ]
      }]
    };
    const t4Names = {
      team_sides: { "1": "右阵" },
      buffer_names: { "220486": { name: "灵初黑金昆吾_通灵条" } }
    };
    const linesT4 = diag.changesetLines(recT4, t4Names, (uid) => uid);
    check("t=4 普通变化翻译", linesT4[0].text.includes("5 → 10（+5，显示上限 14）"));
    check("t=4 capped 提示", linesT4[1].text.includes("显示被上限截断，真实值见下一条"));
    check("t=4 通灵消耗翻译", linesT4[2].text.includes("消耗 21 → 0"));

    // 6. 记录头标记：deferred, nearest, exact
    const testRecords = [
      { record: 1, kind: "skill", unit: "0:3384", items: [], changesets: [] },
      { record: 19, kind: "representer_event", team: 1, items: [], changesets: [] },
      { record: 25, kind: "representer_event", team: 0, items: [], changesets: [] },
    ];
    const testLog = [
      { record: 1, type: "普攻" },
      { record: 20, type: "超杀" },
      { record: 20, report_record: 19, type: "通灵" },
      { record: 30, type: "普攻" },
      { record: 1, type: "状态", unit: "0:3384", name: "连携储备", outcome: "added" }
    ];
    const testBox = new StubElement("div");
    const testBuilt = {
      available: true,
      records: testRecords.map((r) => diag.normalizeRecord(r, namesSample)),
      shown: testRecords.map((r) => diag.normalizeRecord(r, namesSample)),
      names: namesSample
    };
    diag.renderDiagnostics(testBox, testBuilt, {
      nameOf: (uid) => namesSample.unit_names[uid] || uid,
      log: testLog,
      locate: (r) => diag.locateRecord(testLog, r)
    });
    const renderedHeads = testBox.querySelectorAll(".diag-head").map((h) => h.textContent);
    check("记录头 exact 不加标记", !renderedHeads[0].includes("在回合末执行") && !renderedHeads[0].includes("就近定位"));
    check("记录头 deferred 加（在回合末执行）", renderedHeads[1].includes("（在回合末执行）"));
    check("记录头 nearest 加（无引擎日志，就近定位）", renderedHeads[2].includes("（无引擎日志，就近定位）"));

    // 7. 引擎预测折叠区
    check("引擎预测折叠区默认折叠且带标记",
      testBox.querySelector(".diag-engine-status") !== null &&
      testBox.textContent.includes("引擎预测的状态变化") &&
      !testBox.querySelector(".diag-engine-status").open);

    // 8. 单位筛选视角转换
    const filterBox = new StubElement("div");
    const built48 = {
      available: true,
      records: [diag.normalizeRecord(rec48, namesSample)],
      shown: [diag.normalizeRecord(rec48, namesSample)],
      names: namesSample
    };
    diag.renderDiagnostics(filterBox, built48, {
      units: [
        { uid: "0:3384", name: "断界终湮·路因加德" },
        { uid: "1:3362", name: "辉金龙皇·阿瑞斯" }
      ],
      nameOf: (uid) => namesSample.unit_names[uid] || uid
    });
    const defenderLines = diag.attackLines(rec48, namesSample, (uid) => namesSample.unit_names[uid] || uid, "1:3362");
    check("单位筛选被打视角显示受到攻击",
      defenderLines.some((l) => l.text.includes("受到 左阵「断界终湮·路因加德」攻击 2 段")));

    // 9. detail 面板攻击与定位信息展示
    const detailOutExact = diag.diagnosticDetail(diag.normalizeRecord(rec48, namesSample), { index: 0, mode: "exact" }, namesSample);
    check("详情面板包含攻击项与已定位",
      detailOutExact["定位"].includes("已定位到日志") &&
      Object.keys(detailOutExact).some((k) => k.startsWith("攻击 → 右阵「辉金龙皇·阿瑞斯」")));

    const detailOutDef = diag.diagnosticDetail(diag.normalizeRecord(recT4, namesSample), { index: 2, mode: "deferred" }, namesSample);
    check("详情面板 deferred 定位说明", detailOutDef["定位"].includes("通灵效果在回合末执行"));
  }

  // ---- 批 3：战斗记录（simrecords.js）纯函数、挂载与定位 ----
  {
    const simrec = await load("simrecords.js");
    const names = { "0:100": "断界终湮·路因加德", "1:200": "白骑士", "1:201": "奈非利塔", "1:202": "殛灭战神·雷" };
    const nameOf = (uid) => names[uid] || uid;
    const effectItem = (extra) => Object.assign(
      { type: "状态获得", unit: "1:200", name: "龙尊权能", giver: "0:100", source: "词条:龙尊觉醒" }, extra || {});
    const snapshot = {
      "0:100": { hp: 200, max_hp: 300, shield: 0, vigour: 50 },
      "1:200": { hp: 0, max_hp: 100, shield: 5, vigour: 120 },
    };
    const records = {
      notes: [],
      records: [
        { index: 0, kind: "start", round: null, team: null, team_turn: null, opener: null, seq_from: 1, seq_to: 2,
          effects: [effectItem()], snapshot: null, unsupported: [] },
        { index: 1, kind: "turn", round: 2, team: 0, team_turn: 3, opener: "通灵立即出手", opener_source: "通灵",
          seq_from: 10, seq_to: 40, immune_count: 1, snapshot,
          pre_effects: [effectItem({ unit: "0:100", name: "连携储备", giver: null, source: "出手" })],
          post_effects: [effectItem({ type: "气势", unit: "0:100", before: 50, after: 30, giver: "0:100" })],
          steps: [{ step: 1, unit: "0:100", skill_id: 207355, skill_kind: "ultimate", from_queue: true, extra: null,
                    team: 0, kind: "skill", seq_from: 11, seq_to: 30,
                    attack: { actor: "0:100", actor_vigour: [-130], actor_final: { hp: 200, vigour: 0 },
                              targets: [{ uid: "1:200", flags: { critical: true }, dodge: false,
                                          segments: [{ hp: -500, shield: 0 }], counter: [], total_hp: -500,
                                          total_shield: 0, final_hp: 0, killed: true }], bystanders: 0 },
                    effects: [effectItem({ phase: "before" }), effectItem({ phase: "after", unit: "1:201" })] },
                  { step: 2, unit: "0:100", skill_id: 107355, skill_kind: "normal", from_queue: false, extra: "连携",
                    team: 0, kind: "skill", seq_from: 31, seq_to: 39,
                    attack: { actor: "0:100", actor_vigour: [], actor_final: null,
                              targets: [{ uid: "1:202", flags: {}, dodge: false, segments: [{ hp: -10, shield: 0 }],
                                          counter: [], total_hp: -10, total_shield: 0, final_hp: 0, killed: false }],
                              bystanders: 0 },
                    effects: [] }],
          unsupported: [] },
      ],
    };
    check("simrecords 标题含完整回合与原因",
      simrec.recordTitle(records.records[1], {}, nameOf).includes("大回合 2") &&
      simrec.recordTitle(records.records[1], {}, nameOf).includes("左阵第 3 个完整回合") &&
      simrec.recordTitle(records.records[1], {}, nameOf).includes("通灵后立即出手") &&
      simrec.recordTitle(records.records[1], {}, nameOf).includes("超杀") &&
      simrec.recordTitle(records.records[1], {}, nameOf).includes("免疫 1"));
    check("simrecords 常规完整回合写常规",
      simrec.recordTitle(Object.assign({}, records.records[1], { opener: "regular", immune_count: 0 }), {}, nameOf)
        .includes("（常规）"));

    const mergedItem = effectItem({ merged: true, units: ["1:200", "1:201", "1:202"], targets: ["1:200", "1:201", "1:202"] });
    const mergedLines = simrec.effectLines([mergedItem], {}, nameOf, {});
    check("simrecords 合并行", mergedLines.length === 1 && mergedLines[0].text.includes("（3 位）") &&
      mergedLines[0].text.includes("白骑士") && mergedLines[0].text.includes("奈非利塔"));
    const noGiver = effectItem(); delete noGiver.giver;               // 旧日志：整个键缺失
    const sysLines = simrec.effectLines([effectItem({ giver: null }), noGiver], {}, nameOf, {});
    check("simrecords 系统显示", sysLines[0].text.startsWith("系统 → ") && sysLines[1].text.startsWith("未记录 → "));
    const legacyLines = simrec.effectLines([effectItem()], {}, nameOf, {});
    check("simrecords 有给予者时写名字", legacyLines[0].text.startsWith("断界终湮·路因加德 → "));
    const hiddenLines = simrec.effectLines([effectItem(), effectItem({ type: "计数", unit: "0:100", name: "龙魂", before: 0, after: 1, giver: null })],
      {}, nameOf, { hideCounts: true });
    check("simrecords 隐藏计数只留一项", hiddenLines.length === 1 && !hiddenLines[0].text.includes("龙魂"));
    check("simrecords 默认隐藏计数（规格 3.1）",
      simrec.readFilters().hideCounts === true && simrec.readFilters().onlyImmune === false &&
      simrec.readFilters().hideSystem === false);
    const countRecord = Object.assign({}, records.records[1], {
      pre_effects: [effectItem({ type: "计数", unit: "0:100", name: "格挡之力", before: 0, after: 228, giver: null })] });
    const countHost = new StubElement("div");
    simrec.renderSimRecords(countHost, { notes: [], records: [countRecord] }, { nameOf, filters: {} });
    check("simrecords 默认视图不显示计数行", !countHost.textContent.includes("格挡之力") &&
      countHost.textContent.includes("已隐藏 1 项计数"));

    // 试用回放交换左右：按 teamSides 写阵营；不传时恢复队 0 = 左阵
    const swapHost = new StubElement("div");
    simrec.renderSimRecords(swapHost, { notes: [], records: [records.records[1]] },
      { nameOf, filters: {}, teamSides: { "0": "右阵", "1": "左阵" } });
    const plainHost = new StubElement("div");
    simrec.renderSimRecords(plainHost, { notes: [], records: [records.records[1]] }, { nameOf, filters: {} });
    const swapTeam = records.records[1].team;
    check("simrecords 按 teamSides 写阵营", swapHost.textContent.includes(swapTeam === 0 ? "右阵第" : "左阵第") &&
      plainHost.textContent.includes(swapTeam === 0 ? "左阵第" : "右阵第"));

    const snapLines = simrec.snapshotLines({ snapshot }, {}, nameOf);
    check("simrecords 快照行", snapLines.length === 2 && snapLines[0].text.includes("生命 200/300") &&
      snapLines[0].text.includes("灵盾 0") && snapLines[0].text.includes("气势 50") &&
      simrec.snapshotLines({ snapshot: { "0:100": { hp: null, max_hp: null, shield: null, vigour: null } } }, {}, nameOf)[0].text.includes("—"));

    const simrecHost = new StubElement("div");
    const picked = [];
    simrec.renderSimRecords(simrecHost, records, {
      nameOf, units: [{ uid: "0:100", name: "断界终湮·路因加德" }, { uid: "1:200", name: "白骑士" }],
      onSelect: (sel) => picked.push(sel),
    });
    check("simrecords 挂载与切换条", simrecHost.querySelector(".simrec") !== null &&
      simrecHost.textContent.includes("大回合 2") && simrecHost.textContent.includes("断界终湮·路因加德 超杀"));
    check("simrecords 攻击结算沿用诊断行样式",
      simrecHost.querySelector(".diag-attack-head") !== null && simrecHost.textContent.includes("→ 1 位目标") &&
      simrecHost.textContent.includes("〔击杀〕"));
    check("simrecords 渲染不使用 innerHTML 注入", simrecHost.innerHTML.indexOf("<img") < 0);
    const stepNode = simrecHost.querySelector(".simrec-step");
    if (stepNode) stepNode.dispatchEvent({ type: "click" });
    check("simrecords 点步骤精确跳步骤末尾", picked.length === 1 && picked[0].seq === 30 && picked[0].kind === "step");
    const turnNode = simrecHost.querySelectorAll(".simrec").find((node) => node.textContent.includes("大回合 2"));
    const headNode = turnNode && turnNode.querySelector(".simrec-head");
    if (headNode) headNode.dispatchEvent({ type: "click" });
    check("simrecords 点记录精确跳记录末尾", picked.length === 2 && picked[1].seq === 40 && picked[1].kind === "record");
    const snapNode = simrecHost.querySelector(".simrec-snapshot");
    check("simrecords 展开后有快照区", snapNode !== null && snapNode.textContent.includes("200/300"));

    // 单位筛选：只渲染与该 uid 相关的记录（起始记录的单位是对方），标题带筛选说明
    const filterHost = new StubElement("div");
    simrec.renderSimRecords(filterHost, records, { nameOf, units: [{ uid: "0:100", name: "断界终湮·路因加德" }], filters: { unit: "0:100" } });
    check("simrecords 单位筛选生效", filterHost.textContent.includes("（只看 断界终湮·路因加德") &&
      filterHost.querySelectorAll(".simrec").length === 1 &&
      filterHost.querySelectorAll(".simrec")[0].textContent.includes("大回合 2"));
    check("simrecords 单位筛选口径写进界面", filterHost.textContent.includes("（按作用对象筛选，不含给予者）"));

    // 「只看有免疫」筛选（规格 3.3：记录列表可按「有免疫」筛选）
    const immuneRec = Object.assign({}, records.records[1], { index: 2, team_turn: 4, immune_count: 2 });
    const immuneRecordSet = { notes: [], records: [records.records[0], immuneRec] };
    const immuneHost = new StubElement("div");
    simrec.renderSimRecords(immuneHost, immuneRecordSet, { nameOf, filters: { onlyImmune: true } });
    check("simrecords 只看有免疫", immuneHost.querySelectorAll(".simrec").length === 1 &&
      immuneHost.textContent.includes("大回合 2") && immuneHost.textContent.includes("只看有免疫"));
    const immuneToggle = immuneHost.querySelectorAll(".simrec-filter-bar input")[2];
    if (immuneToggle) {
      immuneToggle.checked = false;
      immuneToggle.dispatchEvent({ type: "change", target: immuneToggle });
    }
    check("simrecords 关掉只看有免疫后全显示", immuneHost.querySelectorAll(".simrec").length === 2);

    // 旧日志降级提示与隐藏系统效果
    const legacyHost = new StubElement("div");
    simrec.renderSimRecords(legacyHost, Object.assign({}, records, { notes: ["旧日志：完整回合边界近似", "旧日志：没有给予者记录"] }),
      { nameOf, filters: { hideSystem: true } });
    check("simrecords 旧日志降级提示", legacyHost.textContent.includes("完整回合边界近似"));
    check("simrecords 隐藏系统效果", legacyHost.textContent.includes("已隐藏") &&
      !legacyHost.querySelectorAll(".simrec").find((n) => n.textContent.includes("大回合 2"))
        .textContent.includes("系统 →"));

    check("simrecords 空记录不崩", (() => {
      const emptyHost = new StubElement("div");
      simrec.renderSimRecords(emptyHost, { records: [], notes: [] }, {});
      return emptyHost.textContent.includes("没有战斗记录");
    })());

    // 新事件类型不影响九宫格折叠（模拟回放默认隐藏三个新事件类型）
    const foldUnits = [{ uid: "0:1", name: "甲", initial: { max_hp: 100, hp: 100, vigour: 50 } }];
    const foldBase = [{ type: "开战", seq: 1 }, { type: "伤害", target: "0:1", hp_after: 60, value: 40, seq: 2 },
      { type: "状态", unit: "0:1", name: "免疫", seq: 3 }];
    const foldWithMarkers = [{ type: "完整回合开始", team: 0, team_turn: 1, seq: 1 }, { type: "开战", seq: 2 },
      { type: "伤害", target: "0:1", hp_after: 60, value: 40, seq: 3 },
      { type: "完整回合结束", team: 0, team_turn: 1, seq: 4 }, { type: "状态", unit: "0:1", name: "免疫", seq: 5 },
      { type: "出手结束", actor: "0:1", seq: 6 }];
    const foldA = JSON.stringify(state.foldState(foldUnits, foldBase, 1));
    const foldB = JSON.stringify(state.foldState(foldUnits, foldWithMarkers, 2));
    check("新事件类型不影响九宫格折叠", foldA === foldB && foldA.includes('"hp":60'));

    const simTimelineHost = new StubElement("div");
    replayMod.mountReplay(simTimelineHost, {
      battle_id: "模拟", units: foldUnits, checks: [], damage_samples: [],
      sim_records: { records: [records.records[1]], notes: [] },
      log: foldWithMarkers,
    }, { simulated: true });
    check("有 sim_records 时模拟回放显示战斗记录视图",
      simTimelineHost.querySelector(".simrec-switch") !== null && simTimelineHost.querySelector(".simrec") !== null);
    // 切到「原始事件」看时间轴：记录区隐藏、时间轴显示（stub 的 style.cssText 由 util.el 的 style 分支写入）
    const rawBtn = simTimelineHost.querySelectorAll(".simrec-switch button").find((b) => b.textContent === "原始事件");
    if (rawBtn) rawBtn.dispatchEvent({ type: "click" });
    const recPane = simTimelineHost.querySelector(".simrec-pane");
    const rawPane = simTimelineHost.querySelector(".timeline") && simTimelineHost.querySelector(".timeline").parentNode;
    check("切换到原始事件显示时间轴", !!rawPane && rawPane.style.display !== "none" &&
      !!recPane && recPane.style.display === "none" && rawBtn.className.includes("active"));
    // 时间轴只渲染当前下标前后两组：模拟回放里三组记录边界标记整个不出现在列表里
    // （列表里唯一还能看到「完整回合开始」的是 timeline.select 选中的当前事件本身，那是既有行为）
    const simListText = simTimelineHost.querySelector(".timeline").textContent;
    const simEventCount = simTimelineHost.querySelectorAll(".timeline .event").length;
    const realTimelineHost = new StubElement("div");
    replayMod.mountReplay(realTimelineHost, { battle_id: "真实", units: foldUnits, checks: [], damage_samples: [], log: foldWithMarkers }, {});
    const realTimelineText = realTimelineHost.querySelector(".timeline").textContent;
    const realEventCount = realTimelineHost.querySelectorAll(".timeline .event").length;
    check("模拟回放默认隐藏三个新事件类型",
      !simListText.includes("完整回合结束") && !simListText.includes("出手结束") &&
      realTimelineText.includes("完整回合开始") && realTimelineText.includes("出手结束") &&
      simEventCount === 4 && realEventCount === 6);
    // 修正 5：列表里有三个新事件类型的复选框，取消勾选后能显示出来
    // （当前选中事件无论是否隐藏都会绘制，所以先选中最后一个事件再验证复选框）
    const filterBoxes = simTimelineHost.querySelectorAll("input[type=checkbox]");
    const markerBox = filterBoxes.find((box) => box.parentNode && box.parentNode.textContent.trim() === "完整回合开始");
    check("时间轴复选框含三个新事件类型", !!markerBox &&
      filterBoxes.some((box) => box.parentNode && box.parentNode.textContent.trim() === "出手结束") &&
      markerBox.checked === true);
    const visibleEvents = simTimelineHost.querySelectorAll(".timeline .event");
    const lastEvent = visibleEvents.find((node) => node.getAttribute("data-i") === "4") ||
      visibleEvents[visibleEvents.length - 1];
    if (lastEvent) lastEvent.dispatchEvent({ type: "click" });
    const beforeUncheck = simTimelineHost.querySelectorAll(".timeline .event").length;
    if (markerBox) {
      markerBox.checked = false;
      markerBox.dispatchEvent({ type: "change", target: markerBox });
    }
    const shownAfterUncheck = simTimelineHost.querySelectorAll(".timeline .event");
    check("取消隐藏后记录边界标记能显示",
      beforeUncheck === 3 && shownAfterUncheck.length === 4 &&
      shownAfterUncheck.some((node) => node.getAttribute("data-i") === "0") &&
      shownAfterUncheck.find((node) => node.getAttribute("data-i") === "0").textContent.includes("完整回合开始"));
    if (markerBox) {
      markerBox.checked = true;
      markerBox.dispatchEvent({ type: "change", target: markerBox });
    }
    check("重新勾选后又隐藏", simTimelineHost.querySelectorAll(".timeline .event").length === 3 &&
      !simTimelineHost.querySelector(".timeline").textContent.includes("完整回合开始"));
    // 真实重放的复选框列表不变（不含三个新类型）
    const realFilterLabels = realTimelineHost.querySelectorAll("input[type=checkbox]")
      .map((box) => box.parentNode.textContent.trim());
    check("真实重放的时间轴复选框仍是原 5 项", realFilterLabels.length === 5 &&
      !realFilterLabels.includes("完整回合开始"));

    const noRecordsHost = new StubElement("div");
    replayMod.mountReplay(noRecordsHost, {
      battle_id: "旧运行", units: foldUnits, checks: [], damage_samples: [], log: foldBase,
      sim_records: null, sim_records_note: "缺少 input.json，无法生成战斗记录",
    }, { simulated: true });
    check("没有 sim_records 时显示降级说明", noRecordsHost.textContent.includes("缺少 input.json") &&
      noRecordsHost.querySelector(".simrec-switch") === null);

    // 修正 1：真实重放页（没有 simulated、没有 sim_records）不能多出空框
    const realPageHost = new StubElement("div");
    replayMod.mountReplay(realPageHost, { battle_id: "真实", units: foldUnits, checks: [], damage_samples: [], log: foldBase }, {});
    check("真实重放页没有多余的战斗记录空框",
      realPageHost.querySelector(".simrec-pane") === null && realPageHost.querySelector(".simrec-note-box") === null &&
      realPageHost.querySelector(".simrec-switch") === null);

    // 修正 4：服务端技能名经 mountReplay 传到记录视图（有名称写「超杀「名」(号)」）
    const namedUnits = foldUnits.concat([{ uid: "0:100", name: "断界终湮·路因加德" }, { uid: "1:200", name: "白骑士" }]);
    const namedHost = new StubElement("div");
    const namedLog = foldWithMarkers.concat([{ type: "伤害", target: "0:1", hp_after: 10, value: 50, seq: 7 }]);
    replayMod.mountReplay(namedHost, {
      battle_id: "技能名", units: namedUnits, checks: [], damage_samples: [], log: namedLog,
      sim_records: { records: [records.records[1]], notes: [] },
      sim_records_skill_names: { "207355": "唤梦之渎" },
    }, { simulated: true });
    check("simrecords 服务端技能名写进标题与步骤",
      namedHost.textContent.includes("断界终湮·路因加德 超杀「唤梦之渎」(207355)") &&
      namedHost.textContent.includes("1. 断界终湮·路因加德 超杀「唤梦之渎」(207355)"));
    const unnamedHost = new StubElement("div");
    replayMod.mountReplay(unnamedHost, {
      battle_id: "无技能名", units: namedUnits, checks: [], damage_samples: [], log: namedLog,
      sim_records: { records: [records.records[1]], notes: [] },
    }, { simulated: true });
    check("simrecords 缺技能名时退回技能号", unnamedHost.textContent.includes("超杀 207355") &&
      !unnamedHost.textContent.includes("（207355）"));

    // localStorage 键：视图 / 开关 / 单位筛选（读写都包 try/catch）
    {
      const storage = new Map();
      const origStorage = globalThis.localStorage;
      globalThis.localStorage = {
        getItem: (k) => (storage.has(k) ? storage.get(k) : null),
        setItem: (k, v) => storage.set(k, String(v)),
      };
      simrec.saveView("raw");
      simrec.saveFilters({ hideCounts: true, hideSystem: false, onlyImmune: true });
      simrec.saveUnit("1:200");
      check("simrecords 键名与取值", storage.get("aoqi-simrec-view") === "raw" &&
        storage.get("aoqi-simrec-filters") === '{"hideCounts":true,"hideSystem":false,"onlyImmune":true}' &&
        storage.get("aoqi-simrec-unit") === "1:200");
      check("simrecords 读回", simrec.readView() === "raw" && simrec.readUnit() === "1:200" &&
        simrec.readFilters().hideCounts === true && simrec.readFilters().hideSystem === false &&
        simrec.readFilters().onlyImmune === true);
      storage.set("aoqi-simrec-view", "unknown");
      storage.set("aoqi-simrec-filters", "{坏 JSON");
      check("simrecords 坏值降级", simrec.readView() === "records" && simrec.readFilters().hideCounts === true &&
        simrec.readFilters().onlyImmune === false);
      // 记忆的视图在挂载时生效
      storage.set("aoqi-simrec-view", "raw");
      const rememberedHost = new StubElement("div");
      replayMod.mountReplay(rememberedHost, {
        battle_id: "模拟", units: foldUnits, checks: [], damage_samples: [], log: foldWithMarkers,
        sim_records: { records: [records.records[1]], notes: [] },
      }, { simulated: true });
      check("simrecords 记住上次视图", rememberedHost.querySelector(".simrec-pane").style.display === "none");
      // localStorage 抛错时不崩溃
      globalThis.localStorage = {
        getItem: () => { throw new Error("SecurityError"); },
        setItem: () => { throw new Error("SecurityError"); },
      };
      let storageErr = null;
      try {
        simrec.readFilters();
        simrec.readView();
        simrec.readUnit();
        simrec.saveView("records");
        simrec.saveFilters({});
        simrec.saveUnit("");
        replayMod.mountReplay(new StubElement("div"), {
          battle_id: "模拟", units: foldUnits, checks: [], damage_samples: [], log: foldWithMarkers,
          sim_records: { records: [records.records[1]], notes: [] },
        }, { simulated: true });
      } catch (e) { storageErr = e; }
      check("simrecords localStorage 抛错不崩溃", storageErr === null);
      globalThis.localStorage = origStorage;
    }
  }

  // ---- 批 4：协议诊断按完整回合折叠（groupDiagnosticTurns / turnTitle / renderDiagnostics） ----
  {
    // 造 4 组：开战结算（start）、左阵第 1 个完整回合（前置代表事件 + 2 步）、右阵第 2 个完整回合（额外）、大回合 1 结算
    const diagRecord = (record, extra) => Object.assign({
      record, kind: "skill", unit: "0:1", team: 0, skillId: null, executeBufferId: null,
      round: 1, playerRound: 1, regular: true, attack: null,
      items: [{ label: "判定维度", value: "作用对象 1 位" }],
      changesets: [{ changeset: 1, phase: "结算后", events: [{ type: "状态出现", subject: "1:2", buff_id: 30098 }] }],
      unbatched: [], displayBuffs: [], identityChanges: [], dimensions: null, dimensionsSummary: null,
      ses: null, locateHint: null, hasItems: true,
    }, extra || {});
    const representer = (record, team, round, pre) => diagRecord(record, {
      kind: "representer_event", unit: null, team, round, playerRound: null, regular: null,
      executeBufferId: pre, changesets: [], items: [],
    });
    const turnRecords = [
      representer(1, 0, 1, 200047),
      diagRecord(2, { unit: "0:100", team: 0, playerRound: 1, round: 1, regular: true, skillId: 206510 }),
      diagRecord(3, { unit: "0:100", team: 0, playerRound: 1, round: 1, regular: true,
        attack: { actor: "0:100", actor_final: { hp: 800, vigour: 0 },
          targets: [{ uid: "1:200", flags: { critical: true, immunity: true }, dodge: false,
            segments: [{ hp: -100, shield: 0 }], final_hp: 0, killed: true }] } }),
      representer(4, 0, 1, 200047),
      representer(5, 1, 1, 200047),
      diagRecord(6, { unit: "1:200", team: 1, playerRound: 2, round: 1, regular: false, skillId: 107001,
        attack: { actor: "1:200", actor_final: { hp: 0, vigour: 12 }, targets: [] } }),
      representer(7, 1, 1, 200047),
      representer(8, 1, 1, 200047),
    ];
    const groups = diag.groupDiagnosticTurns(turnRecords);
    check("诊断分组：开战/完整回合/大回合结算",
      groups.length === 5 && groups[0].kind === "start" && groups[1].kind === "turn" &&
      groups[2].kind === "round" && groups[3].kind === "turn" && groups[4].kind === "round" &&
      groups[4].records.map((r) => r.record).join(",") === "7,8");
    check("诊断分组：同方同 pr 连续合并成一条完整回合",
      groups[1].team === "0" && groups[1].playerRound === 1 && groups[1].steps.length === 2 &&
      groups[1].firstRecord === 2 && groups[1].lastRecord === 3);
    check("诊断分组：代表事件紧接同方出手时并入前置",
      groups[3].pre.length === 1 && groups[3].pre[0].record === 5 && groups[3].records.length === 2 &&
      groups[3].firstRecord === 5 && groups[3].lastRecord === 6);
    check("诊断分组：代表事件后接另一方成大回合结算",
      groups[2].kind === "round" && groups[2].round === 1 && groups[2].records.length === 1 &&
      groups[2].firstRecord === 4 && groups[2].lastRecord === 4);
    check("诊断分组：开战前代表事件成开战结算",
      groups[0].kind === "start" && groups[0].records.length === 1 && groups[0].pre[0].record === 1);

    // 修正规则 1/3：同方代表事件后紧跟**同方新回合**（pr 不同）时进新回合的 pre，旧回合不变
    const newTurnRecords = [
      diagRecord(1, { unit: "1:300", team: 1, playerRound: 2, round: 2, regular: true, skillId: 207560 }),
      representer(2, 1, 2, 200047),
      diagRecord(3, { unit: "1:300", team: 1, playerRound: 3, round: 2, regular: false, skillId: 107561 }),
      diagRecord(4, { unit: "1:300", team: 1, playerRound: 3, round: 2, regular: false, skillId: 107561 }),
    ];
    const newTurnGroups = diag.groupDiagnosticTurns(newTurnRecords);
    check("诊断分组修正：同方代表事件后接同方新回合进新回合 pre",
      newTurnGroups.length === 2 &&
      newTurnGroups[0].kind === "turn" && newTurnGroups[0].playerRound === 2 &&
      newTurnGroups[0].records.length === 1 && newTurnGroups[0].pre.length === 0 &&
      newTurnGroups[1].kind === "turn" && newTurnGroups[1].playerRound === 3 &&
      newTurnGroups[1].pre.map((r) => r.record).join(",") === "2" &&
      newTurnGroups[1].steps.map((r) => r.record).join(",") === "3,4" &&
      newTurnGroups[1].firstRecord === 2 && newTurnGroups[1].lastRecord === 4 &&
      newTurnGroups[1].regular === false);

    // 修正规则 1/2：双方交替的连续代表事件不被切开——开战前整段成一条开战结算
    const alternatingStart = [
      representer(1, 1, 1, 200047),
      representer(2, 0, 1, 200048),
      representer(3, 1, 1, 200047),
      representer(4, 0, 1, 200048),
      diagRecord(5, { unit: "1:200", team: 1, playerRound: 1, round: 1, regular: true, skillId: 207560 }),
    ];
    const altStartGroups = diag.groupDiagnosticTurns(alternatingStart);
    check("诊断分组修正：交替代表事件合成一条开战结算",
      altStartGroups.length === 2 && altStartGroups[0].kind === "start" &&
      altStartGroups[0].records.map((r) => r.record).join(",") === "1,2,3,4" &&
      altStartGroups[1].kind === "turn" && altStartGroups[1].pre.length === 0 &&
      altStartGroups[1].records.map((r) => r.record).join(",") === "5");

    // 修正规则 4：段末与下一条出手同方的部分进 pre，其余前部按大回合号成结算组
    const splitRecords = [
      diagRecord(1, { unit: "1:300", team: 1, playerRound: 1, round: 1, regular: true, skillId: 207560 }),
      representer(2, 0, 2, 200047),
      representer(3, 1, 3, 200048),
      representer(4, 0, 2, 200047),
      diagRecord(5, { unit: "1:300", team: 1, playerRound: 1, round: 1, regular: true, skillId: 207560 }),
    ];
    const splitGroups = diag.groupDiagnosticTurns(splitRecords);
    check("诊断分组修正：段末同方部分进 pre、其余前部成大回合结算",
      splitGroups.length === 4 &&
      splitGroups[0].kind === "turn" && splitGroups[0].playerRound === 1 &&
      splitGroups[0].records.map((r) => r.record).join(",") === "1,5" &&
      splitGroups[1].kind === "round" && splitGroups[1].round === 2 &&
      splitGroups[1].records.map((r) => r.record).join(",") === "2" &&
      splitGroups[2].kind === "round" && splitGroups[2].round === 3 &&
      splitGroups[2].records.map((r) => r.record).join(",") === "3" &&
      splitGroups[3].kind === "round" && splitGroups[3].round === 2 &&
      splitGroups[3].records.map((r) => r.record).join(",") === "4");
    // 交替的同大回合号部分合成一条结算组
    const settleRecords = [
      diagRecord(1, { unit: "1:300", team: 1, playerRound: 1, round: 1, regular: true, skillId: 207560 }),
      representer(2, 0, 2, 200047),
      representer(3, 1, 2, 200048),
      representer(4, 0, 2, 200047),
      representer(5, 1, 3, 200048),
      representer(6, 0, 4, 200047),
      representer(7, 1, 2, 200048),
      diagRecord(8, { unit: "1:300", team: 1, playerRound: 2, round: 2, regular: true, skillId: 207560 }),
    ];
    const settleGroups = diag.groupDiagnosticTurns(settleRecords);
    check("诊断分组修正：没有同方后缀时整段按大回合号成结算组",
      settleGroups.length === 5 &&
      settleGroups[1].kind === "round" && settleGroups[1].round === 2 &&
      settleGroups[1].records.map((r) => r.record).join(",") === "2,3,4" &&
      settleGroups[2].kind === "round" && settleGroups[2].round === 3 &&
      settleGroups[3].kind === "round" && settleGroups[3].round === 4 &&
      settleGroups[4].kind === "turn" && settleGroups[4].steps.map((r) => r.record).join(",") === "8");

    // 缺完整回合信息（键在但值全空）的旧记录 → 每条 flat，保持原平铺顺序
    const flatGroups = diag.groupDiagnosticTurns([
      diagRecord(1, { playerRound: null }), diagRecord(2, { playerRound: null })]);
    check("诊断分组：缺完整回合字段退回 flat",
      flatGroups.length === 2 && flatGroups.every((g) => g.kind === "flat") &&
      flatGroups[0].records[0].record === 1 && flatGroups[1].records[0].record === 2);

    const cfgNames = {
      team_sides: { "0": "左阵", "1": "右阵" }, unit_names: { "0:100": "超凡无双·超能", "1:200": "白骑士" },
      skill_names: { "206510": "天雷破" }, buffer_names: { "200047": { name: "召唤契约兽" } },
    };
    const cfgNameOf = (uid) => cfgNames.unit_names[uid] || uid;
    const turnTitleText = diag.turnTitle(groups[3], cfgNames, cfgNameOf);
    const firstTitle = diag.turnTitle(groups[1], cfgNames, cfgNameOf);
    check("诊断标题：常规完整回合含阵营/步数/目标/免疫",
      firstTitle.includes("大回合 1") && firstTitle.includes("左阵（队伍 0）第 1 个完整回合") &&
      firstTitle.includes("（常规）") && firstTitle.includes("超凡无双·超能 超杀「天雷破」(206510)") &&
      firstTitle.includes("，＋额外出手 1 次") && !firstTitle.includes("目标") &&
      firstTitle.includes("免疫 1") &&
      turnTitleText.includes("右阵（队伍 1）第 2 个完整回合") &&
      turnTitleText.includes("（额外完整回合，前置：代表事件「召唤契约兽」）") &&
      turnTitleText.includes("白骑士 普攻(107001)") && !turnTitleText.includes("免疫"));
    check("诊断标题：免疫数按全部步骤的免疫目标计",
      diag.turnTitle(groups[1], cfgNames, cfgNameOf).includes("免疫 1") && !turnTitleText.includes("免疫"));
    check("诊断标题：开战与大回合结算不带 #N 前缀与定位提示",
      diag.turnTitle(groups[0], cfgNames, cfgNameOf) === "开战结算　1 项" &&
      diag.turnTitle(groups[2], cfgNames, cfgNameOf) === "大回合 1 结算　1 项");
    check("诊断标题：没有 team_sides 时阵营与「第」之间有空格",
      diag.turnTitle(groups[1], { unit_names: cfgNames.unit_names }, cfgNameOf)
        .includes("队伍 0 第 1 个完整回合"));
    check("诊断标题：缺技能名退回技能号",
      diag.turnTitle(groups[1], { unit_names: cfgNames.unit_names }, cfgNameOf).includes("超杀「天雷破」(206510)") === false &&
      diag.turnTitle(groups[1], { unit_names: cfgNames.unit_names }, cfgNameOf).includes("超杀(206510)"));
    check("诊断步骤小标题：按规格 4.2 的写法",
      diag.stepTitle(turnRecords[1], 1, cfgNames, cfgNameOf) === "1. 超凡无双·超能 超杀「天雷破」(206510)" &&
      diag.stepTitle(turnRecords[5], 2, cfgNames, cfgNameOf) === "2. 白骑士 普攻(107001)" &&
      diag.stepTitle(turnRecords[5], 1, { unit_names: {} }, () => "甲") === "1. 甲 普攻(107001)");
    const diagLog = [{ record: 1, type: "开战" }, { record: 3, type: "超杀" }, { record: 6, type: "普攻" }];
    const selected = [];
    const builtGroups = {
      available: true, empty: false, note: "结构化协议诊断", label: diag.OBSERVATION_LABEL,
      dimensionsNote: "维度说明", counts: {}, attackNote: null,
      records: turnRecords, shown: turnRecords, names: cfgNames,
    };
    const groupBox = new StubElement("div");
    let groupErr = null;
    try {
      diag.renderDiagnostics(groupBox, builtGroups, {
        nameOf: cfgNameOf, units: [{ uid: "0:100", name: "超凡无双·超能" }], log: diagLog,
        locate: (record) => diag.locateRecord(diagLog, record),
        onSelect: (rec, loc) => selected.push([rec ? rec.record : null, loc ? loc.mode : null]),
      });
    } catch (e) { groupErr = e; }
    const groupCards = groupBox.querySelectorAll(".diag");
    // 折叠可见性交给 details.open（stub 不做 CSS 隐藏，所以断言结构与 open 状态）
    check("诊断折叠：折叠时概览给出一行标题与免疫计数",
      groupErr === null && groupCards.length === 5 &&
      groupBox.querySelectorAll(".diag-group").every((d) => d.open !== true) &&
      groupBox.textContent.includes("左阵（队伍 0）第 1 个完整回合") && groupBox.textContent.includes("免疫 1"));
    const firstDetails = groupBox.querySelectorAll(".diag-group")[1];
    check("诊断折叠：明细在默认关闭的 details 里",
      firstDetails.open !== true && firstDetails.querySelectorAll(".diag-step").length === 2 &&
      firstDetails.querySelector(".diag-final") !== null &&
      groupBox.querySelectorAll(".diag-step").length === 3);
    firstDetails.open = true;
    firstDetails.dispatchEvent({ type: "toggle" });
    check("诊断折叠：展开后有步骤小标题与结算后",
      groupBox.textContent.includes("1. 超凡无双·超能 超杀「天雷破」(206510)") &&
      groupBox.textContent.includes("2. 超凡无双·超能") &&
      groupBox.textContent.includes("结算后：左阵「超凡无双·超能」 生命 800") &&
      groupBox.textContent.includes("右阵「白骑士」 生命 0〔阵亡〕") &&
      firstDetails.querySelectorAll(".diag-final").length === 1);
    check("诊断折叠：展开后有步骤小标题与结算后",
      groupBox.textContent.includes("1. 超凡无双·超能 超杀「天雷破」(206510)") &&
      groupBox.textContent.includes("2. 超凡无双·超能") &&
      groupBox.textContent.includes("结算后：左阵「超凡无双·超能」 生命 800") &&
      groupBox.textContent.includes("右阵「白骑士」 生命 0〔阵亡〕") &&
      firstDetails.querySelectorAll(".diag-final").length === 1);
    check("诊断折叠：组标题不带 #N 前缀与定位提示",      !groupBox.textContent.includes("（无引擎日志，就近定位）") &&
      !groupBox.querySelectorAll(".diag-title")[2].textContent.includes("#") &&
      groupBox.querySelectorAll(".diag-records")[1].textContent.includes("#2～#3"));
    const extraDetails = groupBox.querySelectorAll(".diag-group")[3];
    extraDetails.open = true;
    extraDetails.dispatchEvent({ type: "toggle" });
    check("诊断折叠：并入的前置代表事件在「完整回合开始前」小节",
      groupBox.textContent.includes("完整回合开始前") && groupBox.textContent.includes("代表事件「召唤契约兽」"));
    // t8 L2：分组视图的步骤标题也要能看出「额外出手」（record 6 是 fbs 缺省那条，
    // 组 3 的 steps 只有它）；但 stepTitle 本身仍是规格 4.2 的精确格式（见 1253-1255 行断言）。
    check("诊断折叠：分组视图的步骤标题标出额外出手",
      groupBox.textContent.includes("1. 白骑士 普攻(107001)　（额外出手）"));

    // 点组标题 → 定位到组最后一条记录；点步骤 → 定位到该步骤
    selected.length = 0;
    groupCards[1].dispatchEvent({ type: "click" });
    check("诊断折叠：点组标题定位到组末记录",
      selected.length === 1 && selected[0][0] === 3 && selected[0][1] === "exact");
    selected.length = 0;
    groupBox.querySelectorAll(".diag-step")[0].dispatchEvent({ type: "click" });
    check("诊断折叠：点步骤定位到该步骤", selected.length === 1 && selected[0][0] === 2);

    // 单位筛选：按组判断（组内任一条涉及该单位）
    const closeGroup = (node) => {
      node.open = false;
      node.dispatchEvent({ type: "toggle" });
    };
    groupBox.querySelectorAll(".diag-group").forEach(closeGroup);
    const unitSelectBox = groupBox.querySelector(".diag-unit-select");
    unitSelectBox.value = "1:200";
    unitSelectBox.dispatchEvent({ type: "change", target: unitSelectBox });
    check("诊断折叠：单位筛选按组", groupBox.querySelectorAll(".diag").length === 2 &&
      groupBox.textContent.includes("右阵（队伍 1）第 2 个完整回合") &&
      groupBox.textContent.includes("左阵（队伍 0）第 1 个完整回合") &&
      !groupBox.textContent.includes("大回合 1 结算"));
    unitSelectBox.value = "";
    unitSelectBox.dispatchEvent({ type: "change", target: unitSelectBox });
    check("诊断折叠：取消单位筛选恢复全部组", groupBox.querySelectorAll(".diag").length === 5);

    // 只看有免疫（localStorage 键 aoqi-diag-only-immune）
    const onlyImmuneBox = groupBox.querySelectorAll(".diag-filter-bar input")[1];
    onlyImmuneBox.checked = true;
    onlyImmuneBox.dispatchEvent({ type: "change", target: onlyImmuneBox });
    check("诊断折叠：只看有免疫", groupBox.querySelectorAll(".diag").length === 1 &&
      groupBox.textContent.includes("免疫 1") && !groupBox.textContent.includes("开战结算"));
    onlyImmuneBox.checked = false;
    onlyImmuneBox.dispatchEvent({ type: "change", target: onlyImmuneBox });
    check("诊断折叠：取消只看有免疫恢复全部组", groupBox.querySelectorAll(".diag").length === 5);

    // 全部展开 / 全部收起
    const foldButtons = groupBox.querySelectorAll("button.diag-fold-all");
    check("诊断折叠：有全部展开与全部收起按钮", foldButtons.length === 2);
    foldButtons[0].dispatchEvent({ type: "click" });
    check("诊断折叠：全部展开", groupBox.querySelectorAll(".diag-group").every((d) => d.open === true));
    foldButtons[1].dispatchEvent({ type: "click" });
    check("诊断折叠：全部收起", groupBox.querySelectorAll(".diag-group").every((d) => d.open === false));
    check("诊断折叠：不使用 innerHTML", groupBox.innerHTML.indexOf("<img") < 0);
  }

  // ---- 浏览器自检页：抽出页面里的模块脚本，按真实模块路径执行同一套断言 ----
  const html = fs.readFileSync(path.join(base, "diagnostics.selftest.html"), "utf8");
  const matched = html.match(/<script type="module">([\s\S]*?)<\/script>/);
  check("自检页存在模块脚本", !!matched);
  if (matched) {
    const script = matched[1].replace(/from\s+"(\.[^"]+)"/g,
      (all, spec) => 'from "' + pathToFileURL(path.resolve(base, spec)).href + '"');
    const url = "data:text/javascript;base64," + Buffer.from(script, "utf8").toString("base64");
    let failure = null;
    try {
      await import(url);
    } catch (err) {
      failure = err && err.message ? err.message : String(err);
    }
    const pageOut = documentStub.getElementById("out").textContent;
    const lines = pageOut.split("\n").map((line) => line.trim()).filter(Boolean);
    const pageFailed = lines.filter((line) => line.startsWith("失败"));
    check("自检页脚本在 DOM stub 下真实执行（" + lines.length + " 项）",
      !failure && lines.length > 0 && pageFailed.length === 0,
      failure || pageFailed.join("；"));
    for (const line of lines) console.log("  [自检页] " + line);
  }

  // ---- 属性图标：战斗单位 element 优先于图鉴静态属性，且支持「属性变化」事件 ----
  {
    const assetsMod = await load("assets.js");
    const boardMod = await load("board.js");
    const metaMod = await load("sim/meta.js");
    const prevManifest = assetsMod.getManifest();
    assetsMod.setManifest(assetsMod.parseManifest({
      flash_native: { files: {
        "attr/神草.png": { kind: "attr", name: "神草", frame: 21 },
        "attr/神无极.png": { kind: "attr", name: "神无极", frame: 27 },
        "attr/神暗.png": { kind: "attr", name: "神暗", frame: 24 },
      } },
      peticon: { files: {}, index: {} },
    }, { root: "assets/official/" }));
    try {
      const metaTbl = metaMod.buildIndex([
        { race_id: 7001, base_race_id: 7001, name: "测试草精灵", element: 21, element_name: "神草",
          base_job: "神攻", base_job_known: true, job_codes: [22], special_jobs: [] },
      ]);
      const elemUnits = [
        { uid: "0:1", team: 0, slot: 0, race_id: 7001, name: "测试草精灵", element: "27", initial: { max_hp: 100, hp: 100 } },
      ];
      const elemLog = [
        { type: "开战" },
        { type: "效果", effect: "属性变化", unit: "0:1", from: "27", to: "24", source: "测试" },
      ];
      const b0 = new StubElement("div");
      boardMod.renderBoard(b0, state.foldState(elemUnits, elemLog, 0), null, null, { meta: metaTbl });
      const icon0 = b0.querySelector(".asset-attr");
      check("战报棋盘优先使用单位生效属性（element=27 神无极）而非图鉴原属性（21 神草）",
        icon0 && icon0.getAttribute("src") === "assets/official/attr/神无极.png" &&
        icon0.className.includes("asset-attr-override") &&
        (icon0.getAttribute("title") || "").includes("原神草"));

      const b1 = new StubElement("div");
      boardMod.renderBoard(b1, state.foldState(elemUnits, elemLog, 1), null, null, { meta: metaTbl });
      const icon1 = b1.querySelector(".asset-attr");
      check("战报棋盘推进到「属性变化」事件后属性图标同步更新为神暗",
        icon1 && icon1.getAttribute("src") === "assets/official/attr/神暗.png");
    } finally {
      assetsMod.setManifest(prevManifest);
    }
  }

  // ---- 推荐攻阵页（#/recommend）：纯函数自检 + 真实模块运行期自检 ----
  // 两个文件都能被 import（失败时 throw）；CLI 单独运行时会自己打印通过数并 exit 1。
  for (const name of ["recommend/data.selftest.mjs", "recommend/pages.selftest.mjs"]) {
    const url = pathToFileURL(path.join(base, name)).href;
    const lines = [];
    const originalLog = console.log;
    const originalError = console.error;
    console.log = (...args) => { lines.push(args.join(" ")); };
    console.error = (...args) => { lines.push(args.join(" ")); };
    let failure = null;
    try {
      await import(url);
    } catch (err) {
      failure = err && err.message ? err.message : String(err);
    } finally {
      console.log = originalLog;
      console.error = originalError;
    }
    const summary = lines.filter((line) => /自检|失败/.test(line)).join("；");
    check("推荐攻阵页自检：" + name, !failure, failure || summary || "没有输出");
    for (const line of lines) console.log("  [推荐自检] " + line);
  }

  // ---- PVP 基准导出页（#/pvp-export）：纯函数自检 + 页面运行期自检 ----
  // 两个文件都能被 import（失败时 throw 或 process.exitCode=1）；CLI 单独运行时会自己打印通过数。
  for (const name of ["pvp-export/data.selftest.mjs", "pvp-export/pages.selftest.mjs"]) {
    const url = pathToFileURL(path.join(base, name)).href;
    const lines = [];
    const originalLog = console.log;
    const originalError = console.error;
    console.log = (...args) => { lines.push(args.join(" ")); };
    console.error = (...args) => { lines.push(args.join(" ")); };
    let failure = null;
    try {
      await import(url);
    } catch (err) {
      failure = err && err.message ? err.message : String(err);
    } finally {
      console.log = originalLog;
      console.error = originalError;
    }
    const summary = lines.filter((line) => /^通过 |失败/.test(line)).slice(-1).join("；");
    check("PVP 基准导出页自检：" + name, !failure && !lines.some((line) => /^失败/.test(line)),
      failure || summary || "没有输出");
    for (const line of lines) console.log("  [PVP 自检] " + line);
  }

  const failed = results.filter((r) => !r.ok);
  console.log("");
  console.log("前端自检：%d 项通过，%d 项失败", results.length - failed.length, failed.length);
  if (failed.length) process.exitCode = 1;
}

main().catch((err) => {
  console.error("自检脚本执行失败：" + (err && err.stack ? err.stack : err));
  process.exitCode = 1;
});
