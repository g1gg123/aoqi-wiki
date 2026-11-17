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

// ---------------------------------------------------------------- 3. 幻元技整阵只保留一条、设第二只替换第一只、清空只删该格
await check("幻元技整阵只保留一条：设第二只替换第一只、同格替换、清空只删该格", () => {
  const selfSkillIds = new Set([744701, 756001]);
  let s = side.emptySide();

  // 设置格 1 幻元技
  s = side.setSelfElementSkill(s, 744701, 1, 0, selfSkillIds);
  let list = side.selfElementSkillsOf(s, selfSkillIds);
  assert(list.length === 1 && list[0].casterSlot === 1 && list[0].skillId === 744701 && list[0].index === 0, "设置格 1 幻元技异常");

  // 设置格 4 幻元技：设第二只替换第一只，只剩一条
  s = side.setSelfElementSkill(s, 756001, 4, 1, selfSkillIds);
  list = side.selfElementSkillsOf(s, selfSkillIds);
  assert(list.length === 1, "幻元技条目数应为 1，实际：" + list.length);
  assert(list[0].casterSlot === 4 && list[0].skillId === 756001 && list[0].index === 1, "格 4 条目异常");

  // 同格替换：修改格 4 的 index
  s = side.setSelfElementSkill(s, 756001, 4, 2, selfSkillIds);
  const list2 = side.selfElementSkillsOf(s, selfSkillIds);
  assert(list2.length === 1, "同格替换后条目数应依然为 1");
  assert(list2[0].casterSlot === 4 && list2[0].index === 2, "格 4 下标未更新");

  // 删除格 4
  const cleared4 = side.setSelfElementSkill(s, null, 4, 0, selfSkillIds);
  assert(side.selfElementSkillsOf(cleared4, selfSkillIds).length === 0, "删除格 4 后应为 0 条");

  // 导入存在多条时清空指定格：只删该格
  const multi = side.normalizeSide({
    formation: {
      ps: [{ p: 1, r: 7447 }, { p: 4, r: 7560 }],
      sc: {
        ts: {
          s: [
            { i: 744701, s: [{ p: 1, i: 0 }] },
            { i: 756001, s: [{ p: 4, i: 1 }] },
          ],
        },
      },
    },
  });
  const cleared1 = side.setSelfElementSkill(multi, null, 1, 0, selfSkillIds);
  const list4 = side.selfElementSkillsOf(cleared1, selfSkillIds);
  assert(list4.length === 1 && list4[0].casterSlot === 4, "多条时清空格 1 应保留格 4");

  // casterSlot 为 null 时删全部
  const clearedAll = side.setSelfElementSkill(multi, null, null, 0, selfSkillIds);
  assert(side.selfElementSkillsOf(clearedAll, selfSkillIds).length === 0, "casterSlot 为 null 时应删全部幻元技");
});

// ---------------------------------------------------------------- 4. selfElementSkillsOf 排序与单条兼容
await check("selfElementSkillsOf 按格号升序返回，selfElementSkillOf 返回第一条", () => {
  const selfSkillIds = new Set([744701, 756001]);
  const s = side.normalizeSide({
    formation: {
      ps: [{ p: 2, r: 7447 }, { p: 6, r: 7560 }],
      sc: {
        ts: {
          s: [
            { i: 756001, s: [{ p: 6, i: 1 }] },
            { i: 744701, s: [{ p: 2, i: 0 }] },
          ],
        },
      },
    },
  });

  const all = side.selfElementSkillsOf(s, selfSkillIds);
  assert(all.length === 2, "条目数应为 2");
  assert(all[0].casterSlot === 2 && all[1].casterSlot === 6, "未按格号升序排序");

  const single = side.selfElementSkillOf(s, selfSkillIds);
  assert(single && single.casterSlot === 2, "single 应该返回首条");
});

// ---------------------------------------------------------------- 5. 移动、交换、下阵对多条幻元技的影响
await check("moveMain/swapMain/removeAt 正确维护多条幻元技的格号或清除", () => {
  const selfSkillIds = new Set([744701, 756001]);
  const s = side.normalizeSide({
    formation: {
      ps: [
        { p: 1, r: 7447 },
        { p: 4, r: 7560 },
        { p: 8, r: 1000 },
      ],
      sc: {
        ts: {
          s: [
            { i: 744701, s: [{ p: 1, i: 0 }] },
            { i: 756001, s: [{ p: 4, i: 1 }] },
          ],
        },
      },
    },
  });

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
await check("elementLine 属性覆盖格式化：带 source（元素技/缺省幻元）与原属性同异判定", () => {
  const metaObj = { element: "神光", base: "神平衡" };

  // 元素技转换属性
  const lineEle = meta.elementLine(metaObj, { name: "神无极", source: "元素技" });
  assert(lineEle === "属性：神无极（元素技，原神光）　基础：神平衡", "元素技转换文字不符合预期：" + lineEle);

  // 幻元技转换属性（缺省 source 为「幻元」）
  const lineDiff = meta.elementLine(metaObj, { name: "神暗" });
  assert(lineDiff === "属性：神暗（幻元，原神光）　基础：神平衡", "变换不同属性文字不符合预期：" + lineDiff);

  // 幻元技显式 source 为「幻元」
  const linePhantom = meta.elementLine(metaObj, { name: "神暗", source: "幻元" });
  assert(linePhantom === "属性：神暗（幻元，原神光）　基础：神平衡", "显式幻元来源文字不符合预期：" + linePhantom);

  // 变换成相同属性（不带括号）
  const lineSame = meta.elementLine(metaObj, { name: "神光", source: "元素技" });
  assert(lineSame === "属性：神光　基础：神平衡", "变换相同属性文字不符合预期：" + lineSame);

  // 无覆盖
  const lineNone = meta.elementLine(metaObj, null);
  assert(lineNone === "属性：神光　基础：神平衡", "无覆盖文字不符合预期：" + lineNone);
});

// ---------------------------------------------------------------- 7. elementOverridesOf 属性覆盖映射
await check("elementOverridesOf 纯函数：元素技目标格生效、赋能技不产生覆盖、幻元技施放者格生效且优先", () => {
  const selfSkillIds = new Set([744701]);
  const elementSkills = [
    { id: 507396, name: "灵初元素极转化技", element_name: "神无极" },
    { id: 506496, name: "王者赋能技", element_name: null },
  ];
  const selfSkills = [
    { id: 744701, name: "诺雅幻元技", attributes: [{ index: 0, name: "神暗" }, { index: 1, name: "神光" }] },
  ];

  // 1) 元素技生效目标格 0，幻元技施放者格 4
  const s1 = side.normalizeSide({
    formation: {
      ps: [{ p: 0, r: 7396 }, { p: 4, r: 7447 }],
      sc: {
        ts: {
          s: [
            { i: 507396, s: [{ p: 0, i: 0 }] },
            { i: 744701, s: [{ p: 4, i: 0 }] },
          ],
        },
      },
    },
  });
  const ov1 = side.elementOverridesOf(s1, selfSkillIds, elementSkills, selfSkills);
  assert(ov1[0] && ov1[0].name === "神无极" && ov1[0].source === "元素技" && ov1[0].element_id === 27,
    "元素技目标格覆盖异常：" + JSON.stringify(ov1[0]));
  assert(ov1[4] && ov1[4].name === "神暗" && ov1[4].source === "幻元" && ov1[4].element_id === 24,
    "幻元技施放者格覆盖异常：" + JSON.stringify(ov1[4]));

  // 2) 赋能技（element_name 为 null）不产生覆盖
  const s2 = side.normalizeSide({
    formation: {
      ps: [{ p: 2, r: 6496 }],
      sc: {
        ts: {
          s: [{ i: 506496, s: [{ p: 2, i: 0 }] }],
        },
      },
    },
  });
  const ov2 = side.elementOverridesOf(s2, selfSkillIds, elementSkills, selfSkills);
  assert(!ov2[2], "赋能技不应产生属性覆盖：" + JSON.stringify(ov2[2]));

  // 3) 元素技与幻元技同格时以幻元技为准
  const s3 = side.normalizeSide({
    formation: {
      ps: [{ p: 1, r: 7447 }],
      sc: {
        ts: {
          s: [
            { i: 507396, s: [{ p: 1, i: 0 }] },
            { i: 744701, s: [{ p: 1, i: 1 }] },
          ],
        },
      },
    },
  });
  const ov3 = side.elementOverridesOf(s3, selfSkillIds, elementSkills, selfSkills);
  assert(ov3[1] && ov3[1].name === "神光" && ov3[1].source === "幻元" && ov3[1].element_id === 25,
    "同格时未以幻元技为准：" + JSON.stringify(ov3[1]));

  // 4) elementIdOf 支持数字/字符串编号与神属性中文名
  assert(side.elementIdOf("22", "神水") === 22 && side.elementIdOf(null, "神幻") === 28 && side.elementIdOf(null, "未知") === null,
    "elementIdOf 解析异常");
});

// ---------------------------------------------------------------- 8. gridHighlights 格子高亮纯函数
await check("gridHighlights 纯函数：契约/召唤进 summon、神使不进；元素技目标格与幻元技施放者格进 effect", () => {
  const selfSkillIds = new Set([744701]);
  // 格 0: 主精灵 + 同格神使 (ar=2, a.p=0)
  // 格 1: 主精灵，其契约精灵独立占格 3 (ar=0, a.p=3)
  // 格 4: 主精灵，其召唤精灵独立占格 7 (ar=1, a.p=7)
  // 格 8: 幻元师，施放者格 8
  // 元素技：目标格 3
  const s = side.normalizeSide({
    formation: {
      ps: [
        { p: 0, r: 1000, a: { p: 0, r: 2000 }, ar: 2 },
        { p: 1, r: 1001, a: { p: 3, r: 2001 }, ar: 0 },
        { p: 4, r: 1002, a: { p: 7, r: 2002 }, ar: 1 },
        { p: 8, r: 7447 },
      ],
      sc: {
        ts: {
          s: [
            { i: 507396, s: [{ p: 3, i: 0 }] },
            { i: 744701, s: [{ p: 8, i: 0 }] },
          ],
        },
      },
    },
  });

  const hl = side.gridHighlights(s, selfSkillIds);
  // summon: 格 3 (契约)、格 7 (召唤)；格 0 是神使，不进 summon
  assert(JSON.stringify(hl.summon) === JSON.stringify([3, 7]), "summon 高亮格异常：" + JSON.stringify(hl.summon));
  // effect: 元素技目标格 3 + 幻元技施放者格 8
  assert(JSON.stringify(hl.effect) === JSON.stringify([3, 8]), "effect 高亮格异常：" + JSON.stringify(hl.effect));

  // 同一格两种都成立：元素技目标格刚好是契约格 3
  assert(hl.summon.includes(3) && hl.effect.includes(3), "格 3 应同时具备 summon 与 effect 高亮");
});

// ---------------------------------------------------------------- 9. 契约兽也能授予元能技 / 施放幻元技
// 主人口径 2026-11-16：契约兽的元能技、幻元技、英雄技都可用。契约兽 = 独立占格的契约/召唤精灵。
await check("契约兽授予元能技：独立占格契约兽作元素师进候选与资格判定，神使不进", () => {
  const byRace = {
    1000: { name: "主人" },
    7396: { name: "极", element_skill: 507396 },
  };
  const elementSkills = [{ id: 507396, name: "灵初元素极转换技", modeled: true }];
  // 契约兽 7396 独立占 8 号格（ar=0）
  const withContract = side.normalizeSide({
    formation: { ps: [{ p: 0, r: 1000, ar: 0, a: { p: 8, r: 7396 } }], sc: {} },
  });
  const candidates = side.elementSkillCandidates(withContract, byRace, elementSkills);
  assert(candidates.length === 1, "契约兽授予的元能技没进候选：" + candidates.length);
  assert(candidates[0].granters.length === 1 && candidates[0].granters[0].slot === 8,
    "授予者应为 8 号格的契约兽");
  assert(side.isElementSkillValid(withContract, 507396, byRace) === true, "契约兽授予的元能技判成无资格");

  // 只有主精灵、没有契约兽时仍然无候选
  const withoutContract = side.normalizeSide({ formation: { ps: [{ p: 0, r: 1000 }], sc: {} } });
  assert(side.elementSkillCandidates(withoutContract, byRace, elementSkills).length === 0, "没有元素师却有候选");

  // 神使（ar=2 同格）不占自己的格 → 不进授予者池
  const servant = side.normalizeSide({
    formation: { ps: [{ p: 0, r: 1000, ar: 2, a: { p: 0, r: 7396 } }], sc: {} },
  });
  assert(side.elementSkillCandidates(servant, byRace, elementSkills).length === 0, "神使被当成元素师授予者");
  assert(side.isElementSkillValid(servant, 507396, byRace) === false, "神使被当成元能技授予者");
});

await check("契约兽的元能技失效清除：契约兽下阵后清除，神使不顶替", () => {
  const selfSkillIds = new Set([744701]);
  const byRace = { 1000: { name: "主人" }, 7396: { name: "极", element_skill: 507396 }, 7447: { name: "诺雅", self_element_skill: 744701 } };
  const prev = side.normalizeSide({
    formation: {
      ps: [{ p: 0, r: 1000, ar: 0, a: { p: 8, r: 7396 } }, { p: 4, r: 7447 }],
      sc: { ts: { s: [{ i: 507396, s: [{ p: 0, i: 0 }] }, { i: 744701, s: [{ p: 4, i: 1 }] }] } },
    },
  });
  const next = side.normalizeSide({
    formation: {
      ps: [{ p: 0, r: 1000 }, { p: 4, r: 7447 }],
      sc: { ts: { s: [{ i: 507396, s: [{ p: 0, i: 0 }] }, { i: 744701, s: [{ p: 4, i: 1 }] }] } },
    },
  });
  const res = side.cleanInvalidElementSkill(next, prev, byRace, selfSkillIds);
  assert(res.cleared === true, "契约兽下阵后元能技应被清除");
  assert(side.elementSkillOf(res.side, selfSkillIds) === null, "清除后仍有元能技");
  assert(side.selfElementSkillsOf(res.side, selfSkillIds).length === 1, "幻元技被误删");
});

await check("transformCasters：主精灵与独立契约/召唤进池、神使不进、格式保留 main 标记", () => {
  const s = side.normalizeSide({
    formation: {
      ps: [
        { p: 0, r: 1000, ar: 2, a: { p: 0, r: 2000 } },
        { p: 1, r: 1001, ar: 0, a: { p: 3, r: 2001 } },
        { p: 4, r: 1002, ar: 1, a: { p: 7, r: 2002 } },
        { p: 8, r: 1003 },
      ],
      sc: {},
    },
  });
  const casters = side.transformCasters(s);
  assert(JSON.stringify(casters.map((x) => [x.slot, x.main]))
    === JSON.stringify([[0, true], [1, true], [3, false], [4, true], [7, false], [8, true]]),
    "施放者池格号/主精灵标记不符：" + JSON.stringify(casters));
});

const failed = results.filter((r) => !r.ok);
for (const r of results) console.log((r.ok ? "通过" : "失败") + "  " + r.name + (r.ok ? "" : "：" + r.why));
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
