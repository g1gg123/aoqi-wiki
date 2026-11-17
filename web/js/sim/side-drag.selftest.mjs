#!/usr/bin/env node
// 布阵共存、拖拽上下阵的**前端行为**自检（2026-10-11 规格第 3、4 节的 R1/R2）。
// 用最小 DOM stub 真实执行 side.js 的纯函数、grid.js 的 renderGrid / renderDropZone /
// startPointerDrag，断言「真实拖拽事件 + 真实落点解析 + 真实状态变更」，不匹配源码字符串。
// 由 tests/sim/test_side_drag_frontend.py 调用；也可单独运行：
//   node web/js/sim/side-drag.selftest.mjs
// 退出码 0 = 全部通过。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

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
    this._attributes = {};
    this._listeners = {};
  }
  get children() { return this.childNodes.filter((c) => c instanceof StubNode); }
  get dataset() { return this._dataset || (this._dataset = {}); }
  // 真实 DOM 的反映属性：`node.draggable = true` 会写成 `draggable="true"` 属性（Chromium 实测），
  // 自检里要断言「哪些节点真的可拖」，就必须和浏览器同一口径。
  get draggable() { return this.getAttribute("draggable") === "true"; }
  set draggable(v) { this.setAttribute("draggable", v ? "true" : "false"); }
  get touchAction() { return this.style.touchAction || ""; }
  set touchAction(v) { this.style.touchAction = String(v); }
  get textContent() { return this.childNodes.map((c) => (c instanceof StubNode ? c.textContent : String(c))).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  get classList() {
    const own = () => String(this.className || "").split(/\s+/).filter(Boolean);
    const set = (list) => { this.className = list.join(" "); };
    return {
      contains: (c) => own().includes(c),
      add: (c) => { const l = own(); if (!l.includes(c)) { l.push(c); set(l); } },
      remove: (c) => set(own().filter((x) => x !== c)),
      toggle: (c) => { const l = own(); if (l.includes(c)) set(l.filter((x) => x !== c)); else { l.push(c); set(l); } },
    };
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
  addEventListener(type, handler) { (this._listeners[type] = this._listeners[type] || []).push(handler); }
  dispatchEvent(event) {
    const ev = Object.assign({ type: "click", target: this, preventDefault() {} }, event);
    for (const handler of (this._listeners[ev.type] || []).slice()) handler.call(this, ev);
    return true;
  }
  setAttribute(key, value) {
    this._attributes[key] = String(value);
    if (key === "class") this.className = String(value);
    if (key.indexOf("data-") === 0) this.dataset[key.slice(5).replace(/-([a-z])/g, (m, c) => c.toUpperCase())] = String(value);
  }
  getAttribute(key) { return key in this._attributes ? this._attributes[key] : null; }
  // class 选择器子集：.a.b 与标签名；够 renderGrid / renderDropZone 用，不做完整选择器引擎
  matches(sel) {
    const text = String(sel).trim();
    const parts = text.split(".").filter(Boolean);
    if (parts.length) {
      const tag = text.indexOf(".") === 0 ? "" : parts.shift();
      if (tag && this.tagName !== tag.toUpperCase()) return false;
      return parts.every((c) => this.classList.contains(c));
    }
    return this.tagName === text.toUpperCase();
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
  removeChild(child) { this.childNodes = this.childNodes.filter((c) => c !== child); }
  insertBefore(child, before) { if (before) before.parentNode.insertBefore(child, before); else this.append(child); }
  scrollIntoView() {}
  focus() {}
}

globalThis.Node = StubNode;
let pointed = null;                          // elementFromPoint 的返回（测试里按需设置）
globalThis.document = {
  body: new StubElement("body"),
  createElement: (tag) => new StubElement(tag),
  addEventListener: (type, handler) => { (documentEvents[type] = documentEvents[type] || []).push(handler); },
  removeEventListener: (type, handler) => {
    documentEvents[type] = (documentEvents[type] || []).filter((h) => h !== handler);
  },
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
  elementFromPoint: () => pointed,
};
const documentEvents = {};
const memory = new Map();
globalThis.window = {
  localStorage: {
    getItem: (k) => (memory.has(k) ? memory.get(k) : null),
    setItem: (k, v) => { memory.set(k, String(v)); },
    removeItem: (k) => { memory.delete(k); },
  },
  addEventListener: () => {},
  location: { hash: "" },
};
globalThis.fetch = () => Promise.reject(new Error("自检不联网"));

const rawSide = await load("side.js");
// Explicit authoritative kind for the synthetic servant fixtures; unknown-data cases
// below call rawSide with their own resolver instead of inheriting this fixture.
const fixtureKinds = { carryKindOf: () => "神使" };
const side = Object.assign({}, rawSide, {
  setLink: (s, p, r, k, t, o) => rawSide.setLink(s, p, r, k, t, { ...fixtureKinds, ...o }),
  placeFromLibrary: (s, p, r, o) => rawSide.placeFromLibrary(s, p, r, { ...fixtureKinds, ...o }),
  applyDrop: (s, t, p, o) => rawSide.applyDrop(s, t, p, { ...fixtureKinds, ...o }),
  duplicatesIn: (s, b, o) => rawSide.duplicatesIn(s, b, { ...fixtureKinds, ...o }),
  lineupErrors: (s, l, o) => rawSide.lineupErrors(s, l, { ...fixtureKinds, ...o }),
});
const grid = await load("grid.js");
const link = await load("link.js");
const meta = await load("meta.js");
const consts = await load("consts.js");
const library = await load("library.js");
const assets = await load("../assets.js");
const arenaData = await load("../arena/data.js");

// ---------------------------------------------------------------- 断言脚手架
const results = [];
const assert = (cond, why) => { if (!cond) throw new Error(why); };
async function check(name, fn) {
  try { await fn(); results.push({ name, ok: true }); }
  catch (err) { results.push({ name, ok: false, why: (err && err.message) ? err.message : String(err) }); }
}
const snap = (x) => JSON.stringify(x);
const errText = (fn) => { try { fn(); return ""; } catch (e) { return String((e && e.message) || e); } };
const tick = () => new Promise((r) => setTimeout(r, 0));
const flush = async () => { for (let i = 0; i < 6; i++) await tick(); };

// 原子性：操作抛错后入参必须一字不变
function atomic(name, s, fn, expectText) {
  return check(name + "（中文拒绝且状态不变）", () => {
    const before = snap(s);
    const text = errText(fn);
    assert(text.indexOf(expectText) >= 0, "拒绝原因不对：" + text);
    assert(snap(s) === before, "失败后入参被改动了");
  });
}

// ---------------------------------------------------------------- 夹具
// 真实本体关系：6855 是本体，7001 是它的皮肤；7573 是真实神使；7272 是契约精灵。
const CATALOG = [
  { race_id: 6855, base_race_id: 6855, name: "[灵初]本体甲" },
  { race_id: 7001, base_race_id: 6855, name: "[灵初]皮肤甲" },
  { race_id: 7272, base_race_id: 7272, name: "[灵初]契约乙" },
  { race_id: 7573, base_race_id: 7573, name: "[灵初]神使丙" },
  { race_id: 7355, base_race_id: 7355, name: "[灵初]本体丁" },
  { race_id: 166645, base_race_id: 166645, name: "[灵初]白板" },
  // 形态（自由切换）夹具：6576/6581 是官方 FORM_CONF 同组的两只形态（我自不休 空/诛）；
  // 6671 是 6581 的皮肤（base_race_id = 6581，form_identity 由后端算成组代表 6576）
  { race_id: 6576, base_race_id: 6576, name: "[灵初]无尽天命·我自不休", element: 25, element_name: "神光",
    form: "空", forms: [{ race_id: 6576, label: "空" }, { race_id: 6581, label: "诛" }], form_identity: 6576 },
  { race_id: 6581, base_race_id: 6581, name: "[灵初]无尽天命·我自不休", element: 25, element_name: "神光",
    form: "诛", forms: [{ race_id: 6576, label: "空" }, { race_id: 6581, label: "诛" }], form_identity: 6576 },
  { race_id: 6671, base_race_id: 6581, name: "[灵初]诛形态皮肤", element: 25, element_name: "神光",
    form: "诛", forms: [{ race_id: 6576, label: "空" }, { race_id: 6581, label: "诛" }], form_identity: 6576 },
];
const baseOf = side.baseOfMap(CATALOG);
const NAMES = Object.fromEntries(CATALOG.map((p) => [p.race_id, p.name]));
const names = (race) => NAMES[race] || String(race);

const fixture = () => {
  let s = side.emptySide();
  s = side.placeMain(s, 0, 6855);                       // 1 号格：本体甲
  s = side.placeMain(s, 4, 7355);                       // 5 号格：本体丁
  s = side.setLink(s, 0, 7272, "契约", 8);              // 9 号格：甲的契约精灵
  s = side.setLink(s, 4, 7573, "神使", 4);              // 5 号格：丁的同格神使
  s = side.setExtra(s, "p0", { schemes: [{ stargod: [{ id: 66, level: 8 }] }], scheme: 0,
    panel_override: { "强化之力": 12 }, plugins: ["星神:气贯星河"] });
  s = side.setExtra(s, "a4", { plugins_add: ["星神:神使"] });
  s = side.setExtra(s, "a8", { plugins_add: ["星神:契约"] });
  s = side.setElementSkill(s, 506496, 0);
  return s;
};
const drop = (s, target, payload, opts) => side.applyDrop(s, target, payload,
  Object.assign({ team: 0, baseOf, nameOf: names }, opts || {}));
const cellPayload = (slot, role, kind2, race) => ({ kind: "cell", team: 0, slot, role, kind2, race, label: "x" });

// ---------------------------------------------------------------- A. 神使与独立本体共存（R1）
await check("A01 先上独立本体 X，再给主人设真实神使 X：成功且身份、uid、养成互不覆盖", () => {
  let s = side.placeMain(side.emptySide(), 2, 6855);                    // 独立本体甲占 3 号格
  s = side.setExtra(s, "p2", { schemes: [{ stargod: [{ id: 66, level: 8 }] }], scheme: 0 });
  s = side.placeMain(s, 0, 7355);                                        // 主人（本体丁）1 号格
  s = side.setLink(s, 0, 6855, "神使", 0, { baseOf });                   // 丁携带本体甲作神使
  const indep = side.occupantsAt(s, 2);
  const serv = side.occupantsAt(s, 0);
  assert(indep.length === 1 && indep[0].race === 6855 && indep[0].identity === side.IDENTITY_INDEPENDENT, "独立单位没保住");
  assert(serv.length === 2 && serv[1].race === 6855 && serv[1].identity === side.IDENTITY_SERVANT, "神使没设上");
  assert(serv[1].key === "a0" && serv[0].key === "p0", "两个身份没有各自的 extras 键");
  assert(side.schemeState(s, "p2").schemes[0].stargod[0].id === 66
    && !(s.extras.a0 && s.extras.a0.schemes), "独立单位的养成被神使覆盖了");
  assert(side.lineupErrors(s, null, { baseOf }).length === 0, "合法共存被判成错误："
    + side.lineupErrors(s, null, { baseOf }).join("；"));
});

await check("A02 先设真实神使 X，再独立上 X 的皮肤：成功，且重复诊断不报错", () => {
  let s = side.placeMain(side.emptySide(), 0, 7355);
  s = side.setLink(s, 0, 6855, "神使", 0, { baseOf });
  s = side.placeFromLibrary(s, 3, 7001, { baseOf });                     // 甲的皮肤作为独立单位
  const occ = side.occupantsAt(s, 3);
  assert(occ.length === 1 && occ[0].race === 7001, "皮肤独立单位没上阵");
  assert(side.occupantsAt(s, 0).some((o) => o.identity === side.IDENTITY_SERVANT && o.race === 6855), "神使丢了");
  assert(side.duplicatesIn(s, baseOf).length === 0, "共存被误判重复：" + side.duplicatesIn(s, baseOf).join("；"));
  // 存档往返（normalizeSide 后仍然合法）
  const restored = side.normalizeSide(JSON.parse(snap(s)));
  assert(side.duplicatesIn(restored, baseOf).length === 0, "刷新/存档恢复后变成重复");
});

await check("A03 两个独立单位用同一本体的不同皮肤：拒绝并给出已有位置", () => {
  let s = side.placeMain(side.emptySide(), 0, 6855);
  const text = errText(() => side.placeFromLibrary(s, 3, 7001, { baseOf }));
  assert(text.indexOf("已在 1 号格") >= 0, "没有指出已有位置：" + text);
});

await check("A04 两位主人携带同一本体神使：拒绝；替换自己的原神使仍可操作", () => {
  let s = side.placeMain(side.emptySide(), 0, 7355);
  s = side.placeMain(s, 1, 7001);                                        // 第二位主人（皮肤甲）
  s = side.setLink(s, 0, 6855, "神使", 0, { baseOf });                   // 1 号格先带神使甲
  const text = errText(() => side.setLink(s, 1, 6855, "神使", 1, { baseOf }));
  assert(text.indexOf("已在 1 号格") >= 0, "同一只神使挂两位主人没有被拒绝：" + text);
  // 替换自己的原神使：允许（7355 主人换成 7573 神使）
  const replaced = side.setLink(s, 0, 7573, "神使", 0, { baseOf });
  assert(replaced.formation.ps.find((e) => e.p === 0).a.r === 7573, "替换自己的神使失败");
});

await check("A04b 同一主人先挂神使再换成契约（同本体）：仍是替换自己，不判重复", () => {
  let s = side.placeMain(side.emptySide(), 0, 7355);
  s = side.setLink(s, 0, 6855, "神使", 0, { baseOf });
  const next = side.setLink(s, 0, 6855, "契约", 8, { baseOf });
  const e = next.formation.ps.find((x) => x.p === 0);
  assert(e.a.r === 6855 && e.a.p === 8 && e.ar === undefined, "换种类失败：" + snap(e));
});

await check("A05 独立单位与神使同本体、主人自己的神使本体与主人相同：合法（不靠 raceId 绕过组内限制）", () => {
  // 丁当主人携带丁自己这个本体：神使组内只有一只，合法
  let s = side.placeMain(side.emptySide(), 4, 7355);
  s = side.setLink(s, 4, 7355, "神使", 4, { baseOf });
  assert(side.lineupErrors(s, null, { baseOf }).length === 0, "自己带自己的本体被误判："
    + side.lineupErrors(s, null, { baseOf }).join("；"));
  // 但同一本体作为**独立单位**再上一只仍然拒绝
  const text = errText(() => side.placeFromLibrary(s, 0, 7355, { baseOf }));
  assert(text.indexOf("已在 5 号格") >= 0, "独立组内重复没有被拒绝：" + text);
});

// ---------------------------------------------------------------- B. 拖拽上阵/移动/交换（R2）
await check("A06 图鉴拖到空格＝上阵、拖到已有主精灵格＝替换；契约兽占的格与跨阵拒绝", () => {
  const fx = fixture();
  const placed = drop(fx, 3, { kind: "library", team: 0, pet: { race_id: 7573 }, label: "神使丙" });
  assert(side.occupantsAt(placed.side, 3)[0].race === 7573 && placed.message.indexOf("放到 4 号格") >= 0, "上阵失败：" + placed.message);
  const replaced = drop(fx, 4, { kind: "library", team: 0, pet: { race_id: 7573 }, label: "神使丙" });
  assert(replaced.message.indexOf("替换") >= 0 && side.occupantsAt(replaced.side, 4)[0].race === 7573, "替换失败");
  assert(!replaced.side.extras.a4, "替换后旧神使的 extras 没清理");
  const text = errText(() => drop(fx, 8, { kind: "library", team: 0, pet: { race_id: 7573 } }));
  assert(text.indexOf("占的格") >= 0, "契约兽占的格没有被拒绝：" + text);
  const cross = errText(() => drop(fx, 3, { kind: "library", team: 1, pet: { race_id: 7573 } }));
  assert(cross.indexOf("跨左右阵") >= 0, "跨阵没有被拒绝：" + cross);
});

await check("A07 主精灵移动到空格：同格神使、extras、元能技引用一起迁移", () => {
  const fx = fixture();
  const moved = drop(fx, 6, cellPayload(4, "main"));
  assert(side.occupantsAt(moved.side, 6).some((o) => o.identity === side.IDENTITY_SERVANT && o.race === 7573), "同格神使没跟着走");
  assert(moved.side.extras.p6 === undefined && moved.side.extras.a6 && !moved.side.extras.a4,
    "神使的 extras 键没跟着换：" + JSON.stringify(Object.keys(moved.side.extras)));
  assert(moved.side.extras.a6.plugins_add[0] === "星神:神使", "神使的养成没跟着走");
  assert(moved.side.extras.p0 && moved.side.extras.p0.schemes, "没动的那一格 extras 被改动了");
  const swapped = drop(moved.side, 0, cellPayload(6, "main"));
  assert(swapped.message.indexOf("已交换") >= 0, "交换失败：" + swapped.message);
  // 元能技目标格随身份走：0 号格 → 6 号格
  const target = drop(fx, 6, cellPayload(0, "main"));
  assert(side.elementSkillOf(target.side).targetSlot === 6, "元能技目标格没有跟着迁移");
  assert(side.elementSkillOf(fx).targetSlot === 0, "原阵容被改动了");
});

await check("A07b 独立契约精灵拖到空格：主人与养成不变", () => {
  const fx = fixture();
  const moved = drop(fx, 6, cellPayload(8, "link", "契约", 7272));
  assert(moved.side.formation.ps.find((e) => e.a && e.a.p === 6).p === 0, "主人引用变了");
  assert(moved.side.extras.a6.plugins_add[0] === "星神:契约" && !moved.side.extras.a8, "养成没跟着走");
});

// ---------------------------------------------------------------- C. 拖到下阵区（R2 下阵）
await check("A08 主精灵拖到下阵区：移除主体、同格神使、独立契约与 extras/位置引用", () => {
  const fx = fixture();
  const out = drop(fx, side.DROP_ZONE, cellPayload(0, "main"));
  assert(!side.occupantsAt(out.side, 0).length, "主体没下阵");
  assert(!side.occupantsAt(out.side, 8).length, "独立契约兽没一起下阵");
  assert(!out.side.extras.p0 && !out.side.extras.a8, "extras 没清理");
  assert(side.elementSkillOf(out.side) === null, "失效的元能技目标引用没清理");
  assert(out.side.extras.a4 && side.occupantsAt(out.side, 4).length === 2, "动了别人格子的单位");
  assert(out.message.indexOf("下阵") >= 0, "没有成功提示：" + out.message);
});

await check("A09 独立契约拖到下阵区：只解除关联，主人保留", () => {
  const fx = fixture();
  const out = drop(fx, side.DROP_ZONE, cellPayload(8, "link", "契约", 7272));
  assert(side.occupantsAt(out.side, 0).length === 1 && side.occupantsAt(out.side, 0)[0].role === "main", "主人被删了");
  assert(!out.side.formation.ps.find((e) => e.a && e.a.p === 8), "关联没解除");
  assert(!out.side.extras.a8 && out.side.extras.p0, "extras 清理不对");
  assert(out.message.indexOf("主人保留") >= 0, "提示没说明主人保留：" + out.message);
});

await check("A09b 同格神使单独拖到下阵区：只解除神使，主人保留、主人的技能目标引用保留", () => {
  const fx = fixture();
  const out = drop(fx, side.DROP_ZONE, cellPayload(4, "link", "神使", 7573));
  const owner = out.side.formation.ps.find((e) => e.p === 4);
  assert(owner && owner.r === 7355 && !owner.a, "主人被误删或被清成空：" + snap(owner));
  assert(out.side.extras.p0 && side.elementSkillOf(out.side).targetSlot === 0, "主人的技能目标引用被误清");
  assert(!out.side.extras.a4, "神使的 extras 没清理");
  assert(out.message.indexOf("神使") >= 0 && out.message.indexOf("主人保留") >= 0, "提示不对：" + out.message);
  const ownerTarget = side.setElementSkill(fx, 506496, 4);
  const removed = drop(ownerTarget, side.DROP_ZONE, cellPayload(4, "link", "神使", 7573));
  assert(side.elementSkillOf(removed.side).targetSlot === 4, "解除同格神使误清仍在场主人目标");
});

await check("A10 落空/取消/载荷缺失不删任何东西；库条目拖到下阵区不删已有单位", () => {
  const fx = fixture();
  const before = snap(fx);
  assert(errText(() => drop(fx, side.DROP_ZONE, { kind: "library", team: 0, pet: { race_id: 7573 } })).indexOf("精灵库") >= 0,
    "库条目拖到下阵区没有中文说明");
  assert(errText(() => drop(fx, side.DROP_ZONE, null)).indexOf("拖拽数据不合法") >= 0, "空载荷没有拒绝");
  assert(errText(() => drop(fx, side.DROP_ZONE, { kind: "cell", team: 0, slot: 99 })).indexOf("格号不合法") >= 0,
    "非法来源格号没有拒绝");
  assert(errText(() => drop(fx, 3, { kind: "cell", team: 0, slot: 4, role: "link", kind2: "神使" })).indexOf("神使与主人同格") >= 0,
    "神使拖到阵格没有被明确拒绝");
  assert(snap(fx) === before, "失败路径改动了阵容");
});

// ---------------------------------------------------------------- D. 真实拖拽事件（鼠标 HTML5 + 触屏指针）
function renderLarge(s, onDropTarget) {
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "large", names: NAMES, onDropTarget, onCell: () => {} }));
  const zone = grid.renderDropZone({ onDropTarget });
  if (zone) box.append(zone);
  return box;
}
const cellOf = (box, slot) => box.querySelectorAll(".sim-cell").find((c) => Number(c.dataset.slot) === slot);
const unitOf = (cell, name) => cell.querySelectorAll(".sim-unit").find((u) => u.textContent.indexOf(name) >= 0);
const fakeDataTransfer = () => ({ types: [grid.DRAG_MIME], getData: () => "null", setData: () => {} });

await check("A10b 鼠标 HTML5：库条目拖到空格上阵；单位拖到下阵区下阵；高亮与载荷都清理", async () => {
  let s = side.placeMain(side.emptySide(), 0, 6855);
  const calls = [];
  const box = renderLarge(s, (target, payload) => calls.push([target, payload]));
  const zone = box.querySelectorAll(".sim-dropzone");
  assert(zone.length === 1, "没有渲染下阵区");
  // 库 → 空格：载荷由 dragstart 写入（自检里直接写入同一个模块变量）
  grid.setDragPayload({ kind: "library", team: 0, pet: { race_id: 7573 }, label: "神使丙" });
  const target = cellOf(box, 3);
  target.classList.add("drop-hover");
  target.dispatchEvent({ type: "drop", dataTransfer: fakeDataTransfer() });
  assert(calls.length === 1 && calls[0][0] === 3, "格子上阵落点不对：" + snap(calls));
  assert(calls[0][1].pet.race_id === 7573, "载荷丢了");
  assert(!target.classList.contains("drop-hover"), "落点高亮没清理");
  assert(grid.getDragPayload() === null, "拖拽载荷没清理");
  // 单位 → 下阵区
  const calls2 = [];
  const box2 = renderLarge(s, (t, p) => calls2.push([t, p]));
  const zone2 = box2.querySelectorAll(".sim-dropzone")[0];
  grid.setDragPayload(cellPayload(0, "main", undefined, 6855));
  zone2.dispatchEvent({ type: "drop", dataTransfer: fakeDataTransfer() });
  assert(calls2.length === 1 && calls2[0][0] === grid.DROP_ZONE, "下阵区落点不是 DROP_ZONE：" + snap(calls2));  assert(grid.getDragPayload() === null, "下阵后载荷没清理");
  assert(zone2.classList.contains("drop-hover") === false, "下阵区高亮没清理：" + zone2.className);
});

await check("A10c 从格子空白处起拖（真实鼠标起点不在单位行上）：整格可拖，载荷是这一格的主精灵，拖到下阵区能下阵", async () => {
  // 现场（真实浏览器实测，1500×1000，5 号格）：格子 293.7×84，单位行只有 19 高、宽 283.7（名称只占 87），
  // 格子下方 48 高全是空白。此前只有 `.sim-unit` 有 draggable，从空白处按下浏览器压根不开始拖拽
  // → 「拖到下阵区」没有任何反应。这条用例让 dragstart 的 target 落到格子上（空白区的真实命中），
  // 断言整格可拖、载荷正确、并把载荷真的交给 applyDrop(DROP_ZONE) 验证单位确实下阵。
  const s = fixture();
  const calls = [];
  const box = renderLarge(s, (target, payload) => calls.push([target, payload]));
  const cell = cellOf(box, 0);
  assert(cell.getAttribute("draggable") === "true", "格子的空白区不能起拖（格子本身不可拖）");
  assert(cell._listeners.dragstart && cell._listeners.dragstart.length, "格子没有 dragstart 处理");
  assert(unitOf(cell, "本体甲"), "这一格的主体行不见了");
  // 起拖前载荷是干净的（上一次拖拽必须已经清干净）
  assert(grid.getDragPayload() === null, "起拖前还残留着上一次的载荷");
  cell.dispatchEvent({ type: "dragstart", dataTransfer: { setData: () => {} } });
  const data = grid.getDragPayload();
  assert(data && data.kind === "cell" && data.slot === 0 && data.role === "main" && data.race === 6855,
    "空白区起拖的载荷不对：" + snap(data));
  assert(cell.classList.contains("dragging"), "拖动中整格没有标记");
  // 载荷一路走到真实落点：拖到下阵区 → 主体连同同格神使、独立契约一起下阵
  const zone = box.querySelectorAll(".sim-dropzone")[0];
  zone.dispatchEvent({ type: "drop", dataTransfer: fakeDataTransfer() });
  assert(calls.length === 1 && calls[0][0] === grid.DROP_ZONE, "空白区起拖的落点不是下阵区：" + snap(calls));
  const out = drop(s, grid.DROP_ZONE, calls[0][1]);
  assert(!side.occupantsAt(out.side, 0).length && !side.occupantsAt(out.side, 8).length,
    "空白区起拖拖到下阵区没有把主体连同关联下阵：" + snap(out.side.formation));
  assert(out.message.indexOf("下阵") >= 0, "没有下阵提示：" + out.message);
  assert(grid.getDragPayload() === null, "落点之后载荷没清理");
  cell.dispatchEvent({ type: "dragend" });
  assert(!cell.classList.contains("dragging"), "dragend 之后整格标记没清理");
});

await check("A10d 空白区起拖不覆盖单位行自己的载荷；纯关联格与只读棋盘的空白区不参与拖拽", async () => {
  const s = fixture();
  // 1) 拖的是单位行（载荷已由那一行写入）：格子的处理必须原样放行，不能改成主精灵
  const calls = [];
  const box = renderLarge(s, (t, p) => calls.push([t, p]));
  const linkPayload = cellPayload(8, "link", "契约", 7272);
  grid.setDragPayload(linkPayload);
  cellOf(box, 0).dispatchEvent({ type: "dragstart", dataTransfer: { setData: () => {} } });
  assert(snap(grid.getDragPayload()) === snap(linkPayload), "格子的 dragstart 覆盖了单位行的载荷");
  grid.clearDragPayload();
  // 2) 纯关联格（8 号格只有契约精灵）：整格不可拖，空白区不会悄悄拖走别人的关联单位
  const linkCell = cellOf(box, 8);
  assert(!linkCell.getAttribute("draggable"), "纯关联格的空白区变成了可拖");
  linkCell.dispatchEvent({ type: "dragstart", dataTransfer: { setData: () => {} } });
  assert(grid.getDragPayload() === null, "纯关联格的空白区写了载荷");
  // 3) 空格子：整格也不可拖
  const emptyCell = cellOf(box, 5);
  assert(!emptyCell.getAttribute("draggable"), "空格子的空白区变成了可拖");
  emptyCell.dispatchEvent({ type: "dragstart", dataTransfer: { setData: () => {} } });
  assert(grid.getDragPayload() === null, "空格子的空白区写了载荷");
  // 4) 只读迷你棋盘（首页左/右阵卡片）：没有落点回调，整格不可拖
  const mini = new StubElement("div");
  mini.append(grid.renderGrid(0, s, { size: "small", names: NAMES }));
  const miniCell = mini.querySelectorAll(".sim-cell").find((c) => Number(c.dataset.slot) === 0);
  assert(!miniCell.getAttribute("draggable"), "只读棋盘的格子变成了可拖");
  assert(!miniCell._listeners.dragstart, "只读棋盘的格子挂上了 dragstart");
});

await check("A10f 触屏从同格神使行起拖：冒泡到整格后只提交神使载荷一次", async () => {
  const calls = [];
  const box = renderLarge(fixture(), (t, p) => calls.push([t, p]));
  const cell = cellOf(box, 4);
  const row = cell.querySelectorAll(".sim-unit")[1];
  assert(row, "同格神使行缺失");
  const ev = { type: "pointerdown", target: row, pointerType: "touch", pointerId: 42,
    button: 0, clientX: 5, clientY: 5 };
  row.dispatchEvent(ev);
  cell.dispatchEvent(ev); // 模拟真实 pointerdown 从单位行冒泡至整格。
  pointed = box.querySelector(".sim-dropzone");
  documentEvents.pointermove.slice().forEach((h) => h({ pointerId: 42, clientX: 5, clientY: 60, cancelable: true, preventDefault() {} }));
  documentEvents.pointerup.slice().forEach((h) => h({ pointerId: 42, clientX: 5, clientY: 60 }));
  assert(calls.length === 1 && calls[0][1].role === "link", "触屏神使拖拽重复提交或误拖主人：" + snap(calls));
});

await check("A10e 触屏指针拖拽：超过阈值才算拖拽、落点用 pointerId 那根手指、另一根手指不结束", async () => {
  const s = side.placeMain(side.emptySide(), 0, 6855);
  const calls = [];
  const box = renderLarge(s, (t, p) => calls.push([t, p]));
  const source = unitOf(cellOf(box, 0), "本体甲");
  assert(source, "没有找到可拖拽的单位节点");
  pointed = cellOf(box, 5);
  // 1) 不足阈值：抬起时什么都不做（保留点击）
  grid.startPointerDrag({ pointerId: 1, button: 0, clientX: 10, clientY: 10, preventDefault() {} },
    cellPayload(0, "main"), { onDropTarget: (t, p) => calls.push([t, p]) });
  documentEvents.pointerup.slice().forEach((h) => h({ pointerId: 1, clientX: 12, clientY: 12 }));
  assert(calls.length === 0, "没超过阈值也触发了落点");
  // 2) 另一根手指抬起：当前拖拽继续
  grid.startPointerDrag({ pointerId: 7, button: 0, clientX: 10, clientY: 10, preventDefault() {} },
    cellPayload(0, "main"), { onDropTarget: (t, p) => calls.push([t, p]) });
  documentEvents.pointermove.slice().forEach((h) => h({ pointerId: 7, clientX: 40, clientY: 40, cancelable: true, preventDefault() {} }));
  documentEvents.pointerup.slice().forEach((h) => h({ pointerId: 9, clientX: 40, clientY: 40 }));
  assert(calls.length === 0, "别的 pointerId 结束了当前拖拽");
  assert(cellOf(box, 5).classList.contains("drop-hover"), "拖拽中落点没有高亮");
  documentEvents.pointerup.slice().forEach((h) => h({ pointerId: 7, clientX: 40, clientY: 40 }));
  assert(calls.length === 1 && calls[0][0] === 5, "触屏落点不对：" + snap(calls));
  assert(!cellOf(box, 5).classList.contains("drop-hover"), "触屏落点高亮没清理");
  assert(document.body.classList.contains("sim-dragging") === false, "拖拽中的 body 类没清理");
  // 3) 触屏拖到下阵区
  const calls3 = [];
  pointed = box.querySelectorAll(".sim-dropzone")[0];
  grid.startPointerDrag({ pointerId: 3, button: 0, clientX: 100, clientY: 100, preventDefault() {} },
    cellPayload(4, "main"), { onDropTarget: (t, p) => calls3.push([t, p]) });
  documentEvents.pointermove.slice().forEach((h) => h({ pointerId: 3, clientX: 100, clientY: 140, cancelable: true, preventDefault() {} }));
  documentEvents.pointerup.slice().forEach((h) => h({ pointerId: 3, clientX: 100, clientY: 140 }));
  assert(calls3.length === 1 && calls3[0][0] === grid.DROP_ZONE, "触屏下阵落点不对：" + snap(calls3));
  // 4) pointercancel：不删、不改
  const calls4 = [];
  grid.startPointerDrag({ pointerId: 5, button: 0, clientX: 0, clientY: 0, preventDefault() {} },
    cellPayload(0, "main"), { onDropTarget: (t, p) => calls4.push([t, p]) });
  documentEvents.pointermove.slice().forEach((h) => h({ pointerId: 5, clientX: 60, clientY: 60, cancelable: true, preventDefault() {} }));
  documentEvents.pointercancel.slice().forEach((h) => h({ pointerId: 5 }));
  assert(calls4.length === 0, "取消拖拽仍然触发了落点");
  assert(documentEvents.pointerup.length === 0 && documentEvents.pointermove.length === 0
    && documentEvents.pointercancel.length === 0, "取消后监听没有清理：" + JSON.stringify(Object.keys(documentEvents)));
});

await check("A10d 触屏下阵后合成 click 不误触选格/重新上阵", async () => {
  let s = side.placeMain(side.emptySide(), 0, 6855);
  const picked = [];
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "large", names: NAMES, onCell: (slot) => picked.push(slot),
    onDropTarget: () => {} }));
  const source = unitOf(cellOf(box, 0), "本体甲");
  pointed = box.querySelectorAll(".sim-dropzone")[0] || null;
  const zone = grid.renderDropZone({ onDropTarget: () => {} });
  box.append(zone);
  pointed = zone;
  grid.startPointerDrag({ pointerId: 2, button: 0, clientX: 5, clientY: 5, preventDefault() {} },
    cellPayload(0, "main"), { onDropTarget: () => {} });
  documentEvents.pointermove.slice().forEach((h) => h({ pointerId: 2, clientX: 5, clientY: 60, cancelable: true, preventDefault() {} }));
  documentEvents.pointerup.slice().forEach((h) => h({ pointerId: 2, clientX: 5, clientY: 60 }));
  let blocked = false;
  const clickEvent = { pointerId: 2, detail: 1, preventDefault() {}, stopImmediatePropagation() { blocked = true; } };
  // Dispatch the actual compatibility click through document capture, then bubble.
  documentEvents.click.slice().forEach((h) => h(clickEvent));
  if (!blocked) cellOf(box, 0).dispatchEvent({ type: "click" });
  assert(blocked, "合成 click 未被拦截");
  assert(picked.length === 0, "拖拽结束时的 click 误触了选格：" + JSON.stringify(picked));
  assert(source, "拖拽源节点缺失");
  cellOf(box, 0).dispatchEvent({ type: "click" });
  assert(picked.length === 1, "正常后续点击也被屏蔽");
});

await check("R4 旧拖拽载荷不能下阵、移动、交换已替换的主精灵或关联", () => {
  const original = fixture();
  const replaced = side.placeMain(original, 0, 9999);
  const oldMain = cellPayload(0, "main", undefined, 6855);
  for (const target of [side.DROP_ZONE, 3, 4, 0]) {
    assert(errText(() => drop(replaced, target, oldMain)).includes("来源已变化"), "过期主体载荷被接受：" + target);
  }
  const changedLink = side.setLink(original, 4, 9999, "神使", 4);
  const oldLink = cellPayload(4, "link", "神使", 7573);
  assert(errText(() => drop(changedLink, side.DROP_ZONE, oldLink)).includes("来源已变化"), "过期神使载荷误删新神使");
  const changedOwner = side.placeMain(original, 0, 9999);
  const newContract = side.setLink(changedOwner, 0, 7272, "契约", 8);
  const oldContract = { ...cellPayload(8, "link", "契约", 7272), ownerSlot: 0, ownerRace: 6855 };
  assert(errText(() => drop(newContract, 3, oldContract)).includes("来源已变化"), "旧主人关联载荷被接受");
  assert(side.mainAt(replaced, 0).r === 9999 && side.mainAt(changedLink, 4).a.r === 9999, "拒绝时修改状态");
});

await check("R5 仅官方真实神使放行；天觉、书灵、旧缺kind存档及接口失败保守去重", () => {
  let s = rawSide.placeMain(rawSide.emptySide(), 0, 7355);
  s = rawSide.setLink(s, 0, 7573, "神使", 0);
  for (const kind of ["天觉召唤", "书灵", null]) {
    const opts = { baseOf, carryKindOf: () => kind };
    assert(errText(() => rawSide.placeFromLibrary(s, 3, 7573, opts)).includes("已在"), "非真实神使放行：" + kind);
    const dup = rawSide.placeMain(s, 3, 7573);
    assert(rawSide.duplicatesIn(dup, baseOf, opts).length === 1, "导入旧存档漏诊断：" + kind);
  }
  assert(rawSide.placeFromLibrary(s, 3, 7573, { baseOf, carryKindOf: () => "神使" }).formation.ps.length === 2,
    "真实神使未放行");
  assert(link.carryKindFromInfo({ available: false, candidates: [{ races: [7573], kind: "神使" }] }, 7573) === null,
    "接口失败伪造合法神使");
  const merged = { candidates: [{ races: [7573, 7001], kinds: ["神使", "书灵"], kind: "神使" }] };
  assert(link.carryKindFromInfo(merged, 7573) === null, "旧多类响应把展示kind当实际kind");
  merged.candidates[0].race_kinds = { 7573: "神使", 7001: "书灵" };
  assert(link.carryKindFromInfo(merged, 7573) === "神使" && link.carryKindFromInfo(merged, 7001) === "书灵",
    "逐race实际kind解析错误");
  assert(link.carryWarnings(s, () => null).length === 1, "缺实际kind未给诊断");
  assert(!s.formation.ps[0].a.kind, "污染官方formation字段");
});

await check("A10e 只读迷你棋盘（没有 onDropTarget）不渲染下阵区", () => {
  const s = side.placeMain(side.emptySide(), 0, 6855);
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "small", names: NAMES }));
  assert(box.querySelectorAll(".sim-dropzone").length === 0, "只读棋盘出现了下阵区");
  assert(grid.renderDropZone({}) === null, "没有落点回调时不该返回下阵区");
});

// ---------------------------------------------------------------- E. 统计与诊断
await check("E1 counts 只把独立占格单位计入 occupied，同格神使不计；重复诊断按身份分组", () => {
  const s = fixture();
  const c = side.counts(s);
  assert(c.mains === 2 && c.links === 1 && c.servants === 1 && c.occupied === 3, "统计不对：" + snap(c));
  const dup = side.placeMain(side.placeMain(side.emptySide(), 0, 6855), 3, 7001);
  const msgs = side.duplicatesIn(dup, baseOf);
  assert(msgs.length === 1 && msgs[0].indexOf("1号格主精灵") >= 0 && msgs[0].indexOf("4号格主精灵") >= 0,
    "重复诊断文本不对：" + JSON.stringify(msgs));
});

await check("R3 我方七人，PVE敌方九人；满员可移动替换和设置同格神使", () => {  const full = side.emptySide();
  full.formation.ps = Array.from({ length: 7 }, (_, p) => ({ p, r: 10000 + p }));
  const before = snap(full);
  assert(errText(() => side.placeFromLibrary(full, 7, 11000)).includes("最多上阵 7 人"), "第八主体未拦截");
  assert(errText(() => side.setLink(full, 0, 11000, "契约", 8)).includes("最多上阵 7 人"), "第八独立关联未拦截");
  assert(snap(full) === before, "超员操作修改了入参");
  assert(side.counts(side.moveMain(full, 0, 8)).occupied === 7, "满员移动被阻止");
  assert(side.counts(side.placeFromLibrary(full, 0, 11000)).occupied === 7, "满员替换被阻止");
  assert(side.counts(side.setLink(full, 0, 11000, "神使", 0)).occupied === 7, "神使占人数");
  const nine = side.emptySide();
  nine.formation.ps = Array.from({ length: 9 }, (_, p) => ({ p, r: 10000 + p }));
  assert(side.lineupErrors(nine, null, { team: 0 }).some((e) => e.includes("最多上阵 7 人")), "导入超员我方未诊断");
  assert(side.lineupErrors(nine, null, { team: 1, pvp: false }).length === 0, "PVE敌方九人误拦截");
  assert(side.lineupErrors(nine, null, { team: 1, pvp: true }).some((e) => e.includes("最多上阵 7 人")), "PVP敌方漏校验");
});

// ---------------------------------------------------------------- F. 职业显示（第一轮验收修正 1、2）
await check("F1 复合职业按「-」和「,」两种分隔符都拆开显示，认不出的编号单独保留", () => {
  // 图鉴 `job` 混用两种分隔符：只按 `-` 拆会把 `19,26` 整串显示成「职业19,26」
  // 「职业原值」下拉用的是 uiJobLabel（先取官方名再统一去掉物魔前缀），所以这里也按它断言
  assert(library.uiJobLabel("19,26") === "元素师、神召唤师", "19,26 → " + library.uiJobLabel("19,26"));
  assert(library.uiJobLabel("20,39") === "元素师、超级英雄", "20,39 → " + library.uiJobLabel("20,39"));
  assert(library.uiJobLabel("17") === "赋能师", "17 → " + library.uiJobLabel("17"));
  // 旧写法的单数字片段：认不出就单独写「职业N」，后面的编号照常翻译（不整串丢掉）
  assert(library.uiJobLabel("2-31") === "职业2、神速", "2-31 → " + library.uiJobLabel("2-31"));
  assert(library.uiJobLabel("19,29-23") === "元素师、超级英雄、神平衡",
    "19,29-23 → " + library.uiJobLabel("19,29-23"));
  assert(library.uiJobLabel("42,28-23") === "幻元师、通灵师、神平衡",
    "42,28-23 → " + library.uiJobLabel("42,28-23"));
  assert(library.uiJobLabel("43,38-33") === "幻元师、通灵师、神平衡",
    "43,38-33 → " + library.uiJobLabel("43,38-33"));
  // 底层 jobLabel 保留物魔前缀（两者只差这一层），同样两种分隔符都拆
  assert(consts.jobLabel("19,26") === "元素师、物理神召唤师", "jobLabel 19,26 → " + consts.jobLabel("19,26"));
  assert(consts.jobLabel("2-31") === "职业2、魔法神速", "jobLabel 2-31 → " + consts.jobLabel("2-31"));
  assert(consts.jobLabelPlain("20,39-32") === "元素师、超级英雄、神攻",
    "plain 20,39-32 → " + consts.jobLabelPlain("20,39-32"));
  // 认不出的编号只把它自己显示成「职业N」，不整串丢掉
  assert(library.uiJobLabel("19,77") === "元素师、职业77", "19,77 → " + library.uiJobLabel("19,77"));
  assert(consts.jobLabelPlain("42,90") === "幻元师、职业90", "42,90 → " + consts.jobLabelPlain("42,90"));
  assert(consts.jobLabel("") === "" && consts.jobLabel(null) === "", "空值应返回空串");
});

await check("F2 精灵库副标题优先用 job_display_names，旧接口退回官方名并映射别名", () => {
  // 新接口：直接用后端给的显示名（19/20 → 元素师）
  assert(library.jobDisplayText({ job: "19", job_names: ["物理五行师"],
    job_display_names: ["元素师"] }) === "元素师", "新接口没有优先用显示名");
  assert(library.jobDisplayText({ job: "19,29-23",
    job_names: ["物理五行师", "物理超级英雄", "物理神平衡"],
    job_display_names: ["元素师", "超级英雄", "神平衡"] }) === "元素师、超级英雄、神平衡",
    "复合职业的显示名不对");
  // 旧接口：没有 job_display_names 时用官方原名去前缀，再把「五行师」换成「元素师」
  assert(library.jobDisplayText({ job: "19", job_names: ["物理五行师"] }) === "元素师",
    "旧接口没有映射五行师 → 元素师：" + library.jobDisplayText({ job: "19", job_names: ["物理五行师"] }));
  assert(library.jobDisplayText({ job: "20", job_names: ["魔法五行师"] }) === "元素师",
    "旧接口 20 号没映射");
  assert(library.jobDisplayText({ job: "39,31", job_names: ["魔法超级英雄", "魔法神速"] }) === "超级英雄、神速",
    "旧接口没有去掉物魔前缀");
  // 两个字段都缺时退回 job 原值解析（仍按两种分隔符）
  assert(library.jobDisplayText({ job: "19,26" }) === "元素师、神召唤师", "缺字段时退回 job 原值失败");
  assert(library.jobDisplayText(null) === "", "空条目应返回空串");
});

// ------------------------------------------- G. 幻元技（sc.ts.s 的两条条目，规格 2026-10-12 第 4 节）
// 幻元技 507560（黑金昆吾）：可选属性 21 神草、22 神水。类型判定用后端给的幻元技技能号集合，
// 前端不写死编号；`ts.s` 顺序必须是 [元素技/赋能技条目, 幻元技条目]。
const SELF_IDS = new Set([507560]);

await check("G1 setElementSkill 只替换元素技那一条，不吞掉幻元技条目", () => {
  let s = side.emptySide();
  s = side.placeMain(s, 0, 7560);
  s = side.setSelfElementSkill(s, 507560, 0, 1, SELF_IDS);
  assert(s.formation.sc.ts.s.length === 1 && s.formation.sc.ts.s[0].i === 507560, "幻元技没写进去");
  s = side.setElementSkill(s, 507496, 4, SELF_IDS);
  const segs = s.formation.sc.ts.s;
  assert(segs.length === 2, "写元素技后应同时保留两条：" + JSON.stringify(segs));
  assert(segs[0].i === 507496 && segs[0].s[0].p === 4, "元素技条目应在第 1 条");
  assert(segs[1].i === 507560 && segs[1].s[0].p === 0 && segs[1].s[0].i === 1, "幻元技条目应在第 2 条且保留下标");
  // 再换一次元素技：幻元技条目仍然在，顺序不变
  s = side.setElementSkill(s, 507148, 5, SELF_IDS);
  assert(s.formation.sc.ts.s.length === 2 && s.formation.sc.ts.s[1].i === 507560, "二次替换吞掉了幻元技");
  // 清掉元素技只留幻元技
  s = side.setElementSkill(s, null, null, SELF_IDS);
  assert(s.formation.sc.ts.s.length === 1 && s.formation.sc.ts.s[0].i === 507560, "清元素技时连幻元技一起清了");
});

await check("G2 elementSkillOf 只看非幻元技条目，selfElementSkillOf 只看幻元技条目", () => {
  let s = side.emptySide();
  s = side.placeMain(s, 0, 7560);
  s = side.setSelfElementSkill(s, 507560, 0, 1, SELF_IDS);
  s = side.setElementSkill(s, 507496, 4, SELF_IDS);
  assert(side.elementSkillOf(s, SELF_IDS).skillId === 507496, "elementSkillOf 取错了条目");
  assert(side.elementSkillOf(s, SELF_IDS).targetSlot === 4, "元素技目标格错");
  assert(side.selfElementSkillOf(s, SELF_IDS).skillId === 507560, "selfElementSkillOf 取错了条目");
  assert(side.selfElementSkillOf(s, SELF_IDS).casterSlot === 0 && side.selfElementSkillOf(s, SELF_IDS).index === 1,
    "幻元技施放者格或下标错");
  // 只有幻元技时 elementSkillOf 为 null（不能把幻元技当成元素技）
  const only = side.setElementSkill(side.setSelfElementSkill(side.emptySide(), 507560, 0, 0, SELF_IDS),
    null, null, SELF_IDS);
  assert(side.elementSkillOf(only, SELF_IDS) === null, "只有幻元技时 elementSkillOf 应为 null");
  assert(side.selfElementSkillOf(only, SELF_IDS).index === 0, "下标 0 不能被当成缺失");
  // 不传集合时保持旧行为（把第一条当元素技），保证旧调用不受影响
  assert(side.elementSkillOf(s).skillId === 507496, "不传集合时旧行为变了");
});

await check("G3 幻元技整阵只保留一条：设第二只替换第一只、同一格重复设置替换该格、清空只删该格", () => {
  let s = side.emptySide();
  s = side.placeMain(s, 0, 7560);
  s = side.placeMain(s, 4, 7560);
  s = side.setSelfElementSkill(s, 507560, 0, 0, SELF_IDS);
  assert(side.selfElementSkillsOf(s, SELF_IDS).length === 1, "初次设置后应为 1 条");
  s = side.setSelfElementSkill(s, 507560, 4, 1, SELF_IDS);
  // 新口径：设第二只替换第一只，整阵只保留一条
  assert(s.formation.sc.ts.s.length === 1, "整阵只保留一条幻元技条目：" + JSON.stringify(s.formation.sc.ts.s));
  const list = side.selfElementSkillsOf(s, SELF_IDS);
  assert(list.length === 1 && list[0].casterSlot === 4 && list[0].index === 1, "设第二只替换第一只，只保留 4 号格");
  // 同一格重复设置：替换该格那一条而不是追加
  const sReplaced = side.setSelfElementSkill(s, 507560, 4, 2, SELF_IDS);
  assert(sReplaced.formation.sc.ts.s.length === 1, "同一格重复设置应依然只有 1 条");
  assert(side.selfElementSkillsOf(sReplaced, SELF_IDS)[0].index === 2, "同一格重复设置应更新 index");
  // 清空指定格：只删该格
  const cleared4 = side.setSelfElementSkill(sReplaced, null, 4, 0, SELF_IDS);
  assert(side.selfElementSkillsOf(cleared4, SELF_IDS).length === 0, "清空 4 号格后应无幻元技");
  // 导入存在多条时清空指定格：只删该格
  const multi = side.normalizeSide({
    formation: {
      ps: [{ p: 0, r: 7560 }, { p: 4, r: 7560 }],
      sc: { ts: { s: [{ i: 507560, s: [{ p: 0, i: 0 }] }, { i: 507560, s: [{ p: 4, i: 1 }] }] } },
    },
  });
  const cleared0 = side.setSelfElementSkill(multi, null, 0, 0, SELF_IDS);
  const remaining = side.selfElementSkillsOf(cleared0, SELF_IDS);
  assert(remaining.length === 1 && remaining[0].casterSlot === 4, "多条时清空 0 号格后 4 号格条目应保留");
});

await check("G4 幻元技施放者移动/交换跟着换格号，下阵即删除该条", () => {
  let s = side.emptySide();
  s = side.placeMain(s, 0, 7560);
  s = side.placeMain(s, 4, 6982);
  s = side.setSelfElementSkill(s, 507560, 0, 1, SELF_IDS);
  s = side.setElementSkill(s, 507496, 4, SELF_IDS);
  const moved = side.moveMain(s, 0, 7);
  assert(side.selfElementSkillOf(moved, SELF_IDS).casterSlot === 7, "移动后施放者格没跟着改");
  assert(side.elementSkillOf(moved, SELF_IDS).targetSlot === 4, "移动误改了元素技目标格");
  const swapped = side.swapMain(s, 0, 4);
  assert(side.selfElementSkillOf(swapped, SELF_IDS).casterSlot === 4, "交换后施放者格没互换");
  assert(side.elementSkillOf(swapped, SELF_IDS).targetSlot === 0, "交换后元素技目标格没互换");
  // 幻元技施放者下阵：整条删除（只剩元素技）
  const removed = side.removeAt(s, 0);
  assert(side.selfElementSkillOf(removed, SELF_IDS) === null, "施放者下阵后幻元技条目没删");
  assert(side.elementSkillOf(removed, SELF_IDS).skillId === 507496, "下阵误删了元素技条目");
  // 入参不被修改
  assert(side.selfElementSkillOf(s, SELF_IDS).casterSlot === 0, "原阵容被就地修改了");
});

await check("G5 编码逐字等于后端 encode（ts.s 两条条目的紧凑文本与字段顺序）", () => {
  let s = side.emptySide();
  s = side.placeMain(s, 0, 7560);
  s = side.setSelfElementSkill(s, 507560, 0, 1, SELF_IDS);
  s = side.setElementSkill(s, 507496, 4, SELF_IDS);
  s = side.placeMain(s, 4, 6982);
  // 期望文本/代码由 **Python 侧 `formation_code.encode`** 对同一结构算出（独立基准，不是同一份实现自证）：
  //   {ps[{p0r7560}{p4r6982}]sc{ts{s[{s[{p4i0}]i507496}{s[{p0i1}]i507560}]}}}
  const text = "{ps[{p0r7560}{p4r6982}]sc{ts{s[{s[{p4i0}]i507496}{s[{p0i1}]i507560}]}}}";
  const code = "AQ" + Buffer.from(text, "ascii").toString("base64") + "LEGEND";
  assert(side.formationText(s.formation) === text,
    "紧凑文本不一致：" + side.formationText(s.formation));
  assert(side.encodeFormation(s.formation) === code, "编码不一致：" + side.encodeFormation(s.formation));
  // ts.s 结构：先元素技/赋能技、后幻元技，字段名 {i, s:[{p, i}]}
  assert(JSON.stringify(s.formation.sc.ts) === JSON.stringify({ s: [
    { s: [{ p: 4, i: 0 }], i: 507496 }, { s: [{ p: 0, i: 1 }], i: 507560 }] }),
    "ts.s 结构不对：" + JSON.stringify(s.formation.sc.ts));
  // 同一结构二次编码稳定
  assert(side.encodeFormation(JSON.parse(JSON.stringify(s.formation))) === code, "二次编码不稳定");
});

// ---------------------------------------------------------------- H. 形态（自由切换）
// 形态在官方数据里就是独立的 raceId（FORM_CONF 同组），切换只改这一格的 raceId；
// 技能/面板/插件由后端按 raceId 重装，前端只负责改 r、保留 extras、标注徽标、按「同一只」去重。

await check("H1 切主精灵形态：只改 raceId，extras（方案/覆盖/插件）原样保留，入参不被改", () => {
  const s0 = fixture();
  const before = snap(s0);
  const s1 = side.setForm(s0, 0, 6581, "p0");
  assert(s1.formation.ps.find((e) => e.p === 0).r === 6581, "主精灵 raceId 没换成形态 6581");
  assert(snap(s1.extras.p0) === snap(s0.extras.p0), "extras.p0（方案/覆盖/插件）被改动了");
  assert(s1.formation.ps.length === s0.formation.ps.length, "格数被改了");
  assert(snap(s0) === before, "入参（原阵容）被就地修改");
  // 再切回另一形态：同样只改 r
  const s2 = side.setForm(s1, 0, 6576, "p0");
  assert(s2.formation.ps.find((e) => e.p === 0).r === 6576, "切回形态失败");
});

await check("H2 切关联精灵形态：改主人 a.r，契约身份与位置不变", () => {
  const s0 = fixture();                                       // 9 号格是 0 号格的契约精灵 7272（key a8）
  const s1 = side.setForm(s0, 8, 7272 + 0, "a8");             // 同 race：无变化但允许
  assert(side.occupantsAt(s1, 8)[0].race === 7272, "同 race 切换不应改变 race");
  const owner = s1.formation.ps.find((e) => e.a && Number(e.a.p) === 8);
  assert(owner.a.r === 7272 && owner.a.p === 8, "契约记录被破坏");
});

await check("H3 空格 / 键不对：中文拒绝且状态不变", () => {
  const s = fixture();
  const text = errText(() => side.setForm(s, 1, 6581, "p1"));
  assert(text.indexOf("没有这个单位") >= 0, "空格切换没有中文拒绝：" + text);
  const text2 = errText(() => side.setForm(s, 0, 6581, "a0"));
  assert(text2.indexOf("没有这个单位") >= 0, "键不对时没有中文拒绝：" + text2);
  const text3 = errText(() => side.setForm(s, 0, 0, "p0"));
  assert(text3.indexOf("raceId 无效") >= 0, "非法 raceId 没有中文拒绝：" + text3);
  assert(snap(s) === snap(fixture()), "失败后阵容被改动");
});

await check("H4 同一形态组算同一本体：dedupeMap 归组、重复上阵被拒绝、诊断也认", () => {
  const formBase = side.dedupeMap(CATALOG);
  const skinBase = side.baseOfMap(CATALOG);
  assert(formBase(6581) === 6576 && formBase(6576) === 6576, "形态没有归到组代表 raceId");
  assert(skinBase(6855) === 6855, "无形态的精灵被误归组");
  let s = side.placeMain(side.emptySide(), 0, 6576);
  const text = errText(() => side.placeFromLibrary(s, 3, 6581, { baseOf: skinBase, identityOf: formBase }));
  assert(text.indexOf("已在 1 号格") >= 0, "另一形态仍能同时上阵：" + text);
  // 导入的旧存档里已经带两只不同形态：整份诊断要报出来
  const dup = side.normalizeSide({ formation: { ps: [{ p: 0, r: 6576 }, { p: 4, r: 6581 }], sc: {} } });
  const msgs = side.duplicatesIn(dup, skinBase, { identityOf: formBase });
  assert(msgs.length === 1 && msgs[0].indexOf("重复上阵") >= 0, "旧存档里的双形态没有被诊断：" + msgs.join("；"));
});

await check("H6 PVP 实例按皮肤本体匹配：别形态的皮肤不能挂到这一格（用户 2026-10-19 报的问题）", () => {
  // 6671 是 6581 的皮肤；6576/6581 是官方形态表同一组的两只形态
  const skinBase = side.baseOfMap(CATALOG);
  const formBase = side.dedupeMap(CATALOG);
  assert(skinBase(6671) === 6581, "皮肤没有归到本形态本体（会被当成 6576 的皮肤）：" + skinBase(6671));
  assert(skinBase(6581) === 6581, "本体被折进了别的形态：" + skinBase(6581));
  assert(formBase(6671) === 6576, "去重身份没有把皮肤归到形态组：" + formBase(6671));
  // 实例选择按皮肤本体存键：6581 的皮肤存在 6581 键下，不会被当成 6576 的实例
  let s = side.setInstanceChoice(side.emptySide(), 6581, 6671, skinBase);
  assert(side.instanceChoiceOf(s, 6581, skinBase) === 6671, "实例选择没有存在本形态本体键下");
  assert(side.instanceChoiceOf(s, 6576, skinBase) === null, "别形态的实例被当成了 6576 的实例");
  // 同形态本体与皮肤仍是同一本体（皮肤带去重）
  let t = side.placeMain(side.emptySide(), 0, 6581);
  const text = errText(() => side.placeFromLibrary(t, 3, 6671, { baseOf: skinBase, identityOf: formBase }));
  assert(text.indexOf("已在 1 号格") >= 0, "同形态的皮肤没有按本体去重：" + text);
});

await check("H5 布阵格标出形态名（.badge.form），单形态不标", () => {
  const index = meta.buildIndex(CATALOG);
  const nameTable = Object.fromEntries(CATALOG.map((p) => [p.race_id, p.name]));
  let s = side.placeMain(side.emptySide(), 0, 6581);
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "small", names: nameTable, meta: index }));
  const badges = box.querySelectorAll(".badge").filter((node) => node.classList.contains("form"));
  assert(badges.length === 1 && badges[0].textContent === "诛", "形态徽标不对："
    + badges.map((b) => b.textContent).join("|"));
  // 无形态的普通精灵不出现形态徽标
  const plainBox = new StubElement("div");
  plainBox.append(grid.renderGrid(0, side.placeMain(side.emptySide(), 0, 6855),
    { size: "small", names: nameTable, meta: index }));
  assert(plainBox.querySelectorAll(".badge").filter((n) => n.classList.contains("form")).length === 0,
    "无形态精灵被标了形态徽标");
});

// ---------------------------------------------------------------- I. 真实透明头像接入（t3）
// 布阵器/首页阵容卡（同一个 renderGrid）、精灵库、排行榜守阵棋盘都用 assets.avatar 的同一套映射：
// raceId → manifest.peticon.index 的 kind=icon PNG；皮肤/形态就是各自的 raceId；海报永不出现。
const AVATAR_SHA = "0123456789abcdef".repeat(4);
const avatarEntry = (rel, extra) => Object.assign({ rel, kind: "icon", sha256: AVATAR_SHA,
  width: 60, height: 60 }, extra || {});
const AVATAR_MANIFEST = assets.parseManifest({
  peticon: {
    files: {
      "6855": avatarEntry("peticon/6855.png", { race_id: 6855 }),
      "7001": avatarEntry("peticon/7001.png", { race_id: 7001, role: "skin" }),
      "7355": avatarEntry("peticon/7355.png", { race_id: 7355 }),
      "6576": avatarEntry("peticon/6576.png", { race_id: 6576 }),
      "6581": avatarEntry("peticon/6581.png", { race_id: 6581 }),
      // 旧立绘海报残留：即使 manifest 里还在，也不能当头像
      "4242": { rel: "peticon/4242.jpg", kind: "poster", sha256: AVATAR_SHA, width: 239, height: 231 },
    },
    index: { "6855": "peticon/6855.png", "7001": "peticon/7001.png", "7355": "peticon/7355.png",
      "6576": "peticon/6576.png", "6581": "peticon/6581.png", "4242": "peticon/4242.jpg" },
  },
}, { root: "assets/official/" });
assets.setManifest(AVATAR_MANIFEST);

// 自检的 DOM stub 只支持单段类选择器，不能用后代选择器 `.asset-avatar img`
const avatarSrcs = (box) => box.querySelectorAll(".asset-avatar-img").map((img) => img.getAttribute("src") || "");
const relOf = (src) => String(src).split("assets/official/").pop();

await check("I1 布阵九宫格/首页阵容卡：本体、皮肤、形态各按 raceId 显示透明头像 PNG", () => {
  let s = side.placeMain(side.emptySide(), 0, 6855);
  s = side.setForm(s, 0, 6581, "p0");                    // 同一格切成「诛」形态
  s = side.placeMain(s, 3, 7001);                        // 4 号格：灵初皮肤
  const index = meta.buildIndex(CATALOG);
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "large", names: NAMES, meta: index, onCell: () => {} }));
  const srcs = avatarSrcs(box);
  assert(srcs.includes("assets/official/peticon/6581.png"), "形态格没有用形态 raceId 的头像：" + srcs.join("|"));
  assert(srcs.includes("assets/official/peticon/7001.png"), "皮肤格没有用皮肤 raceId 的头像：" + srcs.join("|"));
  assert(srcs.every((src) => !/\.jpe?g$/i.test(src)), "布阵格出现 JPG 海报：" + srcs.join("|"));
  // t9 布局自检：占用格与单位卡带 occupied，空格保持 empty；名称条与角置图标存在，长说明在 title
  const occCell = cellOf(box, 0);
  const emptyCell = cellOf(box, 5);
  assert(occCell.classList.contains("occupied") && !occCell.classList.contains("empty"),
    "占用格缺少 occupied 类：" + occCell.className);
  assert(emptyCell.classList.contains("empty") && !emptyCell.classList.contains("occupied"),
    "空格被标成占用：" + emptyCell.className);
  const unitCard = occCell.querySelectorAll(".sim-unit")[0];
  assert(unitCard.classList.contains("occupied"), "单位卡缺少 occupied 类：" + unitCard.className);
  assert(unitCard.querySelectorAll(".sim-unit-body").length === 1, "单位卡缺少底部名称条容器");
  assert(unitCard.querySelectorAll(".unit-icons").length === 1, "单位卡缺少角置属性/职业图标");
  assert(String(unitCard.getAttribute("title") || "").length > 0, "长说明没有放进 title");
  // 只读迷你棋盘（首页左右阵容卡）走同一个 renderGrid，头像一致
  const mini = new StubElement("div");
  mini.append(grid.renderGrid(0, s, { size: "small", names: NAMES, meta: index }));
  const miniSrcs = avatarSrcs(mini);
  assert(miniSrcs.includes("assets/official/peticon/6581.png")
    && miniSrcs.includes("assets/official/peticon/7001.png"), "首页阵容卡头像与布阵器不一致：" + miniSrcs.join("|"));
});

await check("I2 精灵库：图鉴条目按 raceId 显示透明头像，皮肤/形态同样命中", async () => {
  const pets = [
    { race_id: 6855, name: "[灵初]本体甲", element: 22, job: "1", has_template5: true },
    { race_id: 7001, name: "[灵初]皮肤甲", element: 22, job: "1", has_template5: true },
    { race_id: 6581, name: "[灵初]无尽天命·我自不休", element: 25, job: "1", has_template5: true,
      form: "诛", forms: [{ race_id: 6576, label: "空" }, { race_id: 6581, label: "诛" }] },
  ];
  const savedFetch = globalThis.fetch;
  globalThis.fetch = async () => ({ ok: true, json: async () => ({ pets }) });
  try {
    let picked = null;
    const box = new StubElement("div");
    await library.createLibrary(box, { team: 0, onPick: (pet) => { picked = pet; }, onDropTarget: () => {} });
    const srcs = avatarSrcs(box);
    for (const race of [6855, 7001, 6581]) {
      assert(srcs.includes("assets/official/peticon/" + race + ".png"),
        "精灵库缺少 " + race + " 的透明头像：" + srcs.join("|"));
    }
    assert(srcs.every((src) => !/\.jpe?g$/i.test(src)), "精灵库出现 JPG 海报：" + srcs.join("|"));
    // t9：库卡片用大头像入口与卡片 class，拖拽载荷仍是原来的 pick 对象（A10b 覆盖真实落点）
    assert(box.querySelectorAll(".sim-lib-card").length === pets.length,
      "精灵库没有使用 .sim-lib-card 卡片：" + box.querySelectorAll(".sim-lib-card").length);
    assert(box.querySelectorAll(".asset-avatar.large").length === pets.length,
      "精灵库头像不是 large 尺寸：" + box.querySelectorAll(".asset-avatar.large").length);
    // 点击/拖拽数据契约不变：卡片点击仍是注入的 pick，dragstart 仍写 kind=library 的载荷
    const card = box.querySelectorAll(".sim-lib-card")[0];
    card.dispatchEvent({ type: "click" });
    assert(picked && picked.race_id === 6855, "库卡片点击没有把原 pick 交给 onPick：" + JSON.stringify(picked));
    card.dispatchEvent({ type: "dragstart", dataTransfer: { setData: () => {} } });
    const payload = grid.getDragPayload();
    assert(payload && payload.kind === "library" && payload.pet && payload.pet.race_id === 6855,
      "库卡片拖拽载荷契约变了：" + JSON.stringify(payload));
    grid.clearDragPayload();
  } finally {
    globalThis.fetch = savedFetch;
  }
});

await check("I3 排行榜守阵棋盘：按守阵记录 raceId（含皮肤）取同一套透明头像", () => {
  const cells = arenaData.boardCells({ ps: [{ p: 0, r: 6855 }, { p: 4, r: 7001 }] },
    { "6855": "[灵初]本体甲", "7001": "[灵初]皮肤甲" });
  const occupied = cells.filter((c) => !c.empty);
  assert(occupied.length === 2 && occupied[1].race === 7001, "守阵棋盘没有保留记录里的皮肤 raceId");
  for (const cell of occupied) {
    const node = assets.avatar({ raceId: cell.race, name: cell.name, size: "small" });
    assert(node.classList.contains("has-image") && node.classList.contains("is-icon"),
      "守阵格 " + cell.race + " 没有透明头像：" + node.className);
    assert((node.childNodes[0].getAttribute("src") || "").endsWith("peticon/" + cell.race + ".png"),
      "守阵格头像路径不对：" + node.childNodes[0].getAttribute("src"));
  }
});

await check("I4 旧海报 / 未知单位：不显示海报、不破版，退回属性色首字占位", () => {
  const poster = assets.avatar({ raceId: 4242, name: "[神运]海报甲", elementId: 24 });
  assert(poster.classList.contains("is-fallback") && !poster.classList.contains("has-image")
    && !poster.classList.contains("is-poster"), "残留海报被当头像展示了：" + poster.className);
  const unknown = assets.avatar({ raceId: 9999, name: "[灵初]未知单位", elementId: 22 });
  assert(unknown.classList.contains("is-fallback") && unknown.textContent.length === 1, "未知单位没有文字占位");
  // 任何 DOM 里都不该出现「null」文本（replaceChildren 的经典坑）
  const box = new StubElement("div");
  box.append(poster, unknown);
  assert(box.textContent.indexOf("null") < 0, "占位节点里出现 null 文本：" + box.textContent);
});

// ---------------------------------------------------------------- J. 布阵大格图标放大 + 精灵库官方新品顺序（t3）
await check("J1 布阵大格的属性/职业图标单枚 44px（桌面；缩略格仍是 16px），且仍在右上角容器里", () => {
  const pets = [{ race_id: 6855, base_race_id: 6855, name: "[灵初]本体甲", element: 25, element_name: "神光",
    element_known: true, base_job: "神攻", base_job_known: true, job_names: ["神攻"], job_display_names: ["神攻"],
    job_codes: [22], job_groups: { 基础: ["神攻"] }, special_jobs: [], special_names: [], dual_groups: [],
    has_template5: true }];
  const iconManifest = assets.parseManifest({
    // Flash 原生帧（t15 来源）：属性 25 神光、职业 22 神攻
    flash_native: { files: {
      "attr/神光.png": { kind: "attr", name: "神光", frame: 25, width: 36, height: 36 },
      "job/神攻.png": { kind: "job", name: "神攻", frame: 22, width: 36, height: 36 },
    } },
    peticon: { files: { "6855": avatarEntry("peticon/6855.png", { race_id: 6855 }) },
      index: { "6855": "peticon/6855.png" } },
  }, { root: "assets/official/" });
  assets.setManifest(iconManifest);
  try {
    const index = meta.buildIndex(pets);
    const large = new StubElement("div");
    large.append(grid.renderGrid(0, side.placeMain(side.emptySide(), 0, 6855),
      { size: "large", names: { 6855: "[灵初]本体甲" }, meta: index, onCell: () => {} }));
    const icons = large.querySelectorAll(".unit-icons");
    assert(icons.length === 1, "占用格没有右上角图标容器");
    const nodes = icons[0].querySelectorAll(".asset-icon");
    assert(nodes.length === 2, "属性/职业图标没有都出现：" + nodes.length);
    assert(nodes.every((n) => n.getAttribute("width") === "44" && n.getAttribute("height") === "44"),
      "大格图标不是 44px：" + nodes.map((n) => n.getAttribute("width")).join("|"));
    // 大格的名称条容器还在（图标是角置的，不挤进名称条）
    assert(large.querySelectorAll(".sim-unit-body").length === 1, "大格缺底部名称条容器");
    // 缩略格（首页/结果页）保持原尺寸，不跟着放大
    const small = new StubElement("div");
    small.append(grid.renderGrid(0, side.placeMain(side.emptySide(), 0, 6855),
      { size: "small", names: { 6855: "[灵初]本体甲" }, meta: index }));
    const smallIcons = small.querySelectorAll(".unit-icons")[0].querySelectorAll(".asset-icon");
    assert(smallIcons.length === 2 && smallIcons.every((n) => n.getAttribute("width") === "16"),
      "缩略格图标尺寸变了：" + smallIcons.map((n) => n.getAttribute("width")).join("|"));
  } finally {
    assets.setManifest(AVATAR_MANIFEST);
  }
});

// 官方新品顺序的合成图鉴：**故意不是 raceId 单调**（5000 排第一），前端若自己按 raceId 排就会露馅。
// 真实口径见 docs/research/2026-10-29-本体皮肤faceId与新品顺序.md §9。
const ORDER_RACES = [5000, 7664, 7605, 7532, 6705, 6874, 6984, 7545, 7546, 7549,
  7552, 7560, 7569, 7573, 7580, 7602, 7607, 7616, 7618, 7632,
  7648, 7523, 7529, 7537, 6600];
const ORDER_PETS = ORDER_RACES.map((race, i) => ({
  race_id: race, base_race_id: race, name: "[灵初]新品" + String(i).padStart(2, "0") + "·" + race,
  element: 22, element_name: "神水", element_known: true, base_job: "神攻", base_job_known: true,
  job_names: ["神攻"], job_display_names: ["神攻"], job_codes: [21], job_groups: { 基础: ["神攻"] },
  special_jobs: [], special_names: [], dual_groups: [], has_template5: true, is_whiteboard: false,
  form: null, forms: [], dictionary_id: 6000 - i, online_date: "", online_date_ms: 0,
  freshness: [6000 - i, 0, race],
}));
const ORDER_TEXT = "官方新品顺序：图鉴序号（dictionaryId）倒序 → 同批按 onlineDate 倒序 → raceId 倒序";
const ORDER_CATALOG = { pets: ORDER_PETS, groups: {}, order: { by: "freshness", text: ORDER_TEXT } };
// 默认「隐藏无模板」会挡掉一只（7569）：顺序照旧、只少一只，正好验证筛选不改顺序
const ORDER_VISIBLE = ORDER_RACES.filter((race) => race !== 7569);
const orderCardRaces = (box) => box.querySelectorAll(".sim-lib-card").map((n) => Number(n.getAttribute("title")));

await check("J2 精灵库照后端官方新品顺序渲染：首页是新出的、搜索/清空/翻页都不重排", async () => {
  const orderManifest = assets.parseManifest({ peticon: {
    files: Object.fromEntries(ORDER_RACES.map((race) => [String(race), avatarEntry("peticon/" + race + ".png", { race_id: race })])),
    index: Object.fromEntries(ORDER_RACES.map((race) => [String(race), "peticon/" + race + ".png"])),
  } }, { root: "assets/official/" });
  assets.setManifest(orderManifest);
  try {
    const catalog = { pets: ORDER_PETS.map((p) => (p.race_id === 7569 ? Object.assign({}, p, { has_template5: false }) : p)),
      groups: {}, order: ORDER_CATALOG.order };
    const box = new StubElement("div");
    const lib = await library.createLibrary(box, { team: 0, catalog, onPick: () => {}, onDropTarget: () => {} });
    // ① 第一页就是后端顺序的前 20 只（不是 raceId 升/降序）
    assert(snap(orderCardRaces(box)) === snap(ORDER_VISIBLE.slice(0, 20)),
      "第一页顺序不对：" + orderCardRaces(box).join(","));
    assert(orderCardRaces(box)[0] === 5000, "第一页没有把最新精灵排在最前：" + orderCardRaces(box)[0]);
    assert(box.textContent.indexOf("1 / 2（共 24 只）") >= 0, "分页文案变了：" + box.textContent.slice(-80));
    assert(box.textContent.indexOf(ORDER_TEXT) >= 0, "库没有显示官方顺序说明");
    // ② 点名目标在第一页显示真实 _A PNG（不是字母占位）
    const firstSrcs = avatarSrcs(box);
    for (const race of [7605, 7532]) {
      assert(firstSrcs.includes("assets/official/peticon/" + race + ".png"),
        "第一页缺少 " + race + " 的真实头像：" + firstSrcs.join("|"));
    }
    // ③ 翻页：第二页是后 4 只，顺序继续，不重排、不回头
    const next = box.querySelectorAll("button").find((b) => b.textContent === "▶");
    next.dispatchEvent({ type: "click" });
    assert(snap(orderCardRaces(box)) === snap(ORDER_VISIBLE.slice(20)), "第二页顺序不对：" + orderCardRaces(box).join(","));
    assert(box.textContent.indexOf("2 / 2（共 24 只）") >= 0, "第二页文案不对");
    // ④ 搜索：命中项之间的相对顺序与不筛选时完全一致（子序列）
    lib.filter.text = "新品0";
    lib.refresh();
    const searched = orderCardRaces(box);
    assert(searched.length > 0 && snap(searched) === snap(ORDER_VISIBLE.filter((r) => searched.includes(r))),
      "搜索后顺序变了：" + searched.join(","));
    // ⑤ 清空条件：回到第一页、顺序复原
    const clear = box.querySelectorAll("button").find((b) => b.textContent === "清空条件");
    clear.dispatchEvent({ type: "click" });
    assert(snap(orderCardRaces(box)) === snap(ORDER_VISIBLE.slice(0, 20)),
      "清空条件后首页顺序不对：" + orderCardRaces(box).join(","));
    assert(box.textContent.indexOf("1 / 2（共 24 只）") >= 0, "清空条件后没有回到第 1 页");
    // ⑥ 职业筛选（三组多选）也只删不排
    lib.filter.base = ["神攻"];
    lib.refresh();
    assert(snap(orderCardRaces(box)) === snap(ORDER_VISIBLE.slice(0, 20)),
      "职业筛选后顺序变了：" + orderCardRaces(box).join(","));
  } finally {
    assets.setManifest(AVATAR_MANIFEST);
  }
});

// ---------------------------------------------------------------- K. 属性/职业图标逐格核对（t3 ③ + t8 多图标）
// 真实样本：6705 蛇心之缚·瑟柏娜（属性 21 神草；职业 [38,34]，基础 神盾、特殊「神通灵师」）。
// 官方数据的显示名带「神」，Flash 帧标签是「通灵师」——t8 起按官方编号取帧，特殊与基础**各出一枚**。
await check("K1 6705：属性 神草 + 特殊 通灵师（38→28）+ 基础 神盾三枚同时显示，文字一致", () => {
  const pets = [{
    race_id: 6705, base_race_id: 6705, name: "[灵初]蛇心之缚·瑟柏娜", element: 21, element_name: "神草",
    element_known: true, base_job: "神盾", base_job_known: true, job_names: ["魔法神通灵师", "魔法神盾"],
    job_display_names: ["神通灵师", "神盾"], job_codes: [38, 34],
    job_groups: { 基础: ["神盾"], 特殊: ["通灵师"], 双职: [] },
    special_jobs: [{ code: 38, name: "神通灵师" }], special_names: ["神通灵师"], dual_groups: [],
    has_template5: true,
  }];
  const manifest = assets.parseManifest({
    flash_native: { files: {
      "attr/神草.png": { kind: "attr", name: "神草", frame: 21 },
      "job/通灵师.png": { kind: "job", name: "通灵师", frame: 28 },
      "job/神盾.png": { kind: "job", name: "神盾", frame: 24 },
    } },
    peticon: { files: { "6705": avatarEntry("peticon/6705.png", { race_id: 6705 }) },
      index: { "6705": "peticon/6705.png" } },
  }, { root: "assets/official/" });
  assets.setManifest(manifest);
  try {
    const index = meta.buildIndex(pets);
    const box = new StubElement("div");
    box.append(grid.renderGrid(0, side.placeMain(side.emptySide(), 0, 6705),
      { size: "large", names: { 6705: "[灵初]蛇心之缚·瑟柏娜" }, meta: index, onCell: () => {} }));
    const iconsBox = box.querySelectorAll(".unit-icons")[0];
    const nodes = iconsBox.querySelectorAll(".asset-icon");
    const icons = nodes.map((n) => n.getAttribute("src") || "");
    assert(snap(icons) === snap(["assets/official/attr/神草.png", "assets/official/job/通灵师.png",
      "assets/official/job/神盾.png"]), "三枚图标的顺序/内容不对：" + icons.join("|"));
    assert(nodes.every((n) => n.getAttribute("width") === "44"), "大格图标不是 44px");
    const unit = box.querySelectorAll(".sim-unit")[0];
    const title = String(unit.getAttribute("title") || "");
    assert(title.includes("神草") && title.includes("神通灵师") && title.includes("神盾"),
      "大格 title 缺属性名/特殊/基础职业：" + title);
    // 库卡片副标题与图标同源：基础 + 特殊都在
    assert(library.jobDisplayText(pets[0]) === "神通灵师、神盾",
      "库卡片职业文字不对：" + library.jobDisplayText(pets[0]));
  } finally {
    assets.setManifest(AVATAR_MANIFEST);
  }
});

// t14/t15：两个特殊职业（逗号写法）+ 基础职业 → 官方主剪是双职组合帧，基础职业独立
await check("K2 7560：幻元师_通灵师（组合帧 48）+ 神平衡(23) 两枚，按官方主剪规则", () => {
  const pets = [{
    race_id: 7560, base_race_id: 7560, name: "[灵初]创始开初·昆吾", element: 23, element_name: "神火",
    element_known: true, base_job: "神平衡", base_job_known: true,
    job_names: ["物理幻元师", "物理神通灵师", "物理神平衡"], job_display_names: ["幻元师", "神通灵师", "神平衡"],
    job_codes: [42, 28, 23], job_groups: { 基础: ["神平衡"], 特殊: ["通灵师", "幻元师"], 双职: ["幻元通灵"] },
    special_jobs: [{ code: 42, name: "幻元师" }, { code: 28, name: "神通灵师" }],
    special_names: ["幻元师", "神通灵师"], dual_groups: ["幻元通灵"], has_template5: true,
  }];
  const manifest = assets.parseManifest({
    flash_native: { files: {
      "attr/神火.png": { kind: "attr", name: "神火", frame: 23 },
      "job/幻元师.png": { kind: "job", name: "幻元师", frame: 47 },
      "job/通灵师.png": { kind: "job", name: "通灵师", frame: 28 },
      "job/神平衡.png": { kind: "job", name: "神平衡", frame: 23 },
      // 官方逗号写法主剪用的组合帧（279 帧标签语序：幻元师_通灵师）
      "job/幻元师_通灵师.png": { kind: "job", name: "幻元师_通灵师", frame: 48 },
    } },
    peticon: { files: { "7560": avatarEntry("peticon/7560.png", { race_id: 7560 }) },
      index: { "7560": "peticon/7560.png" } },
  }, { root: "assets/official/" });
  assets.setManifest(manifest);
  try {
    const index = meta.buildIndex(pets);
    const box = new StubElement("div");
    box.append(grid.renderGrid(0, side.placeMain(side.emptySide(), 0, 7560),
      { size: "large", names: { 7560: "[灵初]创始开初·昆吾" }, meta: index, onCell: () => {} }));
    const icons = box.querySelectorAll(".unit-icons")[0].querySelectorAll(".asset-icon")
      .map((n) => n.getAttribute("src") || "");
    assert(snap(icons) === snap(["assets/official/attr/神火.png", "assets/official/job/幻元师_通灵师.png",
      "assets/official/job/神平衡.png"]),
      "官方组合帧/基础职业/顺序不对：" + icons.join("|"));
    assert(!icons.some((src) => src.endsWith("/job/幻元师.png") || src.endsWith("/job/通灵师.png")),
      "组合模式下又拆出了成分：" + icons.join("|"));
  } finally {
    assets.setManifest(AVATAR_MANIFEST);
  }
});

// t8：未知特殊职业只有文字，不拿基础或其他职业图标顶
await check("K3 未知特殊职业：出文字徽标，基础职业照常出图，不冒充别的职业", async () => {
  const pets = [{
    race_id: 6600, base_race_id: 6600, name: "[灵初]未知职业样本", element: 22, element_name: "神水",
    element_known: true, base_job: "神盾", base_job_known: true, job_names: ["魔法神盾", "未知职业 99"],
    job_display_names: ["神盾", "未知职业 99"], job_codes: [99, 34],
    job_groups: { 基础: ["神盾"], 特殊: [], 双职: [] },
    special_jobs: [{ code: 99, name: "未知职业 99" }], special_names: ["未知职业 99"], dual_groups: [],
    has_template5: true,
  }];
  const manifest = assets.parseManifest({
    flash_native: { files: {
      "attr/神水.png": { kind: "attr", name: "神水", frame: 22 },
      "job/神盾.png": { kind: "job", name: "神盾", frame: 24 },
    } },
    peticon: { files: { "6600": avatarEntry("peticon/6600.png", { race_id: 6600 }) },
      index: { "6600": "peticon/6600.png" } },
  }, { root: "assets/official/" });
  assets.setManifest(manifest);
  try {
    const index = meta.buildIndex(pets);
    const box = new StubElement("div");
    box.append(grid.renderGrid(0, side.placeMain(side.emptySide(), 0, 6600),
      { size: "large", names: { 6600: "[灵初]未知职业样本" }, meta: index, onCell: () => {} }));
    const nodes = box.querySelectorAll(".unit-icons")[0].querySelectorAll(".asset-icon");
    assert(nodes.length === 3, "图标数量不对（属性 + 未知文字 + 基础）：" + nodes.length);
    assert(nodes[1].tagName === "SPAN" && nodes[1].classList.contains("asset-job-unknown"),
      "未知职业没有出文字徽标：" + nodes[1].tagName + "/" + nodes[1].className);
    assert(/未知职业 99|职业 99/.test(nodes[1].getAttribute("title") || ""),
      "未知职业文字没写清编号：" + nodes[1].getAttribute("title"));
    assert(nodes[2].getAttribute("src") === "assets/official/job/神盾.png",
      "基础职业图标没有照常显示：" + nodes[2].getAttribute("src"));
  } finally {
    assets.setManifest(AVATAR_MANIFEST);
  }
});

// t8：精灵库与阵格用同一套多图标映射
await check("K4 精灵库：同一只 6705 的卡片也出 属性 + 通灵师 + 神盾 三枚图标", async () => {
  const pets = [{
    race_id: 6705, base_race_id: 6705, name: "[灵初]蛇心之缚·瑟柏娜", element: 21, element_name: "神草",
    element_known: true, base_job: "神盾", base_job_known: true,
    job_names: ["魔法神通灵师", "魔法神盾"], job_display_names: ["神通灵师", "神盾"], job_codes: [38, 34],
    job_groups: { 基础: ["神盾"], 特殊: ["通灵师"], 双职: [] },
    special_jobs: [{ code: 38, name: "神通灵师" }], special_names: ["神通灵师"], dual_groups: [],
    has_template5: true, form: null, forms: [],
  }];
  const manifest = assets.parseManifest({
    flash_native: { files: {
      "attr/神草.png": { kind: "attr", name: "神草", frame: 21 },
      "job/通灵师.png": { kind: "job", name: "通灵师", frame: 28 },
      "job/神盾.png": { kind: "job", name: "神盾", frame: 24 },
    } },
    peticon: { files: { "6705": avatarEntry("peticon/6705.png", { race_id: 6705 }) },
      index: { "6705": "peticon/6705.png" } },
  }, { root: "assets/official/" });
  assets.setManifest(manifest);
  try {
    const box = new StubElement("div");
    await library.createLibrary(box, { team: 0, catalog: { pets, groups: {} }, onPick: () => {}, onDropTarget: () => {} });
    const metaBox = box.querySelectorAll(".item-meta")[0];
    const srcs = metaBox.querySelectorAll(".asset-icon").map((n) => n.getAttribute("src") || "");
    assert(snap(srcs) === snap(["assets/official/attr/神草.png", "assets/official/job/通灵师.png",
      "assets/official/job/神盾.png"]), "库卡片图标与阵格不一致：" + srcs.join("|"));
  } finally {
    assets.setManifest(AVATAR_MANIFEST);
  }
});

await check("K5 元素技/幻元技生效后修改受作用目标的属性图标（同格神使不改、同属性不高亮、未知覆盖不退回原图）", () => {
  const pets = [
    { race_id: 6705, base_race_id: 6705, name: "[灵初]蛇心之缚·瑟柏娜", element: 21, element_name: "神草",
      element_known: true, base_job: "神盾", base_job_known: true, job_codes: [38, 34],
      special_jobs: [{ code: 38, name: "神通灵师" }] },
    { race_id: 7560, base_race_id: 7560, name: "[灵初]创始开初·昆吾", element: 23, element_name: "神火",
      element_known: true, base_job: "神平衡", base_job_known: true, job_codes: [42, 33],
      special_jobs: [{ code: 42, name: "幻元师" }] },
    { race_id: 6986, base_race_id: 6986, name: "[灵初]神使乙", element: 25, element_name: "神光",
      element_known: true, base_job: "神速", base_job_known: true, job_codes: [21], special_jobs: [] },
  ];
  const manifest = assets.parseManifest({
    flash_native: { files: {
      "attr/神草.png": { kind: "attr", name: "神草", frame: 21 },
      "attr/神火.png": { kind: "attr", name: "神火", frame: 23 },
      "attr/神暗.png": { kind: "attr", name: "神暗", frame: 24 },
      "attr/神光.png": { kind: "attr", name: "神光", frame: 25 },
      "attr/神无极.png": { kind: "attr", name: "神无极", frame: 27 },
      "job/通灵师.png": { kind: "job", name: "通灵师", frame: 28 },
      "job/幻元师.png": { kind: "job", name: "幻元师", frame: 47 },
      "job/神盾.png": { kind: "job", name: "神盾", frame: 24 },
      "job/神平衡.png": { kind: "job", name: "神平衡", frame: 23 },
      "job/神速.png": { kind: "job", name: "神速", frame: 21 },
    } },
    peticon: { files: {}, index: {} },
  }, { root: "assets/official/" });
  assets.setManifest(manifest);
  try {
    const index = meta.buildIndex(pets);
    const selfSkillIds = new Set([756001]);
    const elementSkills = [{ id: 507396, name: "灵初元素极转化技", element: "27", element_name: "神无极" }];
    const selfSkills = [{ id: 756001, name: "昆吾幻元技", attributes: [{ index: 0, element: "24", name: "神暗" }, { index: 1, element: "23", name: "神火" }] }];
    // 格 0: 主精灵 6705（神草）+ 同格神使 6986（神光），被元素技改为神无极
    // 格 4: 幻元师 7560（神火），用幻元技 index=0 改为神暗
    let s = side.placeMain(side.emptySide(), 0, 6705);
    s = side.setLink(s, 0, 6986, "神使", 0, { carryKindOf: () => "神使" });
    s = side.placeMain(s, 4, 7560);
    s = side.setElementSkill(s, 507396, 0, selfSkillIds);
    s = side.setSelfElementSkill(s, 756001, 4, 0, selfSkillIds);
    const overrides = side.elementOverridesOf(s, selfSkillIds, elementSkills, selfSkills);

    for (const sz of ["large", "small"]) {
      const box = new StubElement("div");
      box.append(grid.renderGrid(0, s, {
        size: sz,
        names: { 6705: "瑟柏娜", 7560: "昆吾", 6986: "神使乙" },
        meta: index,
        elementOverrides: overrides,
      }));
      const cell0Units = cellOf(box, 0).querySelectorAll(".sim-unit");
      const main0Attr = cell0Units[0].querySelectorAll(".asset-attr")[0];
      const servant0Attr = cell0Units[1].querySelectorAll(".asset-attr")[0];
      assert(main0Attr.getAttribute("src") === "assets/official/attr/神无极.png",
        sz + " 元素技目标格主精灵图标未改成神无极：" + main0Attr.getAttribute("src"));
      assert(main0Attr.classList.contains("asset-attr-override"),
        sz + " 元素技改属性后缺少 asset-attr-override 类");
      assert(/元素技.*原神草/.test(main0Attr.getAttribute("title") || ""),
        sz + " 元素技属性图标 title 缺少来源/原属性：" + main0Attr.getAttribute("title"));
      assert(servant0Attr.getAttribute("src") === "assets/official/attr/神光.png"
        && !servant0Attr.classList.contains("asset-attr-override"),
        sz + " 同格神使属性图标被误改：" + servant0Attr.getAttribute("src"));

      const cell4Attr = cellOf(box, 4).querySelectorAll(".asset-attr")[0];
      assert(cell4Attr.getAttribute("src") === "assets/official/attr/神暗.png",
        sz + " 幻元技施放者图标未改成神暗：" + cell4Attr.getAttribute("src"));
      assert(cell4Attr.classList.contains("asset-attr-override"),
        sz + " 幻元技改属性后缺少 asset-attr-override 类");
      assert(/幻元.*原神火/.test(cell4Attr.getAttribute("title") || ""),
        sz + " 幻元技属性图标 title 缺少来源/原属性：" + cell4Attr.getAttribute("title"));
    }

    // 幻元技选成自身原属性（index=1 -> 神火）：图标为神火，不加 override 高亮
    const sSame = side.setSelfElementSkill(s, 756001, 4, 1, selfSkillIds);
    const sameBox = new StubElement("div");
    sameBox.append(grid.renderGrid(0, sSame, {
      size: "large",
      meta: index,
      elementOverrides: side.elementOverridesOf(sSame, selfSkillIds, elementSkills, selfSkills),
    }));
    const sameAttr = cellOf(sameBox, 4).querySelectorAll(".asset-attr")[0];
    assert(sameAttr.getAttribute("src") === "assets/official/attr/神火.png"
      && !sameAttr.classList.contains("asset-attr-override"),
      "幻元成原属性不应标 override：" + sameAttr.className);

    // 仅传 { name, source } 也能识别新图标；未知属性名走文字降级，绝不回退旧图标
    const customBox = new StubElement("div");
    customBox.append(grid.renderGrid(0, s, {
      size: "large",
      meta: index,
      elementOverrides: { 0: { name: "神暗", source: "幻元" }, 4: { name: "未登记新属性", source: "元素技" } },
    }));
    assert(cellOf(customBox, 0).querySelectorAll(".asset-attr")[0].getAttribute("src") === "assets/official/attr/神暗.png",
      "无 element_id 的覆盖未按中文名找到神暗图标");
    const unkAttr = cellOf(customBox, 4).querySelectorAll(".asset-attr")[0];
    assert(unkAttr.tagName === "SPAN" && unkAttr.classList.contains("asset-attr-override"),
      "未知属性覆盖退回旧图或未降级文字：" + unkAttr.tagName + "/" + unkAttr.getAttribute("src"));
  } finally {
    assets.setManifest(AVATAR_MANIFEST);
  }
});

// ---------------------------------------------------------------- 汇总
const failed = results.filter((r) => !r.ok);
for (const r of results) {
  if (!r.ok) console.log("失败  " + r.name + "：" + r.why);
}
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);


