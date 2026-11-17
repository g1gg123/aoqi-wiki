#!/usr/bin/env node
// 布阵页左侧官方头像图标栏（通灵技 / 英雄技 / 契约兽 / 元能技 / 幻元技 / 加成 / 养成方案）自检
// 用法：node web/js/sim/editor-rail.selftest.mjs
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

// ---------------------------------------------------------------- 最小 DOM / window / fetch 桩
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
    this.disabled = false;
    this.checked = false;
    this._attributes = {};
    this._listeners = {};
    this._connected = false;
  }
  get classList() {
    const own = () => String(this.className || "").split(/\s+/).filter(Boolean);
    const set = (list) => { this.className = list.join(" "); };
    return {
      contains: (c) => own().includes(c),
      add: (c) => { const l = own(); if (!l.includes(c)) { l.push(c); set(l); } },
      remove: (c) => set(own().filter((x) => x !== c)),
    };
  }
  get children() { return this.childNodes.filter((c) => c instanceof StubNode); }
  get isConnected() {
    let n = this;
    while (n) { if (n._connected) return true; n = n.parentNode; }
    return false;
  }
  get options() {
    const list = [];
    const walk = (n) => {
      for (const c of n.childNodes) {
        if (c instanceof StubElement) {
          if (c.tagName === "OPTION") list.push(c);
          else walk(c);
        }
      }
    };
    walk(this);
    return list;
  }
  get selectedIndex() {
    const opts = this.options;
    const i = opts.findIndex((o) => o._attributes.selected !== undefined);
    return i >= 0 ? i : (opts.length ? 0 : -1);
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
  setAttribute(k, v) { this._attributes[k] = String(v); if (k === "class") this.className = String(v); }
  getAttribute(k) { return k in this._attributes ? this._attributes[k] : null; }
  addEventListener(type, fn) { (this._listeners[type] = this._listeners[type] || []).push(fn); }
  removeEventListener(type, fn) {
    this._listeners[type] = (this._listeners[type] || []).filter((f) => f !== fn);
  }
  dispatchEvent(ev) {
    const event = Object.assign({ type: "click", target: this, preventDefault() {} }, ev);
    for (const fn of (this._listeners[event.type] || []).slice()) fn.call(this, event);
    if (typeof this["on" + event.type] === "function") this["on" + event.type](event);
  }
  click() { this.dispatchEvent({ type: "click" }); }
  remove() {
    if (this.parentNode) {
      this.parentNode.childNodes = this.parentNode.childNodes.filter((c) => c !== this);
      this.parentNode = null;
    }
  }
  querySelectorAll(sel) {
    const cls = sel.startsWith(".") ? sel.slice(1).split(".") : null;
    const tag = cls ? null : sel.toUpperCase();
    const out = [];
    const walk = (n) => {
      for (const c of n.childNodes) {
        if (!(c instanceof StubElement)) continue;
        if (cls ? cls.every((k) => c.classList.contains(k)) : c.tagName === tag) out.push(c);
        walk(c);
      }
    };
    walk(this);
    return out;
  }
  querySelector(sel) { return this.querySelectorAll(sel)[0] || null; }
}

const bodyEl = new StubElement("body");
bodyEl._connected = true;
globalThis.Node = StubNode;
globalThis.document = {
  body: bodyEl,
  createElement: (tag) => new StubElement(tag),
  addEventListener: () => {},
  removeEventListener: () => {},
  getElementById: () => null,
  querySelector: (s) => bodyEl.querySelector(s),
  querySelectorAll: (s) => bodyEl.querySelectorAll(s),
};
const memory = new Map();
globalThis.window = {
  localStorage: {
    getItem: (k) => (memory.has(k) ? memory.get(k) : null),
    setItem: (k, v) => { memory.set(k, String(v)); },
    removeItem: (k) => { memory.delete(k); },
  },
  addEventListener: () => {},
  location: { hash: "#/sim/edit?side=0" },
};

// 夹具数据（与真实数据结构一致：通灵师/英雄/元素师/幻元师/契约兽）
const PETS = [
  { race_id: 7001, base_race_id: 7001, name: "[灵初]某通灵师", element: 25, element_name: "神光",
    element_known: true, base_job: "神平衡", base_job_known: true, job_codes: [28, 23],
    special_jobs: [{ code: 28, name: "通灵师" }], psychic_skill: 407001, has_template5: true },
  { race_id: 7002, base_race_id: 7002, name: "[灵初]某超级英雄", element: 22, element_name: "神水",
    element_known: true, base_job: "神攻", base_job_known: true, job_codes: [29, 22],
    special_jobs: [{ code: 29, name: "超级英雄" }], has_template5: true },
  { race_id: 7003, base_race_id: 7003, name: "[灵初]某元素师", element: 21, element_name: "神草",
    element_known: true, base_job: "神速", base_job_known: true, job_codes: [19, 21],
    special_jobs: [{ code: 19, name: "元素师" }], element_skill: 507003, has_template5: true },
  { race_id: 7004, base_race_id: 7004, name: "[灵初]某幻元师", element: 23, element_name: "神火",
    element_known: true, base_job: "神平衡", base_job_known: true, job_codes: [42, 23],
    special_jobs: [{ code: 42, name: "幻元师" }], self_element_skill: 700401, has_template5: true },
  { race_id: 7005, base_race_id: 7005, name: "[灵初]某契约兽", element: 24, element_name: "神暗",
    element_known: true, base_job: "神攻", base_job_known: true, job_codes: [22],
    special_jobs: [], has_template5: true },
];
const HERO_SKILLS = [{ id: 307002, name: "某英雄技" }];
const ELEMENT_SKILLS = [{ id: 507003, name: "某转化元素技", modeled: true, element: "27", element_name: "神无极" }];
const SELF_SKILLS = [{ id: 700401, name: "某幻元技",
  attributes: [{ index: 0, element: "24", name: "神暗" }, { index: 1, element: "25", name: "神光" }] }];

globalThis.fetch = async (url) => {
  const s = String(url);
  const ok = (data) => ({ ok: true, status: 200, json: async () => data });
  if (s.startsWith("/api/catalog")) return ok({ pets: PETS, groups: {} });
  if (s.startsWith("/api/hero-skills")) return ok({ skills: HERO_SKILLS });
  if (s.startsWith("/api/element-skills")) return ok({ skills: ELEMENT_SKILLS, self_skills: SELF_SKILLS });
  if (s.startsWith("/api/presets")) return ok({ scenes: [{ name: "精灵试用", lineup: null, plugins: { "0": [], "1": [] } }] });
  if (s.startsWith("/api/hero-candidates")) {
    // 按后端 _hero_candidates_for 真实结构：granters 只带 slot 与 name，不带 race
    return ok({
      list: [{ id: 307002, name: "某英雄技", granters: [{ slot: 1, name: "[灵初]某超级英雄" }] }],
      unqualified: [],
    });
  }
  if (s.startsWith("/api/summon")) return ok({ contracts: [{ race_id: 7005, name: "[灵初]某契约兽", coeff: 1 }] });
  if (s.startsWith("/api/carry")) return ok({ available: true, candidates: [] });
  if (s.startsWith("/api/plugins")) return ok({ plugins: [] });
  if (s.startsWith("/api/avatar/status")) return ok({ auto: false, renderer: { jar: false } });
  return ok({});
};

const assets = await load("../assets.js");
const side = await load("side.js");
const store = await load("store.js");
const editor = await load("editor.js");

const SHA = "0123456789abcdef".repeat(4);
const av = (rel, raceId) => ({ rel, kind: "icon", sha256: SHA, width: 60, height: 60, race_id: raceId });
assets.setManifest(assets.parseManifest({
  flash_native: { files: {
    "attr/神草.png": { kind: "attr", name: "神草", frame: 21 },
    "attr/神水.png": { kind: "attr", name: "神水", frame: 22 },
    "attr/神火.png": { kind: "attr", name: "神火", frame: 23 },
    "attr/神暗.png": { kind: "attr", name: "神暗", frame: 24 },
    "attr/神光.png": { kind: "attr", name: "神光", frame: 25 },
    "attr/神无极.png": { kind: "attr", name: "神无极", frame: 27 },
  } },
  peticon: {
    files: {
      7001: av("peticon/7001.png", 7001),
      7002: av("peticon/7002.png", 7002),
      7003: av("peticon/7003.png", 7003),
      7004: av("peticon/7004.png", 7004),
      7005: av("peticon/7005.png", 7005),
    },
    index: {
      7001: "peticon/7001.png",
      7002: "peticon/7002.png",
      7003: "peticon/7003.png",
      7004: "peticon/7004.png",
      7005: "peticon/7005.png",
    },
  },
}, { root: "assets/official/" }));

const results = [];
const assert = (cond, why) => { if (!cond) throw new Error(why); };
async function check(name, fn) {
  try { await fn(); results.push({ name, ok: true }); }
  catch (err) { results.push({ name, ok: false, why: err && err.stack ? err.stack : String(err) }); }
}
const flush = async (n = 8) => { for (let i = 0; i < n; i++) await new Promise((r) => setTimeout(r, 0)); };

await check("侧栏展示 7 枚官方风格头像入口，未设置时显示「未使用」，设置后显示对应精灵头像与属性徽标", async () => {
  let s = side.emptySide();
  s = side.placeMain(s, 0, 7001);
  s = side.placeMain(s, 1, 7002);
  s = side.placeMain(s, 2, 7003);
  s = side.placeMain(s, 3, 7004);
  s = side.setLink(s, 0, 7005, "契约", 4);
  store.setSide(0, s);

  const host = new StubElement("div");
  bodyEl.append(host);
  await editor.render(host, new URLSearchParams("side=0"));
  await flush();

  const tiles = () => host.querySelectorAll(".sim-rail-tile");
  const tileByLabel = (label) => tiles().find((t) => (t.querySelector(".sim-rail-label") || {}).textContent === label);

  assert(tiles().length === 7, "侧栏应有 7 枚图标：" + tiles().length);
  for (const name of ["通灵技", "英雄技", "契约兽", "元能技", "幻元技", "加成", "养成方案"]) {
    assert(tileByLabel(name), "缺少侧栏入口：" + name);
  }

  // 初始：未设技能与无加成时均显示「未使用」，契约兽显示 7005 头像
  for (const name of ["通灵技", "英雄技", "元能技", "幻元技", "加成"]) {
    const t = tileByLabel(name);
    assert(t.textContent.includes("未使用"), name + " 初始应显示未使用：" + t.textContent);
  }
  const linkImg = tileByLabel("契约兽").querySelector(".asset-avatar-img");
  assert(linkImg && linkImg.getAttribute("src") === "assets/official/peticon/7005.png",
    "契约兽未显示 7005 头像：" + (linkImg && linkImg.getAttribute("src")));

  // 1) 点开「通灵技」并选 7001
  tileByLabel("通灵技").click();
  await flush();
  let modal = bodyEl.querySelector(".sim-modal");
  assert(modal && modal.textContent.includes("某通灵师"), "通灵技弹窗未列出通灵师");
  modal.querySelectorAll(".sim-skill-card")[1].click();
  await flush();
  assert(!bodyEl.querySelector(".sim-modal"), "点选通灵技后弹窗未关闭");
  const psyImg = tileByLabel("通灵技").querySelector(".asset-avatar-img");
  assert(psyImg && psyImg.getAttribute("src") === "assets/official/peticon/7001.png",
    "通灵技选中后未显示 7001 头像");

  // 2) 点开「英雄技」并选 307002（授予者 7002）
  tileByLabel("英雄技").click();
  await flush();
  modal = bodyEl.querySelector(".sim-modal");
  assert(modal && modal.textContent.includes("某英雄技"), "英雄技弹窗未列出候选");
  modal.querySelectorAll(".sim-skill-card")[1].click();
  await flush();
  const heroImg = tileByLabel("英雄技").querySelector(".asset-avatar-img");
  assert(heroImg && heroImg.getAttribute("src") === "assets/official/peticon/7002.png",
    "英雄技选中后未显示授予者 7002 头像");

  // 3) 点开「元能技」选 507003，授予者 7003 头像 + 目标属性神无极徽标 + 中栏目标格属性图标联动
  tileByLabel("元能技").click();
  await flush();
  modal = bodyEl.querySelector(".sim-modal");
  assert(modal && modal.textContent.includes("某转化元素技"), "元能技弹窗未列出候选");
  modal.querySelectorAll(".sim-skill-card")[1].click();
  await flush();
  const eleTile = tileByLabel("元能技");
  const eleImg = eleTile.querySelector(".asset-avatar-img");
  const eleCornerAttr = eleTile.querySelector(".asset-attr");
  assert(eleImg && eleImg.getAttribute("src") === "assets/official/peticon/7003.png",
    "元能技选中后未显示授予者 7003 头像");
  assert(eleCornerAttr && eleCornerAttr.getAttribute("src") === "assets/official/attr/神无极.png",
    "元能技角标未显示目标属性神无极");
  // 中栏 1 号格（slot 0: 7001）属性图标应同步改为神无极
  const cellOfSlot = (slot) => host.querySelectorAll(".sim-cell").find((c) => c.getAttribute("data-slot") === String(slot));
  const cell0Attr = cellOfSlot(0).querySelector(".asset-attr");
  assert(cell0Attr && cell0Attr.getAttribute("src") === "assets/official/attr/神无极.png",
    "元能技生效后中栏目标格属性图标未更新");
  const closeModal = () => {
    const controls = bodyEl.querySelector(".sim-modal").querySelectorAll(".controls");
    const last = controls[controls.length - 1];
    last.querySelectorAll("button").slice(-1)[0].click();
  };
  closeModal();
  await flush();

  // 4) 点开「幻元技」选 7004 变为神暗：幻元技显示 7004 头像 + 神暗角标，中栏 4 号格同步变神暗
  tileByLabel("幻元技").click();
  await flush();
  modal = bodyEl.querySelector(".sim-modal");
  assert(modal && modal.textContent.includes("某幻元技"), "幻元技弹窗未列出持有者");
  const chips = modal.querySelectorAll(".sim-attr-chip");
  const darkChip = chips.find((c) => c.textContent.includes("神暗"));
  assert(darkChip, "幻元技弹窗缺少神暗按钮");
  darkChip.click();
  await flush();
  const phTile = tileByLabel("幻元技");
  const phImg = phTile.querySelector(".asset-avatar-img");
  const phCornerAttr = phTile.querySelector(".asset-attr");
  assert(phImg && phImg.getAttribute("src") === "assets/official/peticon/7004.png",
    "幻元技选中后未显示 7004 头像");
  assert(phCornerAttr && phCornerAttr.getAttribute("src") === "assets/official/attr/神暗.png",
    "幻元技角标未显示神暗");
  const cell3Attr = cellOfSlot(3).querySelector(".asset-attr");
  assert(cell3Attr && cell3Attr.getAttribute("src") === "assets/official/attr/神暗.png",
    "幻元技生效后中栏施放者格属性图标未更新");
  closeModal();
  await flush();

  // 5) 点开「契约兽」弹出关联设置框
  tileByLabel("契约兽").click();
  await flush();
  assert(bodyEl.querySelector(".sim-modal") && bodyEl.querySelector(".sim-modal").textContent.includes("主人"),
    "点击契约兽未打开关联设置弹窗");
  closeModal();
  await flush();

  // 6) 点开「加成」打开加成弹窗（含 10 项加成图标），选「暴击率 +15%」（档位 4）点完成后，侧栏「加成」图标同步变为暴击图标
  tileByLabel("加成").click();
  await flush();
  const affixModal = bodyEl.querySelector(".sim-modal");
  assert(affixModal && affixModal.textContent.includes("阵型加成"), "点击加成未打开加成设置弹窗");
  assert(affixModal.querySelectorAll(".sim-affix-emblem").length === 10, "加成弹窗应为 10 项加成各配图标");
  const affixRadios = affixModal.querySelectorAll("input");
  affixRadios[4].checked = true;
  affixRadios[4].dispatchEvent({ type: "change" });
  await flush();
  const modalBtns = bodyEl.querySelector(".sim-modal").querySelectorAll(".controls").slice(-1)[0].querySelectorAll("button");
  modalBtns[0].click(); // 点「完成」保存
  await flush();
  const affixTile = tileByLabel("加成");
  const affixEm = affixTile.querySelector(".sim-affix-emblem");
  assert(affixEm && affixEm.getAttribute("data-affix") === "4" && affixTile.textContent.includes("暴击"),
    "选择暴击率加成后侧栏「加成」图标未切换：" + affixTile.textContent);
  await flush();

  // 7) 点击中栏 1 号格选中后，「养成方案」入口同步显示该格精灵头像
  cellOfSlot(0).click();
  await flush();
  const schemeImg = tileByLabel("养成方案").querySelector(".asset-avatar-img");
  assert(schemeImg && schemeImg.getAttribute("src") === "assets/official/peticon/7001.png",
    "选中 1 号格后养成方案入口未显示 7001 头像");
});

const failed = results.filter((r) => !r.ok);
for (const r of results) console.log((r.ok ? "通过" : "失败") + "  " + r.name + (r.ok ? "" : "：" + r.why));
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
