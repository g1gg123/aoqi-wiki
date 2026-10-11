#!/usr/bin/env node
// 关联选择器（「契约 / 召唤」合并入口 + 携带入口「神使」）的前端行为自检。
// 用最小 DOM stub **真实执行** editor.js 的 mountLinkBox 与 link.js / side.js 的逻辑，
// 不匹配源码字符串、也不复制一份实现当测试对象。
// 由 tests/sim/test_link_selector_frontend.py 调用；也可单独运行：
//   node web/js/sim/link.selftest.mjs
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
    this._value = undefined;
    this._listeners = {};
    this._attributes = {};
  }
  get children() { return this.childNodes.filter((c) => c instanceof StubNode); }
  get textContent() { return this.childNodes.map((c) => (c instanceof StubNode ? c.textContent : String(c))).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  get options() { return this.children.filter((c) => c.tagName === "OPTION"); }
  // 与真实 <select> 同一口径：value 选中对应项，没设过就看 selected 属性，再退回第一项
  get selectedIndex() {
    if (this._value !== undefined) {
      const hit = this.options.findIndex((o) => (o.getAttribute("value") || o.textContent) === this._value);
      return hit;
    }
    const marked = this.options.findIndex((o) => o.getAttribute("selected") !== null);
    return marked >= 0 ? marked : (this.options.length ? 0 : -1);
  }
  get value() {
    if (this._value !== undefined) return this._value;
    const opt = this.options[this.selectedIndex];
    return opt ? (opt.getAttribute("value") || opt.textContent) : "";
  }
  set value(v) { this._value = String(v); }
  get disabled() { return this.getAttribute("disabled") !== null; }
  set disabled(value) { if (value) this.setAttribute("disabled", ""); else delete this._attributes.disabled; }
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
  setAttribute(key, value) { this._attributes[key] = String(value); if (key === "class") this.className = String(value); }
  getAttribute(key) { return key in this._attributes ? this._attributes[key] : null; }
  scrollIntoView() {}
  remove() { if (this.parentNode) this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this); }
}

globalThis.Node = StubNode;
globalThis.document = {
  body: new StubElement("body"),
  createElement: (tag) => new StubElement(tag),
  addEventListener: () => {},
  getElementById: () => null,
  querySelector: () => null,
  querySelectorAll: () => [],
};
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

const side = await load("side.js");
const link = await load("link.js");
await load("store.js");
const editor = await load("editor.js");
const grid = await load("grid.js");
const unitSettings = await load("unit.js");
const apiModule = await import(pathToFileURL(path.join(here, "../api.js")).href);
const store = await load("store.js");

// ---------------------------------------------------------------- 断言脚手架
const results = [];
const assert = (cond, why) => { if (!cond) throw new Error(why); };
async function check(name, fn) {
  try { await fn(); results.push({ name, ok: true }); }
  catch (err) { results.push({ name, ok: false, why: err && err.message ? err.message : String(err) }); }
}
const tick = () => new Promise((r) => setTimeout(r, 0));
const flush = async (n) => { for (let i = 0; i < (n || 6); i++) await tick(); };
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };

// ---------------------------------------------------------------- 真实数据口径的夹具
// 官方 CarryConfigXML 的三类：神使（type 4）、天觉召唤（8）、书灵（16）。
// 真实的灵初例子：7078（只有神使）→ 6862/7012/7076；7580（只有天觉召唤）→ 7573/7607；
// 6764（只有书灵）→ 6761；9999 完全没有携带关系。
const NAMES = {
  7078: "[灵初]终愿希望·夏因",
  6862: "[灵初]无终轮回·正理",
  7012: "[灵初]神昼光冕·拉斐尔",
  7076: "[灵初]欲梦蹁跹·欲蝶",
  7580: "[灵初]断界终湮·路因加德",
  7573: "[灵初]终湮魔誓·路因加德",
  7607: "[灵初]凛冬之心·阿里阿德涅",
  6764: "[灵初]终骸噬神·薄伽丘",
  6761: "[灵初]青穹掠风·阿特拉斯",
  7346: "[灵初]万界寻观·塔梨",
  9999: "[灵初]普通精灵",
  8888: "[灵初]缺模板·某神使",
  7001: "[灵初]某召唤师",
  6982: "[灵初]某契约精灵",
  6983: "[灵初]另一只契约精灵",
  6001: "[灵初]同名精灵",
  6002: "[灵初]同名精灵",
};
const CATALOG = Object.keys(NAMES).map((r) => ({ race_id: Number(r), base_race_id: Number(r), name: NAMES[r] }));
const BASE_OF = side.baseOfMap(CATALOG);
const BY_RACE = { 7001: { job_groups: { "特殊": ["神召唤师"] } } };
const MODELED = ["神使"];

const cand = (base, kind, label, extra) => Object.assign({
  base_race_id: base, races: [base], kind, label, desc: label + "：官方说明原文",
  gimmick: "玩法", name: NAMES[base] || "", buildable: true, reason: null,
}, extra || {});
const carryOf = (candidates, extra) => Object.assign({
  owner: 0, owner_base: 0, candidates, available: true, reason: null, modeled_kinds: MODELED,
}, extra || {});
const summonOf = (contracts, extra) => Object.assign({
  owner: 0, contracts, summoner_rank: contracts.length ? 0 : null, default_owner: null, reason: null,
}, extra || {});

const CARRY = {
  7078: carryOf([cand(6862, "神使", "携同"), cand(7012, "神使", "携同"), cand(7076, "神使", "携同")]),
  7580: carryOf([cand(7573, "天觉召唤", "唤梦之湮"), cand(7607, "天觉召唤", "唤梦之湮")]),
  6764: carryOf([cand(6761, "书灵", "不朽书灵")]),
  9999: carryOf([]),
  8888: carryOf([cand(8888, "神使", "携同", { buildable: false, reason: "缺少养成模板 5（模板键 8888）" }),
                 cand(7573, "天觉召唤", "唤梦之湮")]),
};
const SUMMON = {
  7001: summonOf([{ race_id: 6982, name: NAMES[6982], coeff: 120 },
                  { race_id: 6983, name: NAMES[6983], coeff: 100 }]),
  6694: summonOf([{ race_id: 6686, name: "[灵初]紫宸华绶·菲娜娜", coeff: 1 },
                 { race_id: 6692, name: "[灵初]王权统御·嬴政", coeff: 1 }]),
  7078: summonOf([]),
  7580: summonOf([]),
};

const mkSide = (ps) => side.normalizeSide({ formation: { ps, sc: {} } });
const emptyCarry = () => carryOf([]);
const emptySummon = () => summonOf([]);

// ---------------------------------------------------------------- DOM 读取与交互
function all(node, tag) {
  const out = [];
  const walk = (n) => {
    for (const c of n.childNodes) {
      if (!(c instanceof StubNode)) continue;
      if (c.tagName === tag) out.push(c);
      walk(c);
    }
  };
  walk(node);
  return out;
}
const selects = (box) => all(box, "SELECT");
const ownerSelect = (box) => selects(box)[0];
const raceSelect = (box) => selects(box)[1];
const targetSelect = (box) => selects(box)[2];
const optionTexts = (select) => (select ? select.options.map((o) => o.textContent) : null);
const radios = (box) => all(box, "INPUT");
const radioLabels = (box) => radios(box).map((i) => (i.parentNode ? i.parentNode.textContent : ""));
const buttonByText = (box, text) => all(box, "BUTTON").find((b) => b.textContent === text);
// 「当前：…」那一行（旧关联的名称与种类必须在这行上就能看到，不能只靠候选列表）
const currentLine = (box) => all(box, "DIV").find((d) => d.textContent.indexOf("当前：") === 0);
const change = (node, value) => { if (value !== undefined) node.value = String(value); node.dispatchEvent({ type: "change" }); };
const click = (node) => node.dispatchEvent({ type: "click" });

function harness(s, state, o) {
  const opt = o || {};
  const calls = [];
  const box = new StubElement("div");
  const seen = { changed: [], info: [], fail: [] };
  const opts = {
    state, side: s, names: NAMES, byRace: BY_RACE, baseOf: BASE_OF, team: opt.team || 0,
    load: {
      carry: (race) => { calls.push("carry:" + race);
        return opt.carry ? opt.carry(race) : Promise.resolve(CARRY[race] || emptyCarry()); },
      summon: (race) => { calls.push("summon:" + race);
        return opt.summon ? opt.summon(race) : Promise.resolve(SUMMON[race] || emptySummon()); },
    },
    onChange: (next) => { seen.changed.push(next); if (opt.onChange) opt.onChange(next); },
    onInfo: (m) => seen.info.push(m),
    onFail: (e) => seen.fail.push(e),
  };
  return { box, opts, seen, calls, state, run: () => editor.mountLinkBox(box, opts) };
}
const stateFor = (entry) => { const s = link.createLinkState(); if (entry) s.entry = entry; return s; };
const stateOf = (h) => h.state;

// ---------------------------------------------------------------- R1 名称
await check("R1 携带候选以真实精灵名开头，不拿携同/唤梦之湮当名字", async () => {
  const h = harness(mkSide([{ p: 0, r: 7580 }]), stateFor("神使"));
  await h.run();
  const texts = optionTexts(raceSelect(h.box)).slice(1);
  assert(texts.length === 2, "天觉召唤候选没出来：" + JSON.stringify(optionTexts(raceSelect(h.box))));
  assert(texts[0].indexOf("终湮魔誓·路因加德") === 0, "第一项没有以精灵名开头：" + texts[0]);
  assert(texts[1].indexOf("凛冬之心·阿里阿德涅") === 0, "第二项没有以精灵名开头：" + texts[1]);
  assert(texts.every((t) => t.indexOf("唤梦之湮") < 0), "仍在用玩法标签当名字：" + JSON.stringify(texts));
  assert(texts[0].indexOf("天觉召唤") >= 0, "没有标出携带种类：" + texts[0]);
});

await check("R1 真神使候选同样用精灵名（同一玩法标签下可分辨）", async () => {
  const h = harness(mkSide([{ p: 0, r: 7078 }]), stateFor("神使"));
  await h.run();
  const texts = optionTexts(raceSelect(h.box)).slice(1);
  assert(texts.length === 3, "神使候选数量不对：" + JSON.stringify(texts));
  assert(new Set(texts).size === 3, "候选互相分不清：" + JSON.stringify(texts));
  assert(texts[0].indexOf("无终轮回·正理") === 0 && texts[0].indexOf("神使") >= 0, texts[0]);
});

// ---------------------------------------------------------------- R2 名称回退链
await check("R2 名称缺失时回退到本体/允许 race 的图鉴名，最后给明确 raceId", async () => {
  const data = { 4242: carryOf([
    { base_race_id: 5001, races: [5001], kind: "神使", label: "携同", name: "", buildable: true },
    { base_race_id: 6862, races: [6862], kind: "神使", label: "携同", name: "", buildable: true },
    { base_race_id: 6003, races: [6001], kind: "神使", label: "携同", name: "", buildable: true },
  ]) };
  const h = harness(mkSide([{ p: 0, r: 4242 }]), stateFor("神使"),
    { carry: (race) => Promise.resolve(data[race] || emptyCarry()) });
  await h.run();
  const texts = optionTexts(raceSelect(h.box)).slice(1);
  assert(texts[0] === "未知精灵（raceId 5001）（神使）", "缺名字时没有给出明确 raceId：" + texts[0]);
  assert(texts[0].indexOf("携同") < 0, "回退链里混进了玩法标签：" + texts[0]);
  assert(texts[1].indexOf("无终轮回·正理") === 0, "没有回退到本体图鉴名：" + texts[1]);
  assert(texts[2].indexOf("同名精灵") === 0, "没有回退到允许 race 的图鉴名：" + texts[2]);
});

// ---------------------------------------------------------------- R3 短名碰撞
await check("R3 短名碰撞时用本体 raceId 区分，完整文本可展开", async () => {
  const h = harness(mkSide([{ p: 0, r: 6001 }]), stateFor("神使"),
    { carry: () => Promise.resolve(carryOf([cand(6001, "神使", "携同"), cand(6002, "神使", "携同")])) });
  await h.run();
  const rs = raceSelect(h.box);
  const texts = optionTexts(rs).slice(1);
  assert(texts.length === 2 && texts[0] !== texts[1], "短名碰撞没有区分：" + JSON.stringify(texts));
  assert(texts[0].indexOf("本体 6001") >= 0 && texts[1].indexOf("本体 6002") >= 0,
    "没有带上本体 raceId：" + JSON.stringify(texts));
  const full = all(h.box, "DIV").filter((d) => d.className.indexOf("long-text-full") >= 0)[0];
  assert(full, "没有可展开的完整文本节点");
  change(rs, 6001);                                     // 选中碰撞的第一项
  assert(full.textContent === texts[0], "展开文本与候选不一致：" + full.textContent);
  change(rs, 6002);
  assert(full.textContent === texts[1], "换候选后展开文本没跟着变：" + full.textContent);
});

// ---------------------------------------------------------------- R4 主人资格
await check("R4 神使入口只列有官方携带关系的主人（天觉/书灵主人必须在）", async () => {
  const h = harness(mkSide([{ p: 0, r: 9999 }, { p: 1, r: 7580 }, { p: 2, r: 6764 }, { p: 3, r: 7078 }]),
    stateFor("神使"));
  await h.run();
  const owners = optionTexts(ownerSelect(h.box));
  assert(owners.length === 3, "主人列表不对：" + JSON.stringify(owners));
  assert(owners.join("|").indexOf("普通精灵") < 0, "没有携带关系的主人也进了下拉：" + JSON.stringify(owners));
  assert(owners.join("|").indexOf("路因加德") >= 0, "只有天觉召唤的主人不该被排除：" + JSON.stringify(owners));
  assert(owners.join("|").indexOf("薄伽丘") >= 0, "只有书灵的主人不该被排除：" + JSON.stringify(owners));
  // 三类候选都要在同一个入口下可见
  const kinds = [];
  for (const slot of [1, 2, 3]) {
    change(ownerSelect(h.box), slot);
    await flush();
    const texts = optionTexts(raceSelect(h.box)).slice(1);
    kinds.push(texts.join("；"));
  }
  assert(kinds[0].indexOf("天觉召唤") >= 0, "天觉召唤候选被藏起来了：" + kinds[0]);
  assert(kinds[1].indexOf("书灵") >= 0, "书灵候选被藏起来了：" + kinds[1]);
  assert(kinds[2].indexOf("神使") >= 0, "神使候选被藏起来了：" + kinds[2]);
});

// ---------------------------------------------------------------- R5 接口不可用
await check("R5 携带接口不可用时给中文原因、禁用设定、不回退全图鉴", async () => {
  const reason = "官方携带关系表 CarryConfigXML 不可用（资源缺失或解析失败），无法给出神使候选";
  const h = harness(mkSide([{ p: 0, r: 7078 }, { p: 1, r: 9999 }]), stateFor("神使"),
    { carry: () => Promise.resolve(carryOf([], { available: false, reason, modeled_kinds: [] })) });
  await h.run();
  const owners = optionTexts(ownerSelect(h.box));
  assert(owners.length === 1, "不该列出任何主人：" + JSON.stringify(owners));
  assert(h.box.textContent.indexOf("不可用") >= 0, "没有显示中文原因：" + h.box.textContent);
  assert(optionTexts(raceSelect(h.box)).length === 1, "不该回退到全图鉴候选：" + JSON.stringify(optionTexts(raceSelect(h.box))));
  assert(buttonByText(h.box, "设定").disabled === true, "没有可用候选时「设定」必须禁用");
});

await check("R5 接口报错时同样只用中文原因解释，不伪造候选", async () => {
  const h = harness(mkSide([{ p: 0, r: 7078 }]), stateFor("神使"),
    { carry: () => Promise.reject(new Error("请求失败：HTTP 503")) });
  await h.run();
  assert(optionTexts(ownerSelect(h.box)).length === 1, "报错时不该列主人：" + JSON.stringify(optionTexts(ownerSelect(h.box))));
  assert(h.box.textContent.indexOf("503") >= 0, "没有把接口错误显示出来：" + h.box.textContent);
  assert(buttonByText(h.box, "设定").disabled === true, "报错时「设定」必须禁用");
});

await check("R5 主人没有候选时说明原因，不列进下拉", async () => {
  const h = harness(mkSide([{ p: 0, r: 9999 }]), stateFor("神使"));
  await h.run();
  assert(optionTexts(ownerSelect(h.box)).length === 1, "没有携带关系的主人不该出现：" + JSON.stringify(optionTexts(ownerSelect(h.box))));
  assert(h.box.textContent.indexOf("本方没有可携带神使、天觉召唤或书灵的主人") >= 0, "缺少中文说明：" + h.box.textContent);
});

// ---------------------------------------------------------------- R6 缺模板 / 未建模
await check("R6 缺模板与尚未建模的候选都要显示真实名+种类+原因，并禁止设定", async () => {
  const h = harness(mkSide([{ p: 0, r: 8888 }]), stateFor("神使"));
  await h.run();
  const opts = raceSelect(h.box).options;
  const texts = opts.map((o) => o.textContent);
  assert(texts.length === 3, "候选数量不对：" + JSON.stringify(texts));
  assert(texts[1].indexOf("缺模板·某神使") === 0 && texts[1].indexOf("神使") >= 0, "缺模板候选没有真实名+种类：" + texts[1]);
  assert(texts[1].indexOf("缺少养成模板 5") >= 0 && opts[1].disabled, "缺模板候选没有原因或没禁用：" + texts[1]);
  assert(texts[2].indexOf("终湮魔誓·路因加德") === 0 && texts[2].indexOf("天觉召唤") >= 0,
    "天觉召唤候选被隐藏或没标种类：" + texts[2]);
  assert(typeof link.UNMODELED_REASON === "string" && texts[2].indexOf(link.UNMODELED_REASON) >= 0 && opts[2].disabled,
    "尚未建模的种类必须说明原因并禁用：" + texts[2]);
  assert(h.box.textContent.indexOf("没有官方可携带的神使") < 0, "不能误报「没有官方关系」：" + h.box.textContent);
  assert(buttonByText(h.box, "设定").disabled === true, "没有可用候选时「设定」必须禁用");
});

await check("R6 buildable=true 的天觉召唤也不能被设定（不能冒充已支持）", async () => {
  const h = harness(mkSide([{ p: 0, r: 7580 }]), stateFor("神使"));
  await h.run();
  const opts = raceSelect(h.box).options;
  assert(opts.length === 3, "候选数量不对");
  assert(opts.slice(1).every((o) => o.disabled), "天觉召唤候选不该可设定：" + JSON.stringify(opts.map((o) => o.textContent)));
  assert(buttonByText(h.box, "设定").disabled === true, "全部候选不可用时「设定」必须禁用");
});

await check("R6 同一本体被两种携带方式登记时按已建模的那一类判定，种类不丢失", async () => {
  // 后端按本体合并，但保留 kinds：只要有一类是已建模的（神使）就能设定，标签要把两类都写出来
  const h = harness(mkSide([{ p: 0, r: 7078 }]), stateFor("神使"),
    { carry: () => Promise.resolve(carryOf([
      Object.assign(cand(6862, "天觉召唤", "唤梦之湮"), { kinds: ["神使", "天觉召唤"], modeled_races: [6862] }),
      Object.assign(cand(7012, "书灵", "不朽书灵"), { kinds: ["书灵"] }),
    ])) });
  await h.run();
  const opts = raceSelect(h.box).options;
  const texts = opts.map((o) => o.textContent);
  assert(texts[1].indexOf("神使") >= 0 && texts[1].indexOf("天觉召唤") >= 0, "合并后丢了携带种类：" + texts[1]);
  assert(!opts[1].disabled, "含已建模种类的候选不该被禁用：" + texts[1]);
  assert(opts[2].disabled && texts[2].indexOf(link.UNMODELED_REASON) >= 0, "只有未建模种类的候选必须禁用：" + texts[2]);
  assert(buttonByText(h.box, "设定").disabled === false, "有可用候选时「设定」不该禁用");
});

// ---------------------------------------------------------------- R7 两个主入口
await check("R6 多类携带按后端精确 race 设定，空列表及旧接口歧义不放行", async () => {
  const mixed = cand(6862, "天觉召唤", "唤梦之湮", { races: [6862, 7012], kinds: ["神使", "天觉召唤"], modeled_races: [7012] });
  const opts = link.carryOptions(carryOf([mixed]), NAMES);
  assert(opts[0].race === 7012 && opts[0].usable, "没有使用已确认可提交的 race");
  assert(!link.carryOptions(carryOf([{ ...mixed, modeled_races: [] }]), NAMES)[0].usable, "后端没有可提交 race 却放行");
  const legacy = { ...mixed }; delete legacy.modeled_races;
  assert(!link.carryOptions(carryOf([legacy]), NAMES)[0].usable, "旧接口多类歧义不能猜测可用 race");
  assert(!link.carryOptions(carryOf([cand(6862, "神使", "携同")], { modeled_kinds: [] }), NAMES)[0].usable,
    "后端明确空建模范围不能回退到神使");
});

await check("R7 只有「契约 / 召唤」「神使」两个主入口，每个主人只请求一次候选", async () => {
  const h = harness(mkSide([{ p: 0, r: 7001 }, { p: 1, r: 6694 }]), stateFor("契约 / 召唤"));
  await h.run();
  const labels = radioLabels(h.box);
  assert(labels.length === 2, "主入口不是两个：" + JSON.stringify(labels));
  assert(labels[0] === "契约 / 召唤" && labels[1] === "神使", "入口名称不对：" + JSON.stringify(labels));
  const summons = h.calls.filter((c) => c.indexOf("summon:") === 0);
  const carries = h.calls.filter((c) => c.indexOf("carry:") === 0);
  assert(summons.length === 2 && summons[0] === "summon:7001" && summons[1] === "summon:6694",
    "两个主人应各请求一次 /api/summon：" + JSON.stringify(h.calls));
  assert(carries.length === 0, "合并入口不该请求携带表：" + JSON.stringify(h.calls));
  // 切到神使入口才请求 /api/carry（同样是每个主人一次）
  change(radios(h.box)[1]);
  await flush();
  assert(stateOf(h).entry === "神使", "切换入口后状态没有跟着变");
  const carries2 = h.calls.filter((c) => c.indexOf("carry:") === 0);
  assert(carries2.length === 2, "神使入口没有按主人各请求一次携带表：" + JSON.stringify(h.calls));
});

// ---------------------------------------------------------------- R8 旧 ar 保留
await check("R8 新建契约省略 ar；已有 ar=1 的召唤改候选后仍是召唤", async () => {
  const h = harness(mkSide([{ p: 0, r: 7001 }]), stateFor("契约 / 召唤"));
  await h.run();
  change(raceSelect(h.box), 6982);
  change(targetSelect(h.box), 2);
  click(buttonByText(h.box, "设定"));
  const fresh = h.seen.changed[0];
  assert(fresh && fresh.formation.ps[0].a && fresh.formation.ps[0].a.r === 6982, "新建契约没成功：" + JSON.stringify(fresh && fresh.formation.ps));
  assert(fresh.formation.ps[0].ar === undefined, "新建契约不该写 ar：" + JSON.stringify(fresh.formation.ps[0]));

  const h2 = harness(mkSide([{ p: 0, r: 7001, ar: 1, a: { p: 2, r: 6982 } }]), stateFor("契约 / 召唤"));
  await h2.run();
  const line2 = currentLine(h2.box);
  assert(targetSelect(h2.box).options.some((o) => o.getAttribute("value") === "2"), "已有召唤原占用格必须仍可选，不能靠 stub 人造选不存在的值");
  assert(line2 && line2.textContent.indexOf("（召唤，占 3 号格）") >= 0,
    "旧代码的 ar=1 没有显示成召唤：" + (line2 && line2.textContent));
  change(raceSelect(h2.box), 6983);
  change(targetSelect(h2.box), 2);
  click(buttonByText(h2.box, "设定"));
  const kept = h2.seen.changed[0];
  assert(kept && kept.formation.ps[0].a && kept.formation.ps[0].a.r === 6983, "没有换掉关联精灵：" + JSON.stringify(kept && kept.formation.ps));
  assert(kept.formation.ps[0].ar === 1, "已有的召唤被改成了契约：" + JSON.stringify(kept.formation.ps[0]));

  const h3 = harness(mkSide([{ p: 0, r: 7078, ar: 2, a: { p: 0, r: 6862 } }]), stateFor("神使"));
  await h3.run();
  change(raceSelect(h3.box), 7012);
  click(buttonByText(h3.box, "设定"));
  const servant = h3.seen.changed[0];
  assert(servant && servant.formation.ps[0].ar === 2 && servant.formation.ps[0].a.r === 7012,
    "神使的 ar=2 没有保持：" + JSON.stringify(servant && servant.formation.ps[0]));
});

// ---------------------------------------------------------------- R9 不改阵容
await check("R8 PVE敌方九人满阵仍可在已有召唤的原格更换候选", async () => {
  const ps = [{ p: 0, r: 7001, ar: 1, a: { p: 2, r: 6982 } }];
  for (const p of [1, 3, 4, 5, 6, 7, 8]) ps.push({ p, r: 9000 + p });
  const h = harness(mkSide(ps), stateFor("契约 / 召唤"), { team: 1 });
  await h.run();
  assert(targetSelect(h.box).options.some((o) => o.getAttribute("value") === "2"), "满阵没有提供原关联格");
  change(raceSelect(h.box), 6983);
  change(targetSelect(h.box), 2);
  click(buttonByText(h.box, "设定"));
  assert(h.seen.changed[0]?.formation.ps[0].ar === 1 && h.seen.changed[0].formation.ps[0].a.r === 6983,
    "满阵换候选失败或丢失召唤类型");
});

await check("R9 切入口 / 选主人 / 重绘不改 formation，已有关联不丢", async () => {
  const s = mkSide([{ p: 0, r: 7078, a: { p: 5, r: 6862 } }, { p: 1, r: 7580 }]);
  const before = JSON.stringify(s);
  const state = stateFor("神使");
  const h = harness(s, state);
  await h.run();
  change(radios(h.box)[0]);                      // 切到「契约 / 召唤」
  await flush();
  assert(stateOf(h).entry === "契约 / 召唤", "没有切到合并入口：" + stateOf(h).entry);
  assert(h.calls.filter((c) => c.indexOf("summon:") === 0).length > 0, "合并入口没有请求 /api/summon：" + JSON.stringify(h.calls));
  change(radios(h.box)[1]);                      // 再切回「神使」
  await flush();
  assert(stateOf(h).entry === "神使", "没有切回携带入口：" + stateOf(h).entry);
  assert(h.calls.filter((c) => c.indexOf("carry:") === 0).length > 0, "携带入口没有请求 /api/carry：" + JSON.stringify(h.calls));
  change(ownerSelect(h.box), 1);                 // 选另一个主人
  await flush();
  assert(stateOf(h).owner === 1, "没有选中 2 号格主人：" + stateOf(h).owner);
  assert(JSON.stringify(s) === before, "切换入口/主人改动了阵容：" + JSON.stringify(s));
  assert(s.formation.ps[0].a && s.formation.ps[0].a.r === 6862, "已有关联被删了");
  assert(h.seen.changed.length === 0, "没有点「设定」不该产生阵容改动");
});

// ---------------------------------------------------------------- R10 异步一致性
await check("R10 接口逆序返回时旧结果不覆盖新入口、不写回旧主人", async () => {
  const s = mkSide([{ p: 0, r: 7580 }]);
  const carryWait = deferred();
  const summonWait = deferred();
  const state = stateFor("神使");
  const h = harness(s, state, { carry: () => carryWait.promise, summon: () => summonWait.promise });
  const first = h.run();                          // 神使入口，卡在 /api/carry
  state.entry = "契约 / 召唤";
  const second = h.run();                         // 立刻切到合并入口，卡在 /api/summon
  summonWait.resolve(emptySummon());
  await second;
  carryWait.resolve(CARRY[7580]);                 // 旧请求这时才返回
  await first;
  assert(state.owner === null, "旧响应把主人写回了：" + state.owner);
  assert(h.box.textContent.indexOf("本方没有具备官方召唤关系的主人") >= 0,
    "旧响应覆盖了新入口的界面：" + h.box.textContent);
  assert(optionTexts(ownerSelect(h.box)).join("|").indexOf("路因加德") < 0,
    "旧候选混进了新界面：" + JSON.stringify(optionTexts(ownerSelect(h.box))));
});

await check("R10 主人下阵后按资格重新选主人，不保留失效选择", async () => {
  const s = mkSide([{ p: 0, r: 7078 }, { p: 1, r: 7580 }]);
  const state = stateFor("神使");
  state.owner = 1;
  state.ownerTouched = true;
  const h = harness(s, state);
  await h.run();
  assert(state.owner === 1, "手动选的主人没有被保留：" + state.owner);
  const after = side.removeAt(s, 1);              // 1 号格（7580）下阵
  const h2 = harness(after, state);
  await h2.run();
  assert(state.owner === 0, "没有改选仍在阵上的合法主人：" + state.owner);
  assert(optionTexts(ownerSelect(h2.box)).join("|").indexOf("路因加德") < 0, "失效主人还在下拉里");
});

await check("R10 候选变化后清空失效的候选选择", async () => {
  const s = mkSide([{ p: 0, r: 7078 }]);
  const state = stateFor("神使");
  state.race = 7012;
  const h = harness(s, state);
  await h.run();
  assert(state.race === 7012, "合法候选不该被清掉：" + state.race);
  const state2 = stateFor("神使");
  state2.race = 6862;
  state2.owner = 0;
  const h2 = harness(s, state2, { carry: () => Promise.resolve(carryOf([cand(7012, "神使", "携同")])) });
  await h2.run();
  assert(state2.race === null, "失效的候选选择没有清空：" + state2.race);
});

// ---------------------------------------------------------------- R11 旧关联
await check("R11 旧的天觉召唤关联仍显示真实名称与种类、可解除（左右阵一致）", async () => {
  for (const team of [0, 1]) {
    const s = mkSide([{ p: 0, r: 7580, ar: 2, a: { p: 0, r: 7573 } }]);
    const state = stateFor("神使");
    const h = harness(s, state, { team });
    await h.run();
    const line = currentLine(h.box);
    assert(line && line.textContent.indexOf("终湮魔誓·路因加德") >= 0,
      "旧关联没有显示真实名称：" + (line && line.textContent));
    assert(line && line.textContent.indexOf("天觉召唤") >= 0,
      "没有显示真实携带种类：" + (line && line.textContent));
    const btn = buttonByText(h.box, "解除");
    assert(btn, "没有解除按钮");
    click(btn);
    const next = h.seen.changed[0];
    assert(next && !next.formation.ps[0].a, "解除没有生效：" + JSON.stringify(next && next.formation.ps[0]));
  }
});

await check("R11 旧的书灵关联同样可见可解除", async () => {
  const s = mkSide([{ p: 0, r: 6764, ar: 2, a: { p: 0, r: 6761 } }]);
  const h = harness(s, stateFor("神使"));
  await h.run();
  const line = currentLine(h.box);
  assert(line && line.textContent.indexOf("青穹掠风·阿特拉斯") >= 0 && line.textContent.indexOf("书灵") >= 0,
    "书灵旧关联不可见：" + (line && line.textContent));
  assert(buttonByText(h.box, "解除"), "书灵旧关联不能解除");
});

// ---------------------------------------------------------------- R12 设定语义
await check("R12 神使与主人同格、ar=2；契约独立占格、省略 ar；本体去重仍生效", async () => {
  const s = mkSide([{ p: 2, r: 7078 }]);
  const h = harness(s, stateFor("神使"));
  await h.run();
  change(raceSelect(h.box), 6862);
  click(buttonByText(h.box, "设定"));
  const servant = h.seen.changed[0];
  assert(servant.formation.ps[0].ar === 2, "神使没有写 ar=2：" + JSON.stringify(servant.formation.ps[0]));
  assert(servant.formation.ps[0].a.p === 2 && servant.formation.ps[0].a.r === 6862,
    "神使应与主人同格：" + JSON.stringify(servant.formation.ps[0]));

  const h2 = harness(mkSide([{ p: 0, r: 7001 }]), stateFor("契约 / 召唤"));
  await h2.run();
  change(raceSelect(h2.box), 6982);
  change(targetSelect(h2.box), 4);
  click(buttonByText(h2.box, "设定"));
  const contract = h2.seen.changed[0];
  assert(contract.formation.ps[0].a.p === 4 && contract.formation.ps[0].a.r === 6982 && contract.formation.ps[0].ar === undefined,
    "契约应独立占格并省略 ar：" + JSON.stringify(contract.formation.ps[0]));

  const h3 = harness(mkSide([{ p: 0, r: 7001 }, { p: 1, r: 6982 }]), stateFor("契约 / 召唤"));
  await h3.run();
  change(raceSelect(h3.box), 6982);
  change(targetSelect(h3.box), 4);
  click(buttonByText(h3.box, "设定"));
  assert(h3.seen.changed.length === 0 && h3.seen.fail.length === 1, "本体重复上阵没有被拒绝：" + JSON.stringify(h3.seen));
  assert(h3.seen.fail[0].message.indexOf("不能重复上阵") >= 0, "拒绝原因不对：" + h3.seen.fail[0].message);
});

for (const [owner, race, kind] of [[7078, 6862, "神使"], [7580, 7573, "天觉召唤"], [6764, 6761, "书灵"]]) {
  await check("三类已支持：" + kind + "精确候选可设定 ar2", async () => {
    const h = harness(mkSide([{ p: 3, r: owner }]), stateFor("神使"), {
      carry: () => Promise.resolve(carryOf([cand(race, kind, kind, { modeled_races: [race] })],
        { modeled_kinds: ["神使", "天觉召唤", "书灵"] }))
    });
    await h.run();
    assert(!raceSelect(h.box).options[1].disabled, "已支持候选被禁用");
    change(raceSelect(h.box), race); click(buttonByText(h.box, "设定"));
    const entry = h.seen.changed[0].formation.ps[0];
    assert(entry.ar === 2 && entry.a.p === 3 && entry.a.r === race, "携带代码错误");
  });
}
await check("精确支持范围为空或携带资源错误仍禁用", async () => {
  for (const available of [true, false]) {
    const h = harness(mkSide([{ p: 0, r: 7580 }]), stateFor("神使"), {
      carry: () => Promise.resolve(carryOf([cand(7573, "天觉召唤", "唤梦", { modeled_races: available ? [] : [7573] })],
        { modeled_kinds: ["神使", "天觉召唤", "书灵"], available }))
    });
    await h.run();
    assert(buttonByText(h.box, "设定").disabled, "不可确认资格仍可设定");
  }
});
await check("三类携带格子按官方配对显示神觉书徽章与条件", async () => {
  const previous = apiModule.api.carry;
  apiModule.api.carry = async (owner) => CARRY[owner];
  try {
    for (const [owner, race, badge, note] of [[7078, 6862, "神", "神使"], [7580, 7573, "觉", "待召唤"], [6764, 6761, "书", "不上场"]]) {
      const s = mkSide([{ p: 0, r: owner, ar: 2, a: { p: 0, r: race } }]);
      const g = grid.renderGrid(0, s, { names: NAMES });
      await flush();
      const badges = all(g, "SPAN").filter((node) => node.className === "badge");
      assert(badges.some((node) => node.textContent === badge), "徽章不对：" + badge);
      assert(all(g, "DIV").some((node) => String(node.title).includes(note)), "缺少携带说明：" + note);
    }
  } finally { apiModule.api.carry = previous; }
});
await check("精灵设置解除天觉与书灵保留主人", async () => {
  for (const [owner, race, kind] of [[7580, 7573, "天觉召唤"], [6764, 6761, "书灵"]]) {
    const s = mkSide([{ p: 0, r: owner, ar: 2, a: { p: 0, r: race } }]);
    store.setSide(0, s);
    const occ = side.occupantsAt(s, 0).find((entry) => entry.role === "link");
    occ.kind = kind;
    let changed;
    unitSettings.openUnit(0, 0, occ, (next) => { changed = next; });
    click(buttonByText(document.body, "解除"));
    assert(changed.formation.ps.length === 1 && changed.formation.ps[0].r === owner && !changed.formation.ps[0].a, "解除误删主人");
  }
});
const failed = results.filter((r) => !r.ok);
for (const r of results) console.log((r.ok ? "通过" : "失败") + "  " + r.name + (r.ok ? "" : "｜" + r.why));
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
