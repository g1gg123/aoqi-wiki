#!/usr/bin/env node
// 元能技按上阵元素师授予与多幻元技前端纯函数自检
// 由 tests/sim/test_element_gating_frontend.py 调用；也可单独运行：
//   node web/js/sim/element-gating.selftest.mjs
// 退出码 0 = 全部通过。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

const results = [];
const assert = (cond, why) => { if (!cond) throw new Error(why); };
async function check(name, fn) {
  try { await fn(); results.push({ name, ok: true }); }
  catch (err) { results.push({ name, ok: false, why: err && err.message ? err.message : String(err) }); }
}

const side = await load("side.js");
const meta = await load("meta.js");

// ---------------------------------------------------------------- 1. 元能技候选计算
await check("元能技候选只包含上阵元素师授予的技能，且包含授予者格号与精灵名", () => {
  const s = side.normalizeSide({
    formation: {
      ps: [
        { p: 0, r: 1000 },
        { p: 2, r: 7396 },
        { p: 5, r: 6496 },
        { p: 7, r: 7412 },
      ],
      sc: {},
    },
  });
  const byRace = {
    1000: { name: "普通精灵" },
    7396: { name: "极", element_skill: 507396 },
    6496: { name: "王者", element_skill: 506496 },
    7412: { name: "极皮肤", element_skill: 507396 },
  };
  const elementSkills = [
    { id: 507396, name: "灵初元素极转化技", modeled: true },
    { id: 506496, name: "王者赋能技", modeled: false },
    { id: 509999, name: "未上阵技能", modeled: true },
  ];

  const candidates = side.elementSkillCandidates(s, byRace, elementSkills);
  assert(candidates.length === 2, "候选数量不等于 2：" + candidates.length);
  const c7396 = candidates.find((c) => c.id === 507396);
  assert(c7396, "缺少技能 507396");
  assert(c7396.granters.length === 2, "507396 授予者应有 2 只，实际：" + c7396.granters.length);
  assert(c7396.granters[0].slot === 2 && c7396.granters[0].name === "极", "授予者 1 不符合预期");
  assert(c7396.granters[1].slot === 7 && c7396.granters[1].name === "极皮肤", "授予者 2 不符合预期");

  const c6496 = candidates.find((c) => c.id === 506496);
  assert(c6496, "缺少技能 506496");
  assert(c6496.granters.length === 1 && c6496.granters[0].slot === 5, "506496 授予者不符合预期");
  assert(!candidates.some((c) => c.id === 509999), "未上阵的技能出现在候选中");
});

// ---------------------------------------------------------------- 2. 元能技失效清除
await check("元能技失效清除：下阵最后一名授予者时清除，幻元技不受影响；原无资格不自动清除", () => {
  const selfSkillIds = new Set([744701]);
  const byRace = {
    7396: { name: "极", element_skill: 507396 },
    7447: { name: "诺雅", self_element_skill: 744701 },
  };

  // 1) 原先合法，下阵 7396 后失去授予者
  const prev = side.normalizeSide({
    formation: {
      ps: [{ p: 2, r: 7396 }, { p: 8, r: 7447 }],
      sc: {
        ts: {
          s: [
            { i: 507396, s: [{ p: 2, i: 0 }] },
            { i: 744701, s: [{ p: 8, i: 1 }] },
          ],
        },
      },
    },
  });
  const next = side.normalizeSide({
    formation: {
      ps: [{ p: 8, r: 7447 }],
      sc: {
        ts: {
          s: [
            { i: 507396, s: [{ p: 2, i: 0 }] },
            { i: 744701, s: [{ p: 8, i: 1 }] },
          ],
        },
      },
    },
  });

  const res = side.cleanInvalidElementSkill(next, prev, byRace, selfSkillIds);
  assert(res.cleared === true, "应被清除");
  assert(res.clearedSkillId === 507396, "清除的技能号不匹配：" + res.clearedSkillId);
  assert(side.elementSkillOf(res.side, selfSkillIds) === null, "res.side 中仍有元能技");
  const selfRemains = side.selfElementSkillsOf(res.side, selfSkillIds);
  assert(selfRemains.length === 1 && selfRemains[0].casterSlot === 8, "幻元技条目被误删或受影响");

  // 2) 原先就无资格（导入代码），不自动清除
  const prevInvalid = side.normalizeSide({
    formation: {
      ps: [{ p: 8, r: 7447 }],
      sc: { ts: { s: [{ i: 507396, s: [{ p: 8, i: 0 }] }] } },
    },
  });
  const nextInvalid = side.normalizeSide({
    formation: {
      ps: [{ p: 8, r: 7447 }],
      sc: { ts: { s: [{ i: 507396, s: [{ p: 8, i: 0 }] }] } },
    },
  });
  const res2 = side.cleanInvalidElementSkill(nextInvalid, prevInvalid, byRace, selfSkillIds);
  assert(res2.cleared === false, "原无资格不应自动清除");
  assert(side.elementSkillOf(res2.side, selfSkillIds) !== null, "原无资格元能技被误删");
});

// ---------------------------------------------------------------- 3. 幻元技多条共存与同格替换
await check("幻元技多条共存、同格替换、删除指定格", () => {
  const selfSkillIds = new Set([744701, 756001]);
  let s = side.emptySide();

  // 设置格 1 幻元技
  s = side.setSelfElementSkill(s, 744701, 1, 0, selfSkillIds);
  // 设置格 4 幻元技
  s = side.setSelfElementSkill(s, 756001, 4, 1, selfSkillIds);

  const list = side.selfElementSkillsOf(s, selfSkillIds);
  assert(list.length === 2, "幻元技条目数应为 2，实际：" + list.length);
  assert(list[0].casterSlot === 1 && list[0].skillId === 744701 && list[0].index === 0, "格 1 条目异常");
  assert(list[1].casterSlot === 4 && list[1].skillId === 756001 && list[1].index === 1, "格 4 条目异常");

  // 同格替换：修改格 1 的 index
  s = side.setSelfElementSkill(s, 744701, 1, 2, selfSkillIds);
  const list2 = side.selfElementSkillsOf(s, selfSkillIds);
  assert(list2.length === 2, "同格替换后条目数应依然为 2");
  assert(list2[0].casterSlot === 1 && list2[0].index === 2, "格 1 下标未更新");
  assert(list2[1].casterSlot === 4 && list2[1].index === 1, "格 4 条目被破坏");

  // 删除格 1
  s = side.setSelfElementSkill(s, null, 1, 0, selfSkillIds);
  const list3 = side.selfElementSkillsOf(s, selfSkillIds);
  assert(list3.length === 1, "删除格 1 后应只剩 1 条");
  assert(list3[0].casterSlot === 4, "剩余的条目不是格 4");
});

// ---------------------------------------------------------------- 4. selfElementSkillsOf 排序与单条兼容
await check("selfElementSkillsOf 按格号升序返回，selfElementSkillOf 返回第一条", () => {
  const selfSkillIds = new Set([744701, 756001]);
  let s = side.emptySide();
  s = side.setSelfElementSkill(s, 756001, 6, 1, selfSkillIds);
  s = side.setSelfElementSkill(s, 744701, 2, 0, selfSkillIds);

  const all = side.selfElementSkillsOf(s, selfSkillIds);
  assert(all.length === 2, "条目数应为 2");
  assert(all[0].casterSlot === 2 && all[1].casterSlot === 6, "未按格号升序排序");

  const single = side.selfElementSkillOf(s, selfSkillIds);
  assert(single && single.casterSlot === 2, "single 应该返回首条");
});

// ---------------------------------------------------------------- 5. 移动、交换、下阵对多条幻元技的影响
await check("moveMain/swapMain/removeAt 正确维护多条幻元技的格号或清除", () => {
  const selfSkillIds = new Set([744701, 756001]);
  let s = side.normalizeSide({
    formation: {
      ps: [
        { p: 1, r: 7447 },
        { p: 4, r: 7560 },
        { p: 8, r: 1000 },
      ],
      sc: {},
    },
  });
  s = side.setSelfElementSkill(s, 744701, 1, 0, selfSkillIds);
  s = side.setSelfElementSkill(s, 756001, 4, 1, selfSkillIds);

  // 1) 移动格 1 到格 2
  const sMove = side.moveMain(s, 1, 2);
  const listMove = side.selfElementSkillsOf(sMove, selfSkillIds);
  assert(listMove.length === 2, "移动后应保持 2 条幻元技");
  assert(listMove[0].casterSlot === 2 && listMove[0].skillId === 744701, "格 1 未正确移动到格 2");
  assert(listMove[1].casterSlot === 4 && listMove[1].skillId === 756001, "格 4 受移动影响");

  // 2) 交换格 2 和格 4
  const sSwap = side.swapMain(sMove, 2, 4);
  const listSwap = side.selfElementSkillsOf(sSwap, selfSkillIds);
  assert(listSwap.length === 2, "交换后应保持 2 条幻元技");
  // 升序排：第 0 条是 casterSlot 2（原格 4 的 756001），第 1 条是 casterSlot 4（原格 2 的 744701）
  assert(listSwap[0].casterSlot === 2 && listSwap[0].skillId === 756001 && listSwap[0].index === 1, "交换后格 2 幻元技异常");
  assert(listSwap[1].casterSlot === 4 && listSwap[1].skillId === 744701 && listSwap[1].index === 0, "交换后格 4 幻元技异常");

  // 3) 下阵格 4
  const sRemove = side.removeAt(sSwap, 4);
  const listRemove = side.selfElementSkillsOf(sRemove, selfSkillIds);
  assert(listRemove.length === 1, "下阵后应只剩 1 条幻元技");
  assert(listRemove[0].casterSlot === 2 && listRemove[0].skillId === 756001, "下阵格 4 后格 2 幻元技应保留");
});

// ---------------------------------------------------------------- 6. elementLine 格子属性覆盖渲染
await check("elementLine 属性覆盖格式化：幻元覆盖与原属性同异判定", () => {
  const metaObj = { element: "神光", base: "神平衡" };

  // 变换成不同属性
  const lineDiff = meta.elementLine(metaObj, { name: "神暗" });
  assert(lineDiff === "属性：神暗（幻元，原神光）　基础：神平衡", "变换不同属性文字不符合预期：" + lineDiff);

  // 变换成相同属性（不带括号）
  const lineSame = meta.elementLine(metaObj, { name: "神光" });
  assert(lineSame === "属性：神光　基础：神平衡", "变换相同属性文字不符合预期：" + lineSame);

  // 无覆盖
  const lineNone = meta.elementLine(metaObj, null);
  assert(lineNone === "属性：神光　基础：神平衡", "无覆盖文字不符合预期：" + lineNone);
});

const failed = results.filter((r) => !r.ok);
for (const r of results) console.log((r.ok ? "通过" : "失败") + "  " + r.name + (r.ok ? "" : "：" + r.why));
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
