#!/usr/bin/env node
// 布阵格元信息与星灵三颗上限的**前端行为**自检（2026-10-11 规格 §3、§5，验收 U01–U03/U07–U11）。
// 用最小 DOM stub 真实执行 grid.js 的 renderGrid 与 meta.js / quota.js 的纯函数，
// 断言「真实渲染 + 真实计数 + 真实原子替换」，不匹配源码字符串。
// 由 tests/sim/test_astrolabe_quota_frontend.py 调用；也可单独运行：
//   node web/js/sim/quota.selftest.mjs
// 退出码 0 = 全部通过。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

// ---------------------------------------------------------------- 最小 DOM stub（够 renderGrid 用）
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
  get draggable() { return this.getAttribute("draggable") === "true"; }
  set draggable(v) { this.setAttribute("draggable", v ? "true" : "false"); }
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
}
globalThis.Node = StubNode;
globalThis.document = {
  body: new StubElement("body"),
  createElement: (tag) => new StubElement(tag),
  addEventListener: () => {},
};
globalThis.window = { localStorage: { getItem: () => null, setItem: () => {}, removeItem: () => {} } };

const results = [];
const assert = (cond, why) => { if (!cond) throw new Error(why); };
async function check(name, fn) {
  try { await fn(); results.push({ name, ok: true }); }
  catch (err) { results.push({ name, ok: false, why: err && err.message ? err.message : String(err) }); }
}

const grid = await load("grid.js");
const meta = await load("meta.js");
const quota = await load("quota.js");
const side = await load("side.js");

const cellOfSlot = (box, slot) => box.querySelectorAll(".sim-cell").find((c) => Number(c.dataset.slot) === Number(slot));
const rowOfSlot = (box, slot) => cellOfSlot(box, slot).querySelectorAll(".sim-unit");

// 图鉴记录（后端 /api/catalog 的形状）：特殊职业已按官方名称去重，前端不再自己拼职业名
const CATALOG = [
  { race_id: 6986, base_race_id: 6986, name: "逆时空·殛战神女", element: "23", element_name: "神火",
    element_known: true, job: "38-32", base_job: "神攻", base_job_known: true, job_known: true,
    special_jobs: [{ code: 38, name: "神通灵师" }], special_names: ["神通灵师"], dual_groups: ["元素通灵"],
    attack: "魔" },
  { race_id: 7505, base_race_id: 7505, name: "[灵初]终湮神", element: "27", element_name: "神无极",
    element_known: true, job: "26-22", base_job: "神攻", base_job_known: true, job_known: true,
    special_jobs: [{ code: 26, name: "神召唤师" }, { code: 29, name: "超级英雄" }],
    special_names: ["神召唤师", "超级英雄"], dual_groups: ["召唤英雄"], attack: "魔" },
  { race_id: 7001, base_race_id: 7001, name: "[灵初]无职业者", element: "21", element_name: "神草",
    element_known: true, job: "32", base_job: "神攻", base_job_known: true, job_known: true,
    special_jobs: [], special_names: [], dual_groups: [], attack: "魔" },
];
const INDEX = meta.buildIndex(CATALOG);

await check("U01 布阵格同时显示名称、属性、基础职业与全部特殊职业", () => {
  const s = side.placeMain(side.emptySide(), 0, 7505);
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "large", names: { 7505: "[灵初]终湮神" }, meta: INDEX }));
  const row = rowOfSlot(box, 0)[0];
  assert(row, "0 号格没有单位行");
  assert(row.textContent.indexOf("终湮神") >= 0, "没有名称：" + row.textContent);
  assert(row.textContent.indexOf("属性：神无极") >= 0, "没有中文属性：" + row.textContent);
  assert(row.textContent.indexOf("基础：神攻") >= 0, "没有基础职业：" + row.textContent);
  assert(row.textContent.indexOf("特殊：神召唤师 · 超级英雄") >= 0, "没有全部特殊职业：" + row.textContent);
  const tags = row.querySelectorAll(".unit-tag").map((t) => t.textContent);
  assert(tags.join(",") === "神召唤师,超级英雄", "特殊职业标签不全：" + tags);
});

await check("U01 无特殊职业显示「无」，缺资料显示「未知」且不猜", () => {
  const s = side.placeMain(side.emptySide(), 0, 7001);
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "large", names: {}, meta: INDEX }));
  const row = rowOfSlot(box, 0)[0];
  assert(row.textContent.indexOf("特殊：无") >= 0, "无特殊职业没有写「无」：" + row.textContent);
  const miss = meta.metaOf(INDEX, 99999, { names: { 99999: "皮肤甲" }, from: "缺少图鉴资料" });
  assert(miss.unknown === true, "缺资料没有标记 unknown");
  assert(meta.specialText(miss) === "未知", "缺资料的特殊职业应写「未知」：" + meta.specialText(miss));
  assert(meta.elementLine(miss).indexOf("未知") >= 0, "缺资料的属性应写「未知」：" + meta.elementLine(miss));
  // 字段缺失（后端没给 job_known）也不能把「认不出」当成「无特殊职业」
  const noField = { name: "甲", element: null, base: null, special: null, job_known: false };
  assert(meta.specialText(noField) === "未知", "job 无法解析时应写「未知」");
});

await check("U03 主人与同格神使各用自己的资料（不复制主人的属性/职业）", () => {
  // 7505 携带 6986 作为神使（同格 ar=2）；两名单位必须各显示自己的元信息
  let s = side.placeMain(side.emptySide(), 4, 7505);
  s = side.setLink(s, 4, 6986, "神使", 4, { carryKindOf: () => "神使" });
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "large", names: {}, meta: INDEX }));
  const rows = rowOfSlot(box, 4);
  assert(rows.length === 2, "同格应有两行（主人 + 神使）：" + rows.length);
  const main = rows[0].textContent, servant = rows[1].textContent;
  assert(main.indexOf("神无极") >= 0 && main.indexOf("神召唤师") >= 0, "主人元信息不对：" + main);
  assert(servant.indexOf("神火") >= 0 && servant.indexOf("神通灵师") >= 0, "神使元信息不对：" + servant);
  assert(servant.indexOf("神无极") < 0, "神使复制了主人的属性：" + servant);
  assert(servant.indexOf("神使") >= 0, "神使没有身份徽标：" + servant);
  // 身份与职业分开：徽标是身份，不写进特殊职业
  assert(main.indexOf("超级英雄") >= 0 && servant.indexOf("超级英雄") < 0, "身份与职业混在一起：" + servant);
});

await check("U01 首页缩略格同样显示名称、属性、基础职业与紧凑特殊标签", () => {
  const s = side.placeMain(side.emptySide(), 0, 6986);
  const box = new StubElement("div");
  box.append(grid.renderGrid(0, s, { size: "small", names: {}, meta: INDEX }));
  const row = rowOfSlot(box, 0)[0];
  assert(row.textContent.indexOf("属性：神火") >= 0 && row.textContent.indexOf("基础：神攻") >= 0,
    "缩略格缺属性/基础：" + row.textContent);
  const compact = row.querySelectorAll(".unit-meta.compact");
  assert(compact.length >= 2, "缩略格元信息没有紧凑类：" + compact.length);
});

// ---------------------------------------------------------------- 三颗上限（U07–U11）
// 后端预览的权威形状：stars[] 里基座 counted=false，星灵 counted=true（含未点亮）。
// 测试里按同一口径造数据（0 = 星迹·核心、1 = 星迹·连结基座不占名额）。
function fakeQuota(segments) {
  const stars = [];
  let used = 0, normal = 0, exclusive = 0;
  segments.forEach((seg, pos) => {
    (seg || []).forEach((it) => {
      const counted = !(Number(it.id) === 0 || Number(it.id) === 1);
      const excl = Number(it.id) === 420;
      if (counted) { used += 1; if (excl) exclusive += 1; else normal += 1; }
      stars.push({ position: pos, id: Number(it.id), counted, lit: it.lit !== false, exclusive: excl });
    });
  });
  return { limit: 3, used, normal, exclusive, over: used > 3, errors: [], stars, bases: [] };
}
const SEG5 = [[{ id: 0, lit: true }],
  [{ id: 1, lit: true }, { id: 357, lit: true }],
  [{ id: 1, lit: true }, { id: 350, lit: true }],
  [{ id: 1, lit: true }, { id: 352, lit: true }],
  [{ id: 1, lit: true }, { id: 354, lit: true }],
  [{ id: 420, lit: true }]];
function seg3() {
  let segs = SEG5.map((s) => s.slice());
  segs = quota.removeStarAt(segs, fakeQuota(SEG5), 4, 354);
  segs = quota.removeStarAt(segs, fakeQuota(SEG5), 3, 352);
  return segs;
}
const FIVE = fakeQuota(SEG5);
const THREE = fakeQuota(seg3());
const POSITIONS = [
  { index: 0, name: "星迹·核心", slot_role: "核心", editable: false, allowed: [0], note: "核心位置只放星迹·核心" },
  { index: 1, name: "星迹·连结", slot_role: "连结", editable: true, allowed: [1, 357, 350], note: "连结位置允许任意官方非专属星灵" },
  { index: 2, name: "星迹·连结", slot_role: "连结", editable: true, allowed: [1, 357, 350], note: "连结位置允许任意官方非专属星灵" },
  { index: 3, name: "星迹·连结", slot_role: "连结", editable: true, allowed: [1, 352, 354], note: "连结位置允许任意官方非专属星灵" },
  { index: 4, name: "星迹·连结", slot_role: "连结", editable: true, allowed: [1, 352, 354], note: "连结位置允许任意官方非专属星灵" },
  { index: 5, name: "星灵·女帝", slot_role: "专属星灵", editable: true, allowed: [420], note: "只认该精灵自己的专属星灵" },
];
const ENTRIES = [
  { id: 357, name: "星灵·生命" }, { id: 350, name: "星灵·暴击" }, { id: 352, name: "星灵·命中与抵抗" },
  { id: 354, name: "星灵·破击" }, { id: 420, name: "星灵·女帝", exclusive: true },
];

await check("U07 三颗合法并准确显示 3/3，基座不占配额", () => {
  const text = quota.quotaText(THREE);
  assert(text.indexOf("3/3") >= 0, "计数不对：" + text);
  assert(quota.canAddStar(THREE).ok === false, "3/3 还允许新增");
  assert(quota.canAddStar(THREE).reason.indexOf("最多装备 3 个星灵") >= 0,
    "3/3 的中文原因不对：" + quota.canAddStar(THREE).reason);
  const bases = quota.baseIdsOf(THREE, 1);
  assert(bases.length === 1 && bases[0] === 1, "基座识别不对：" + bases);
  assert(quota.starsAt(seg3(), 1, THREE).length === 1, "该位置星灵数不对");
  assert(quota.checkSegments(seg3(), THREE).over === false, "三颗被误判超限");
});

await check("U08 未点亮仍占名额：三颗中一颗未点亮时拒绝第四颗", () => {
  const segs = seg3();
  segs[2][1] = Object.assign({}, segs[2][1], { lit: false });        // 一颗未点亮
  const q = fakeQuota(segs);
  assert(q.used === 3, "未点亮的星灵没有被算进名额：" + q.used);
  const add = quota.setStarAt(segs, q, 3, { id: 352, lit: true });
  const after = quota.checkSegments(add, q);
  assert(after.counted === 4, "第四颗没有被计数：" + after.counted);
  assert(after.over === true && after.errors.join("；").indexOf("最多装备 3 个星灵") >= 0,
    "第四颗应当被本地预告拒绝：" + JSON.stringify(after));
  // 失败操作不改动原数组（无副作用）
  assert(segs[3].length === 1, "预告检查改动了原星轮数据：" + JSON.stringify(segs[3]));
});

await check("U11 旧四至五颗完整显示、可逐次卸到三颗、基座不丢", () => {
  let segs = SEG5.map((s) => s.slice());
  assert(quota.checkSegments(segs, FIVE).counted === 5, "五颗没有被完整计数");
  const order = [[4, 354], [3, 352]];                       // 逐颗卸下（保留基座）
  for (const [pos, id] of order) {
    segs = quota.removeStarAt(segs, FIVE, pos, id);
    assert(quota.basesAt(segs, pos, FIVE).length === 1, "卸下星灵时把基座一起删了：" + JSON.stringify(segs[pos]));
  }
  assert(quota.checkSegments(segs, FIVE).counted === 3, "逐次卸下后不是三颗：" + quota.checkSegments(segs, FIVE).counted);
  assert(quota.checkSegments(segs, FIVE).over === false, "卸到三颗仍然超限");
  assert(segs[0][0].id === 0 && segs[1][0].id === 1, "核心/连结基座没保留：" + JSON.stringify(segs));
  // 位置索引不变（不把后面的段压到前面）
  const encoded = segs.map((s) => s.map((i) => i.id).join("#")).join("|");
  assert(encoded === "0|1#357|1#350|1|1|420", "位置索引被压缩重排：" + encoded);
});

await check("U09 替换是一次原子变更：不 append 后再让后端报超限", () => {
  const base = seg3();
  const replaced = quota.setStarAt(base, THREE, 1, { id: 350, lit: true });
  const seg = replaced[1];
  assert(seg.length === 2, "替换后该位置不是「基座 + 一颗星灵」：" + JSON.stringify(seg));
  assert(seg[0].id === 1 && seg[1].id === 350, "替换结果不对：" + JSON.stringify(seg));
  assert(replaced[3].length === 1, "替换影响了别的位置：" + JSON.stringify(replaced[3]));
  assert(replaced.length === 6, "替换改变了位置数量：" + replaced.length);
  assert(quota.checkSegments(replaced, THREE).counted === 3, "替换后计数变了");
  // 一次写入：只产生一份新的方案结构，原数据不被就地修改
  assert(base[1][1].id === 357, "替换就地改动了原数组（不是原子替换）");
});

await check("U10 候选按位置许可过滤，越界与重复不提供", () => {
  const cand = quota.starCandidates(POSITIONS, 3, ENTRIES, seg3(), THREE);
  assert(cand.editable === true, "连结位置应可编辑");
  assert(cand.free.map((e) => e.id).join(",") === "352,354",
    "候选没有按「位置许可 + 未装在别处」过滤：" + JSON.stringify(cand.free.map((e) => e.id)));
  const core = quota.starCandidates(POSITIONS, 0, ENTRIES, SEG5, FIVE);
  assert(core.editable === false, "核心位置不应可编辑");
  assert(Array.isArray(core.free) && core.free.length === 0, "不可编辑位置也必须返回 free 数组：" + JSON.stringify(core));
  const excl = quota.starCandidates(POSITIONS, 5, ENTRIES, SEG5, FIVE);
  assert(excl.options.map((e) => e.id).join(",") === "420", "专属位置许可不对：" + JSON.stringify(excl.options));
  const noApi = quota.starCandidates([], 1, ENTRIES, SEG5, FIVE);
  assert(noApi.options.length === 0 && noApi.reason.indexOf("许可") >= 0, "缺许可信息时应明确拒绝：" + noApi.reason);
  assert(Array.isArray(noApi.free) && noApi.free.length === 0,
    "缺许可信息时也必须返回 free 数组（否则界面渲染会崩）：" + JSON.stringify(noApi));
  const missingPos = quota.starCandidates(POSITIONS, 9, ENTRIES, SEG5, FIVE);
  assert(Array.isArray(missingPos.free) && missingPos.free.length === 0 && missingPos.editable === false,
    "位置不在许可表里也必须返回完整形状：" + JSON.stringify(missingPos));
});

await check("U11 卸下全部星灵只清可选星灵，核心/连结基座原样保留", () => {
  const cleared = quota.clearStars(SEG5, FIVE);
  assert(cleared.length === 6, "位置数量被改变：" + cleared.length);
  assert(cleared[0][0].id === 0, "核心基座被删：" + JSON.stringify(cleared[0]));
  assert(cleared[1].length === 1 && cleared[1][0].id === 1, "连结基座被删：" + JSON.stringify(cleared[1]));
  assert(quota.checkSegments(cleared, FIVE).counted === 0, "卸下全部后还有星灵");
  assert(quota.checkSegments(cleared, FIVE).over === false, "卸下全部后仍超限");
});

await check("U08 超限草稿的显示文案与「不是可运行配置」明确", () => {
  const text = quota.quotaText(FIVE);
  assert(text.indexOf("5/3") >= 0 && text.indexOf("超过上限") >= 0, "超限文案不对：" + text);
  const detail = quota.quotaDetail(FIVE);
  assert(detail.indexOf("未点亮的星灵也占名额") >= 0 && detail.indexOf("基座不占名额") >= 0,
    "超限说明缺少口径：" + detail);
  const fromPreview = quota.quotaFrom({ astrolabe_quota: FIVE, quota_enforced: true }, null);
  assert(fromPreview.used === 5 && fromPreview.over === true, "从预览读名额失败：" + JSON.stringify(fromPreview));
  assert(quota.quotaFrom({}, null) === null, "没有后端数据时应返回 null 而不是猜 0");
});

const failed = results.filter((r) => !r.ok);
for (const r of results) console.log((r.ok ? "通过" : "失败") + "  " + r.name + (r.ok ? "" : "：" + r.why));
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
