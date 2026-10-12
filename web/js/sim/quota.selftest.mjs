#!/usr/bin/env node
// 布阵格元信息与星轮**闪耀上限**的**前端行为**自检（2026-10-12 规格 §1.3/§2.3；U01–U03 沿用）。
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

// ---------------------------------------------------------------- 闪耀上限（U07–U11 现口径）
// 后端预览的权威形状：stars[] 里基座 base=true/counted=false，星灵 counted=是否闪耀。
// 测试里按同一口径造数据（0 = 星迹·核心、1 = 星迹·连结基座不占闪耀名额）。
function fakeQuota(segments) {
  const stars = [];
  let twinkled = 0, equipped = 0, normal = 0, exclusive = 0;
  segments.forEach((seg, pos) => {
    (seg || []).forEach((it) => {
      const base = Number(it.id) === 0 || Number(it.id) === 1;
      const excl = Number(it.id) === 420;
      const tw = !base && it.twinkle === true;
      if (!base) equipped += 1;
      if (tw) { twinkled += 1; if (excl) exclusive += 1; else normal += 1; }
      stars.push({ position: pos, id: Number(it.id), base, counted: tw, twinkled: tw,
        twinkle: it.twinkle === undefined ? null : it.twinkle, lit: it.lit !== false, exclusive: excl });    });
  });
  return { limit: 3, used: twinkled, twinkle: twinkled, equipped, positions: 5, normal, exclusive,
    over: twinkled > 3, draft: twinkled > 3, errors: [], stars, bases: [] };
}
// 模板 5 的真实形状：核心 + 4 个连结位置各一颗星灵 + 专属星灵，其中恰好 2 颗闪耀
const SEG5 = [[{ id: 0, lit: true }],
  [{ id: 1, lit: true }, { id: 357, lit: true, twinkle: true }],
  [{ id: 1, lit: true }, { id: 350, lit: true, twinkle: true }],
  [{ id: 1, lit: true }, { id: 352, lit: true, twinkle: false }],
  [{ id: 1, lit: true }, { id: 354, lit: true, twinkle: false }],
  [{ id: 420, lit: true, twinkle: false }]];
// 三颗闪耀（合法上限）与四颗闪耀（超限草稿）
function segTwinkled(count) {
  const segs = SEG5.map((s) => s.map((it) => Object.assign({}, it)));
  const spots = [[1, 357], [2, 350], [3, 352], [4, 354], [5, 420]];
  spots.forEach(([pos, id], i) => {
    const at = segs[pos].findIndex((it) => Number(it.id) === id);
    if (at >= 0) segs[pos][at].twinkle = i < count;
  });
  return segs;
}
const FIVE = fakeQuota(SEG5);                       // 5 颗装备、2 颗闪耀：合法，不是草稿
const THREE = fakeQuota(segTwinkled(3));            // 5 颗装备、3 颗闪耀：合法
const FOUR = fakeQuota(segTwinkled(4));             // 4 颗闪耀：超限草稿
// 位置 3、4 的星灵已卸下（候选过滤用；基座保留）
function segRemoved() {
  let segs = SEG5.map((s) => s.map((it) => Object.assign({}, it)));
  segs = quota.removeStarAt(segs, FIVE, 4, 354);
  segs = quota.removeStarAt(segs, FIVE, 3, 352);
  return segs;
}
const TWO = fakeQuota(segRemoved());                // 卸到 3 颗装备（2 颗闪耀）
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

await check("U07 默认模板的 5 颗装备/2 颗闪耀合法，标题显示 闪耀 2/3 与 已装备 5/5", () => {
  const text = quota.quotaText(FIVE);
  assert(text.indexOf("闪耀 2/3") >= 0, "计数不对：" + text);
  assert(text.indexOf("已装备 5/5") >= 0, "没有并列显示装备数量：" + text);
  assert(FIVE.over === false && FIVE.draft === false, "默认模板不该被当成超限草稿");
  const bases = quota.baseIdsOf(FIVE, 1);
  assert(bases.length === 1 && bases[0] === 1, "基座识别不对：" + bases);
  assert(quota.starsAt(SEG5, 1, FIVE).length === 1, "该位置星灵数不对");
  assert(quota.checkSegments(SEG5, FIVE).over === false, "默认模板被误判超限");
});

await check("U08 未闪耀不占名额：装备 5 颗但只闪耀 2 颗时还能再闪耀一颗", () => {
  const segs = SEG5.map((s) => s.map((it) => Object.assign({}, it)));
  const can = quota.canTwinkle(FIVE, { id: 352, twinkle: false });
  assert(can.ok === true, "未满 3 颗时不该禁用闪耀：" + can.reason);
  const next = quota.toggleActiveAt(segs, 3, 352, true);
  const after = quota.checkSegments(next, FIVE);
  assert(after.twinkled === 3 && after.over === false, "闪耀第三颗不该超限：" + JSON.stringify(after));
  assert(after.equipped === 5, "装备数量不该跟着变：" + after.equipped);
  // 打开闪耀必须同时点亮
  assert(next[3][1].twinkle === true && next[3][1].lit === true, "闪耀没有点亮：" + JSON.stringify(next[3]));
  // 失败操作不改动原数组（无副作用）
  assert(segs[3][1].twinkle === false, "预告检查改动了原星轮数据：" + JSON.stringify(segs[3]));
});

await check("U11 第四颗闪耀超限、可逐颗取消闪耀、基座与位置不丢", () => {
  assert(FOUR.over === true && FOUR.draft === true, "四颗闪耀没有被判超限");
  assert(quota.canTwinkle(FOUR, { id: 420, twinkle: false }).ok === false, "已满 3 颗还允许继续闪耀");
  assert(quota.canTwinkle(FOUR, { id: 420, twinkle: false }).reason.indexOf("闪耀已满 3 颗") >= 0,
    "满额时的中文原因不对：" + quota.canTwinkle(FOUR, { id: 420, twinkle: false }).reason);
  const cancelled = quota.toggleActiveAt(segTwinkled(4), 1, 357, false);
  assert(quota.checkSegments(cancelled, FOUR).twinkled === 3, "取消一颗闪耀后不是三颗");
  assert(quota.checkSegments(cancelled, FOUR).over === false, "取消到三颗仍然超限");
  assert(cancelled[0][0].id === 0 && cancelled[1][0].id === 1, "核心/连结基座没保留：" + JSON.stringify(cancelled));
  // 位置索引不变（不把后面的段压到前面）
  const encoded = segTwinkled(3).map((s) => s.map((i) => i.id).join("#")).join("|");
  assert(encoded === "0|1#357|1#350|1#352|1#354|420", "位置索引被压缩重排：" + encoded);
  // 专属位置（第 6 段）只有一颗专属星灵、没有连结基座，段号不能被前移
  assert(encoded.split("|").length === 6, "位置数量被改变：" + encoded);});

await check("U09 替换是一次原子变更：不 append 后再让后端报超限", () => {
  const base = SEG5.map((s) => s.map((it) => Object.assign({}, it)));
  const replaced = quota.setStarAt(base, FIVE, 1, { id: 350, lit: true });
  const seg = replaced[1];
  assert(seg.length === 2, "替换后该位置不是「基座 + 一颗星灵」：" + JSON.stringify(seg));
  assert(seg[0].id === 1 && seg[1].id === 350, "替换结果不对：" + JSON.stringify(seg));
  assert(seg[1].twinkle === false, "新装上的星灵默认不该闪耀：" + JSON.stringify(seg[1]));
  assert(replaced[3].length === 2, "替换影响了别的位置：" + JSON.stringify(replaced[3]));
  assert(replaced.length === 6, "替换改变了位置数量：" + replaced.length);
  assert(base[1][1].id === 357, "替换就地改动了原数组（不是原子替换）");
  // 装备数量不设上限：已装 5 颗时仍能往空位置装（本样例每位置已满，这里用空位置验证 canAddStar）
  assert(quota.canAddStar(FIVE, POSITIONS, 1, { free: ENTRIES }).ok === true,
    "装备数量不该受闪耀上限约束");
});

await check("U10 候选按位置许可过滤，越界与重复不提供", () => {
  const segs = segRemoved();
  const cand = quota.starCandidates(POSITIONS, 3, ENTRIES, segs, TWO);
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
  assert(quota.checkSegments(cleared, FIVE).twinkled === 0, "卸下全部后还有闪耀星灵");
  assert(quota.checkSegments(cleared, FIVE).over === false, "卸下全部后仍超限");
});

await check("U08 超限草稿的口径：闪耀 X/3、取消闪耀不卸下星灵", () => {
  const text = quota.quotaText(FOUR);
  assert(text.indexOf("闪耀 4/3") >= 0 && text.indexOf("超过上限") >= 0, "超限文案不对：" + text);
  const detail = quota.quotaDetail(FOUR);
  assert(detail.indexOf("未闪耀不占名额") >= 0 && detail.indexOf("闪耀必须点亮") >= 0,
    "说明缺少新口径：" + detail);
  const fromPreview = quota.quotaFrom({ astrolabe_quota: FOUR, quota_enforced: true }, null);
  assert(fromPreview.used === 4 && fromPreview.over === true, "从预览读配额失败：" + JSON.stringify(fromPreview));
  assert(fromPreview.equipped === 5, "装备数量没有读出来：" + JSON.stringify(fromPreview));
  assert(quota.quotaFrom({}, null) === null, "没有后端数据时应返回 null 而不是猜 0");
});

await check("修正4 未闪耀提示按 official basic 取数值：专属星灵 +5% 不是 +2%", () => {
  // 官方 AstrolabeConfig：普通星灵 basic 是「全属性率+0.02」、专属星灵是「全属性率+0.05」
  assert(quota.litOnlyText({ basic: "全属性率+0.02" }) === "只计全属性 +2%",
    "普通星灵：" + quota.litOnlyText({ basic: "全属性率+0.02" }));
  assert(quota.litOnlyText({ basic: "全属性率+0.05" }) === "只计全属性 +5%",
    "专属星灵：" + quota.litOnlyText({ basic: "全属性率+0.05" }));
  // 多段 basic 里挑「全属性率」那一项
  assert(quota.litOnlyText({ basic: "生命率+0.2#全属性率+0.05" }) === "只计全属性 +5%",
    "多段 basic：" + quota.litOnlyText({ basic: "生命率+0.2#全属性率+0.05" }));
  // 拿不到 basic 时不写死数字
  assert(quota.litOnlyText({}) === "只计点亮的全属性加成", "缺 basic：" + quota.litOnlyText({}));
  assert(quota.litOnlyText(null) === "只计点亮的全属性加成", "null：" + quota.litOnlyText(null));
  assert(quota.litOnlyText({ basic: "全属性率+0" }) === "只计全属性 +0%", "0 值照实显示");
  assert(quota.litOnlyText({ basic: "全属性率坏值" }) === "只计点亮的全属性加成", "解析不出时兜底");
  // starBasicRate 是同一个口径的出口
  assert(quota.starBasicRate({ basic: "全属性率+0.05" }) === 0.05
    && quota.starBasicRate({ basic: "全属性率+0.02" }) === 0.02
    && quota.starBasicRate({}) === null, "starBasicRate 口径不一致");
});

const failed = results.filter((r) => !r.ok);
for (const r of results) console.log((r.ok ? "通过" : "失败") + "  " + r.name + (r.ok ? "" : "：" + r.why));
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
