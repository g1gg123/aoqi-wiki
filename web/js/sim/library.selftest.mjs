#!/usr/bin/env node
// 精灵库（web/js/sim/library.js）纯函数与交互自检（t11）：
//   ① 固定 catalog 顺序下，筛选/搜索/开关都只做**子序列**（前端不再自己排序）；
//   ② pageSlice 的分页切片与越界夹取；
//   ③ orderHint 读后端 order.text，旧后端没有这一段时给同一口径的默认文案；
//   ④ 搜索/清空条件后页码回到第 1 页（真实驱动 DOM 事件，不断言源码字符串）。
// 全部用最小 DOM stub 真实执行模块，不联网、不读真实资源。
//   node web/js/sim/library.selftest.mjs      退出码 0 = 全部通过；也可被 side-drag.selftest 复用 run()。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

// ---------------------------------------------------------------- 最小 DOM stub
class StubNode {}
class StubElement extends StubNode {
  constructor(tag) {
    super();
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.parentNode = null;
    this.className = "";
    this.style = { cssText: "" };
    this.value = "";
    this._attributes = {};
    this._listeners = {};
  }
  get classList() {
    const own = () => String(this.className || "").split(/\s+/).filter(Boolean);
    const set = (list) => { this.className = list.join(" "); };
    return {
      contains: (c) => own().includes(c),
      add: (c) => { const l = own(); if (!l.includes(c)) { l.push(c); set(l); } },
      remove: (c) => set(own().filter((x) => x !== c)),
      toggle: (c, force) => {
        const l = own(); const has = l.includes(c);
        const on = force === undefined ? !has : !!force;
        if (on && !has) { l.push(c); set(l); }
        if (!on && has) set(l.filter((x) => x !== c));
      },
    };
  }
  get textContent() { return this.childNodes.map((c) => (c instanceof StubNode ? c.textContent : String(c))).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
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
  dispatchEvent(event) {
    const ev = Object.assign({ type: "click", target: this, preventDefault() {}, stopPropagation() {} }, event);
    for (const handler of (this._listeners[ev.type] || []).slice()) handler.call(this, ev);
    return true;
  }
  setAttribute(key, value) {
    this._attributes[key] = String(value);
    if (key === "class") this.className = String(value);
    if (key === "value") this.value = String(value);
  }
  getAttribute(key) { return key in this._attributes ? this._attributes[key] : null; }
  matches(sel) {
    const text = String(sel).trim();
    const parts = text.split(".").filter(Boolean);
    if (!parts.length) return this.tagName === text.toUpperCase();
    const tag = text.indexOf(".") === 0 ? "" : parts.shift();
    if (tag && this.tagName !== tag.toUpperCase()) return false;
    return parts.every((c) => this.classList.contains(c));
  }
  querySelectorAll(sel) {
    const out = [];
    const walk = (n) => {
      for (const c of n.childNodes) {
        if (!(c instanceof StubNode)) continue;
        if (c.matches(sel)) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
  closest(sel) {
    let node = this;
    while (node instanceof StubElement) {
      if (node.matches(sel)) return node;
      node = node.parentNode;
    }
    return null;
  }
  remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); }
}

function installDom() {
  globalThis.Node = StubNode;
  globalThis.document = {
    body: new StubElement("body"),
    createElement: (tag) => new StubElement(tag),
    addEventListener: () => {},
    removeEventListener: () => {},
    getElementById: () => null,
    querySelector: () => null,
    querySelectorAll: () => [],
    elementFromPoint: () => null,
  };
  globalThis.window = { addEventListener: () => {}, localStorage: { getItem: () => null, setItem: () => {} } };
  globalThis.fetch = () => Promise.reject(new Error("自检不联网"));
}

// ---------------------------------------------------------------- 夹具：固定 catalog 顺序（故意不是 raceId 单调）
const ORDER_TEXT = "官方新品顺序：图鉴序号（dictionaryId）倒序 → 同批按 onlineDate 倒序 → raceId 倒序";
const RACES = [5000, 7664, 7605, 7532, 6705, 6874, 6984, 7545, 7546, 7549,
  7552, 7560, 7569, 7573, 7580, 7602, 7607, 7616, 7618, 7632,
  7648, 7523, 7529, 7537, 6600, 6601, 6602, 6603, 6604, 6605,
  6606, 6607, 6608, 6609, 6610, 6611, 6612, 6613, 6614, 6615,
  6616, 6617, 6618, 6619, 6620];
const NO_TEMPLATE_RACE = RACES[7];      // 默认「隐藏无模板」会挡掉这一只
const WHITEBOARD_RACE = 166645;         // 白板单独占一个 race_id，追加在末尾
const ELEMENT_OF = (i) => (i % 5 === 0 ? 23 : 22);
const PETS = RACES.map((race, i) => ({
  race_id: race, base_race_id: race, name: "[灵初]新品" + String(i).padStart(2, "0") + "·" + race,
  element: ELEMENT_OF(i), element_name: ELEMENT_OF(i) === 23 ? "神火" : "神水", element_known: true,
  base_job: "神攻", base_job_known: true, job_names: ["物理神攻"], job_display_names: ["神攻"],
  job_codes: [22], job_groups: { 基础: ["神攻"], 特殊: [], 双职: [] },
  special_jobs: [], special_names: [], dual_groups: [],
  has_template5: race !== NO_TEMPLATE_RACE, is_whiteboard: false,
  form: null, forms: [], dictionary_id: 6000 - i, online_date: "", online_date_ms: 0,
  freshness: [6000 - i, 0, race],
}));
const WHITEBOARD = { race_id: WHITEBOARD_RACE, base_race_id: WHITEBOARD_RACE, name: "[灵初]御界次元·龙尊",
  element: 27, element_name: "神无极", element_known: true, base_job: "神攻", base_job_known: true,
  job_names: ["物理神攻"], job_display_names: ["神攻"], job_codes: [22],
  job_groups: { 基础: ["神攻"], 特殊: [], 双职: [] }, special_jobs: [], special_names: [], dual_groups: [],
  has_template5: true, is_whiteboard: true, form: null, forms: [], dictionary_id: 0, online_date: "",
  online_date_ms: 0, freshness: [0, 0, WHITEBOARD_RACE] };
const CATALOG = { pets: PETS.concat([WHITEBOARD]), groups: {}, order: { by: "freshness", text: ORDER_TEXT } };

export async function run() {
  installDom();
  const load = (name) => import(pathToFileURL(path.join(here, name)).href);
  const library = await load("library.js");
  const results = [];
  const check = (name, ok, why) => results.push({ name, ok: !!ok, why: ok ? "" : String(why === undefined ? "" : why) });
  const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
    "实际 " + JSON.stringify(actual) + " 期望 " + JSON.stringify(expected));
  const racesOf = (list) => (list || []).map((p) => p.race_id);
  const ALL = racesOf(CATALOG.pets);
  const defs = library.normalizeGroups({ 基础: [{ key: "神攻", codes: [21, 22, 31, 32] }], 特殊: [], 双职: [] });
  const isSubsequence = (subset, full) => {
    const hit = subset.map((r) => full.indexOf(r));
    return hit.every((i) => i >= 0) && hit.every((v, i) => i === 0 || v > hit[i - 1]);
  };

  // ① 不筛选 = 原样顺序（前端不排序）
  eq("visiblePets 不筛选时原样返回后端顺序", racesOf(library.visiblePets(CATALOG.pets, library.emptyFilter(), defs)), ALL);

  // ② 各种筛选都只做子序列
  const byElement = racesOf(library.visiblePets(CATALOG.pets, { element: "23" }, defs));
  check("属性筛选结果是全量子序列", byElement.length === 9 && isSubsequence(byElement, ALL), byElement);
  const byText = racesOf(library.visiblePets(CATALOG.pets, { text: "新品1" }, defs));
  check("搜索结果是全量子序列", byText.length === 10 && isSubsequence(byText, ALL), byText);
  const byGroup = racesOf(library.visiblePets(CATALOG.pets,
    { base: ["神攻"] }, defs, { hideNoTemplate: false }));
  check("职业分组筛选结果是全量子序列（含无模板条目）", isSubsequence(byGroup, ALL) && byGroup.length === ALL.length, byGroup.length);
  const noTemplate = racesOf(library.visiblePets(CATALOG.pets, {}, defs, { hideNoTemplate: true }));
  check("隐藏无模板只删不排", noTemplate.length === ALL.length - 1 && isSubsequence(noTemplate, ALL)
    && !noTemplate.includes(NO_TEMPLATE_RACE), noTemplate.slice(0, 5));
  const whiteboard = racesOf(library.visiblePets(CATALOG.pets, {}, defs, { whiteboardOnly: true }));
  eq("只看白板只留白板", whiteboard, [WHITEBOARD_RACE]);
  const empty = racesOf(library.visiblePets(CATALOG.pets, { text: "不存在的名字" }, defs));
  eq("筛选结果为空时是空数组", empty, []);

  // ③ pageSlice：第 2 页切片、末页短页、越界夹取
  const p1 = library.pageSlice(ALL, 0, 20);
  const p2 = library.pageSlice(ALL, 1, 20);
  const p3 = library.pageSlice(ALL, 2, 20);
  eq("第 1 页 = 前 20 只", p1.items, ALL.slice(0, 20));
  eq("第 2 页 = 20..39（不改顺序）", p2.items, ALL.slice(20, 40));
  eq("末页 = 剩下 6 只", p3.items, ALL.slice(40));
  eq("分页元信息", [p2.page, p2.pages, p2.total], [1, 3, ALL.length]);
  eq("页码越界夹到末页", library.pageSlice(ALL, 99, 20).page, 2);
  eq("负页码夹到第 1 页", library.pageSlice(ALL, -3, 20).page, 0);
  eq("空列表也有一页", library.pageSlice([], 3, 20).items, []);

  // ④ orderHint：后端 order.text 优先，旧后端/空数据给同一口径默认文案
  eq("orderHint 读后端 order.text", library.orderHint(CATALOG), ORDER_TEXT);
  eq("orderHint 去首尾空白", library.orderHint({ order: { text: "  " + ORDER_TEXT + "  " } }), ORDER_TEXT);
  const FALLBACK_TEXT = "官方新品顺序：图鉴序号（dictionaryId）倒序 → onlineDate → raceId";
  eq("旧后端没有 order 段 → 默认文案", library.orderHint({ pets: [] }), FALLBACK_TEXT);
  eq("order.text 为空 → 默认文案", library.orderHint({ order: { text: "" } }), FALLBACK_TEXT);
  eq("null → 默认文案", library.orderHint(null), FALLBACK_TEXT);

  // ⑤ 真实渲染：分页、搜索、清空条件后的页码重置
  // 默认「隐藏无模板」会挡掉一只，所以库里的可见集合是 VISIBLE（仍是全量顺序的子序列）
  const VISIBLE = ALL.filter((race) => race !== NO_TEMPLATE_RACE);
  const box = document.createElement("div");
  const lib = await library.createLibrary(box, { team: 0, catalog: CATALOG, onPick: () => {}, onDropTarget: () => {} });
  const cards = () => box.querySelectorAll(".sim-lib-card").map((n) => Number(n.getAttribute("title")));
  const pagerText = () => box.querySelectorAll("span")
    .map((n) => n.textContent).find((t) => /^\d+ \/ \d+（共 \d+ 只）$/.test(t)) || "";
  eq("首屏是后端顺序前 20 只（隐藏无模板只少一只）", cards(), VISIBLE.slice(0, 20));
  eq("首屏分页文案 1 / 3（共 45 只）", pagerText(), "1 / 3（共 45 只）");
  const next = box.querySelectorAll("button").find((b) => b.textContent === "▶");
  next.dispatchEvent({ type: "click" });
  eq("翻到第 2 页 = 20..39", cards(), VISIBLE.slice(20, 40));
  const search = box.querySelectorAll("input").find((n) => n.getAttribute("type") === "search");
  check("找得到搜索框", !!search);
  search.value = "新品1";
  search.dispatchEvent({ type: "input", target: search });
  const searched = cards();
  check("搜索后回到第 1 页（页码重置）", pagerText() === "1 / 1（共 10 只）", pagerText() + " / " + searched.join(","));
  check("搜索结果是全量子序列且都含「新品1」", isSubsequence(searched, ALL)
    && searched.every((r) => CATALOG.pets.find((p) => p.race_id === r).name.includes("新品1")), searched);
  eq("搜索命中的正是名字含「新品1」的那 10 只（保持全量顺序）", searched,
    VISIBLE.filter((r) => CATALOG.pets.find((p) => p.race_id === r).name.includes("新品1")));
  search.value = "";
  search.dispatchEvent({ type: "input", target: search });
  eq("清空搜索后回到第 1 页、顺序复原", cards(), VISIBLE.slice(0, 20));
  eq("清空搜索后分页文案 1 / 3", pagerText(), "1 / 3（共 45 只）");
  // 先翻页，再点「清空条件」：页码必须回到第 1 页
  next.dispatchEvent({ type: "click" });
  eq("（前置）已经翻到第 2 页", cards(), VISIBLE.slice(20, 40));
  const clear = box.querySelectorAll("button").find((b) => b.textContent === "清空条件");
  clear.dispatchEvent({ type: "click" });
  eq("清空条件后回到第 1 页", cards(), VISIBLE.slice(0, 20));
  eq("清空条件后分页文案 1 / 3", pagerText(), "1 / 3（共 45 只）");

  const failed = results.filter((r) => !r.ok);
  return { passed: results.length - failed.length, total: results.length, failed: failed.length, results };
}

if (process.argv[1] && pathToFileURL(process.argv[1]).href === import.meta.url) {
  const out = await run();
  for (const r of out.results) if (!r.ok) console.log("失败：" + r.name + (r.why ? "　" + r.why : ""));
  console.log("library.selftest：" + out.passed + "/" + out.total + " 通过");
  process.exitCode = out.failed ? 1 : 0;
}
