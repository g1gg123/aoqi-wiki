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
    this.checked = false;
    this._listeners = {};
    this._attributes = {};
    this._connected = false;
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
    diag.locateRecordIndex(log, 99) === -1 && diag.locateRecordIndex([], 1) === -1 &&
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

  const unlocatedData = replayData();
  unlocatedData.protocol_diagnostics.records = [Object.assign({}, unlocatedData.protocol_diagnostics.records[0], { record: 99 })];
  const host2 = new StubElement("div");
  replayMod.mountReplay(host2, unlocatedData, {});
  const diagNode2 = host2.querySelector(".diag");
  check("找不到记录时界面写未定位",
    !!diagNode2 && diagNode2.className.includes("unlocated") && host2.textContent.includes("未定位"));
  if (diagNode2) {
    diagNode2.dispatchEvent({ type: "click" });
    check("未定位时不报错且详情说明原因",
      host2.querySelector(".detail").textContent.includes("未定位：日志里没有该记录"));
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
    check("判定维度汇总文字", textContent.includes("作用对象 9 位：受击 9/9，命中 9/9，免疫 0/9"));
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

  const failed = results.filter((r) => !r.ok);
  console.log("");
  console.log("前端自检：%d 项通过，%d 项失败", results.length - failed.length, failed.length);
  if (failed.length) process.exitCode = 1;
}

main().catch((err) => {
  console.error("自检脚本执行失败：" + (err && err.stack ? err.stack : err));
  process.exitCode = 1;
});
