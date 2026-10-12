// 第五点 Codex 修复复验 R08–R11 的前端行为回归（驱动真实模块，断言修复后的期望行为）。
// 由 tests/sim/test_fifth_reverify_frontend.py 调用；也可单独运行：
//   node web/js/sim/reverify.selftest.mjs
// 退出码 0 = 全部通过。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

// store.js 顶层读 window.localStorage（有 try）；给一个内存版，模拟浏览器刷新前后的存档
const memory = new Map();
globalThis.window = { localStorage: {
  getItem: (k) => (memory.has(k) ? memory.get(k) : null),
  setItem: (k, v) => { memory.set(k, String(v)); },
  removeItem: (k) => { memory.delete(k); },
} };

const results = [];
const assert = (cond, why) => { if (!cond) throw new Error(why); };
async function check(name, fn) {
  try { await fn(); results.push({ name, ok: true }); }
  catch (err) { results.push({ name, ok: false, why: err && err.message ? err.message : String(err) }); }
}
const deferred = () => { let resolve; const promise = new Promise((r) => { resolve = r; }); return { promise, resolve }; };
const tick = () => new Promise((r) => setTimeout(r, 0));

const side = await load("side.js");
const store = await load("store.js");
const unit = await load("unit.js");
const hero = await load("hero.js");
const home = await load("home.js");
const { api } = await import(pathToFileURL(path.join(here, "..", "api.js")).href);

// ---------------------------------------------------------------- R08 万变颜色
await check("R08 万变来源编号保留，目标只列同色", () => {
  // 后端回填口径：id = 生效目标、star_id = 原万变星神
  const parts = unit.wanderParts({ id: 54, level: 8, star_id: 79 });
  assert(parts.origin === 79 && parts.target === 54, "回填后丢了万变来源：" + JSON.stringify(parts));
  const entries = [{ id: 54, color: "金" }, { id: 66, color: "红" }, { id: 86, color: null }, { id: 80, color: "红" }];
  const gold = unit.wanderTargets(79, entries).map((e) => e.id);
  const red = unit.wanderTargets(80, entries).map((e) => e.id);
  assert(JSON.stringify(gold) === "[54]", "万变金星的目标混入了别的颜色：" + gold);
  assert(JSON.stringify(red) === "[66]", "万变红星的目标混入了别的颜色或万变本身：" + red);
  assert(unit.wanderTargets(66, entries).length === 0, "普通星神不该有万变目标");
});

// ---------------------------------------------------------------- R09 无加成
await check("R09 选「无加成」后刷新仍是 0，不被代码里的旧 a 改回", () => {
  const before = side.normalizeSide({ formation: { ps: [{ p: 0, r: 7505 }], sc: {}, a: 3 }, affix: 3 });
  assert(before.affix === 3, "代码里的 a=3 没有带进 affix");
  const chosen = Object.assign({}, before, { affix: 0, formation: Object.assign({}, before.formation, { a: 0 }) });
  store.setSide(0, chosen);
  const again = side.normalizeSide(JSON.parse(JSON.stringify(store.sideOf(0))));    // 模拟刷新：存档再读一次
  assert(again.affix === 0, "刷新后 affix 变回了 " + again.affix);
  assert(again.formation.a === 0, "formation.a 没有同步成 0：" + again.formation.a);
  // 只改 affix、没改 formation.a（旧入口）也要以 affix 为准
  const legacy = side.normalizeSide({ formation: { ps: [], sc: {}, a: 5 }, affix: 0 });
  assert(legacy.affix === 0 && legacy.formation.a === 0, "affix=0 被 formation.a=5 覆盖：" + JSON.stringify(legacy));
  // 代码里没有 a、也没有 affix：无加成
  assert(side.normalizeSide({ formation: { ps: [], sc: {} } }).affix === 0, "缺省不是无加成");
});

// ---------------------------------------------------------------- R10 英雄技乱序响应
function heroHarness() {
  let current = { formation: { ps: [{ p: 0, r: 1 }], sc: { h: { i: 900 } } } };
  const calls = [];
  const tracker = hero.createHeroTracker({
    fetchCandidates: (params) => { const d = deferred(); calls.push({ params, d }); return d.promise; },
    keyOf: (s) => JSON.stringify(s.formation.ps),
    paramsOf: (key) => ({ key }),
    currentKey: () => JSON.stringify(current.formation.ps),
    onReady: () => {},
  });
  const heroOf = (s) => (s.formation.sc.h || {}).i || null;
  const setHero = (s, id) => ({ formation: Object.assign({}, s.formation, { sc: id ? { h: { i: id } } : {} }) });
  const change = hero.createHeroChange({ tracker, getSide: () => current, setSide: (s) => { current = s; }, heroOf, setHero });
  return { tracker, change, calls, get: () => current };
}
const GRANTED = { list: [{ id: 900 }] }, NONE = { list: [] };

await check("R10 对照：下阵最后一名授予者后清除失效英雄技", async () => {
  const h = heroHarness();
  const first = h.tracker.refresh(h.get()); h.calls[0].d.resolve(GRANTED); await first;
  const done = h.change({ formation: { ps: [], sc: { h: { i: 900 } } } });
  await tick(); h.calls[1].d.resolve(NONE);
  assert(await done === true, "没有清除失效英雄技");
  assert(!h.get().formation.sc.h, "英雄技还在：" + JSON.stringify(h.get()));
});

await check("R10 快速下阵再恢复：旧响应不能清掉恢复后的合法英雄技，也不能改回旧阵容", async () => {
  const h = heroHarness();
  const first = h.tracker.refresh(h.get()); h.calls[0].d.resolve(GRANTED); await first;
  const original = JSON.parse(JSON.stringify(h.get()));
  const removed = h.change({ formation: { ps: [], sc: { h: { i: 900 } } } });          // 下阵：请求挂起
  await tick();
  const restored = h.change(original);                                                  // 立刻恢复（命中缓存）
  await restored;
  h.calls[1].d.resolve(NONE);                                                           // 旧响应这时才返回
  await removed;
  assert(JSON.stringify(h.get()) === JSON.stringify(original), "阵容被旧响应改动：" + JSON.stringify(h.get()));
  assert(h.get().formation.sc.h && h.get().formation.sc.h.i === 900, "恢复后的合法英雄技被清掉");
});

await check("R10 候选未知时不自动清除原值", async () => {
  const h = heroHarness();                                                              // 从未取到候选
  const done = h.change({ formation: { ps: [], sc: { h: { i: 900 } } } });
  await tick(); h.calls[0].d.resolve(NONE);
  assert(await done === false, "改之前合法性未知却清除了英雄技");
});

// ---------------------------------------------------------------- R11 PVP 实例
await check("R11 首页速度按手选实例请求，换实例重新请求、不复用缓存", async () => {
  const seen = [];
  const original = api.unitPreview;
  api.unitPreview = async (params) => {
    seen.push(params);
    return { overridden: { 速度: params.instance_id === 11 ? 1000 : (params.instance_id === 22 ? 700 : 999) } };
  };
  try {
    let s = side.normalizeSide({ formation: { ps: [{ p: 0, r: 7505 }], sc: {} }, pvp: { code: "x" } });
    const first = await home.mainSpeed(0, s.formation.ps[0], s, "排位赛");
    assert(seen[0].instance_id === undefined && first.speed === 999, "没手选时应交给后端取默认实例");
    s = side.setInstanceChoice(s, 7505, 22);                                             // 低战力实例
    const low = await home.mainSpeed(0, s.formation.ps[0], s, "排位赛");
    assert(seen.length === 2 && seen[1].instance_id === 22, "请求没有带手选实例：" + JSON.stringify(seen[1]));
    assert(low.speed === 700, "速度不是手选实例的：" + low.speed);
    s = side.setInstanceChoice(s, 7505, 11);
    const other = await home.mainSpeed(0, s.formation.ps[0], s, "排位赛");
    assert(seen.length === 3 && seen[2].instance_id === 11 && other.speed === 1000, "换实例后复用了旧缓存");
    const right = await home.mainSpeed(1, s.formation.ps[0], s, "排位赛");
    assert(seen[3].instance_id === undefined && right, "右阵（对手）不该带我方实例选择");
  } finally { api.unitPreview = original; }
});

await check("R11 实例选择按本体保存（皮肤/关联精灵都用本体键）", () => {
  const baseOf = (r) => ({ 7433: 6986 }[r] || r);
  let s = side.normalizeSide({ formation: { ps: [{ p: 0, r: 6986 }], sc: {} }, pvp: { code: "x" } });
  s = side.setInstanceChoice(s, 7433, 55, baseOf);                                      // 皮肤实例
  assert(side.instanceChoiceOf(s, 6986, baseOf) === 55, "皮肤实例没有记到本体键下");
});

// ---------------------------------------------------------------- R12 星神白名单
await check("R12 星神可选白名单：wanderTargets 只出白名单金/红、缺字段按 true、已装备非白名单保留原值", () => {
  const mixedEntries = [
    { id: 54, name: "命魂", color: "金", selectable: true },
    { id: 29, name: "旧金星29", color: "金", selectable: false }, // 旧金星，白名单外
    { id: 33, name: "命中注定", color: "金" },                   // 缺 selectable 字段，按 true 处理
    { id: 66, name: "气贯星河", color: "红", selectable: true },
    { id: 86, name: "守御圣印", color: "红", selectable: true },
    { id: 1, name: "小碎片", color: "红", selectable: false },   // 碎片/不可选
    { id: 80, name: "万变红星", color: "红", selectable: true },   // 万变红星本身不入候选
    { id: 79, name: "万变金星", color: "金", selectable: true },   // 万变金星本身不入候选
  ];
  // 1. wanderTargets 候选只出白名单内的金/红
  const gold = unit.wanderTargets(79, mixedEntries).map((e) => e.id);
  const red = unit.wanderTargets(80, mixedEntries).map((e) => e.id);
  assert(JSON.stringify(gold) === "[54,33]", "万变金星候选包含不可选或漏了缺字段：" + JSON.stringify(gold));
  assert(JSON.stringify(red) === "[66,86]", "万变红星候选包含不可选或漏了缺字段：" + JSON.stringify(red));

  // 2. 缺字段按 true，明确 false 为 false
  assert(unit.isSelectableStargod({ id: 66, selectable: true }) === true, "selectable: true 应为 true");
  assert(unit.isSelectableStargod({ id: 29, selectable: false }) === false, "selectable: false 应为 false");
  assert(unit.isSelectableStargod({ id: 33 }) === true, "缺 selectable 字段应按 true 处理");

  // 3. buildStargodOptions 生成的选项列表只含可选条目
  const optsNormal = unit.buildStargodOptions(mixedEntries, mixedEntries, null, null);
  const optIds = optsNormal.map((o) => o.value);
  assert(optIds.includes(54) && optIds.includes(33) && optIds.includes(66) && optIds.includes(86), "可选星神必须出现在候选下拉");
  assert(!optIds.includes(29) && !optIds.includes(1), "不可选星神（29/1）不应出现在候选下拉");

  // 4. 当前已装备的值不在白名单里时，保留一项「原值（不在可选列表）」让它照常显示，可以换掉但不会被自动清除
  const unlistedEquippedValue = { id: 29, level: 8 };
  const parts29 = unit.wanderParts(unlistedEquippedValue);
  const optsWithUnlisted = unit.buildStargodOptions(mixedEntries, mixedEntries, unlistedEquippedValue, parts29);
  const firstOpt = optsWithUnlisted[0];
  assert(firstOpt && firstOpt.value === 29, "当前已装备的白名单外星神没有保留在下拉第一项：" + JSON.stringify(firstOpt));
  assert(firstOpt.label.includes("原值（不在可选列表）"), "当前已装备的白名单外星神没有标记「原值（不在可选列表）」：" + firstOpt.label);

  // 5. 按颜色筛选星神：先选颜色，下拉候选只出该颜色的可选星神
  assert(Array.isArray(unit.STARGOD_COLOR_OPTIONS), "STARGOD_COLOR_OPTIONS 必须是数组");
  assert(unit.STARGOD_COLOR_OPTIONS.some((o) => o.value === "红"), "颜色选项必须包含红星");
  assert(unit.STARGOD_COLOR_OPTIONS.some((o) => o.value === "金"), "颜色选项必须包含金星");
  assert(unit.STARGOD_COLOR_OPTIONS.some((o) => o.value === "紫"), "颜色选项必须包含紫星");

  const optsRed = unit.buildStargodOptions(mixedEntries, mixedEntries, null, null, "红");
  const redIds = optsRed.map((o) => o.value);
  assert(redIds.includes(66) && redIds.includes(86) && redIds.includes(80), "红色筛选应包含红星");
  assert(!redIds.includes(54) && !redIds.includes(33) && !redIds.includes(79), "红色筛选不应包含金星");

  const optsGold = unit.buildStargodOptions(mixedEntries, mixedEntries, null, null, "金");
  const goldIds = optsGold.map((o) => o.value);
  assert(goldIds.includes(54) && goldIds.includes(33) && goldIds.includes(79), "金色筛选应包含金星");
  assert(!goldIds.includes(66) && !goldIds.includes(86) && !goldIds.includes(80), "金色筛选不应包含红星");

  const optsAll = unit.buildStargodOptions(mixedEntries, mixedEntries, null, null, "all");
  const allIds = optsAll.map((o) => o.value);
  assert(allIds.includes(54) && allIds.includes(33) && allIds.includes(66) && allIds.includes(86), "全部颜色筛选应包含全部可选");
});

const failed = results.filter((r) => !r.ok);
for (const r of results) console.log((r.ok ? "通过" : "失败") + "  " + r.name + (r.ok ? "" : "：" + r.why));
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
