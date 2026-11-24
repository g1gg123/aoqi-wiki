// Phase 0 实时排位读阵 → PVP 模拟的自检（Node，不碰 DOM、不联网、不读官方资源）：
//   node web/js/live/p0.selftest.mjs
// 覆盖：实时对手 → 场景识别（排位赛/竞技场）、载入右阵时防御之力 bi 的透传（不覆盖已有值、
// 不改原始消息）、以及没有防御之力时保持原形状。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);
const data = await load("data.js");

const failures = [];
let passed = 0;
function check(name, ok, extra) {
  if (ok) { passed += 1; return; }
  failures.push(name + (extra === undefined ? "" : "：" + String(extra)));
}
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual));
const has = (name, value, key) => check(name, Boolean(value) && Object.prototype.hasOwnProperty.call(value, key),
  "缺少 " + key);

// ---------------------------------------------------------------- 场景识别
eq("排位赛消息 → 排位赛", data.sceneFor("paiwei", "精灵试用"), "排位赛");
eq("排位赛消息不沿用当前场景", data.sceneFor("paiwei", "传奇竞技场"), "排位赛");
eq("竞技场消息默认经典竞技场", data.sceneFor("arena", "精灵试用"), "经典竞技场");
eq("当前在传奇竞技场时沿用传奇", data.sceneFor("arena", "传奇竞技场"), "传奇竞技场");
eq("当前在排位赛时切回经典竞技场", data.sceneFor("arena", "排位赛"), "经典竞技场");
eq("其他命令不改场景", data.sceneFor("other", "精灵试用"), "");
eq("缺场景不改场景", data.sceneFor(null, "精灵试用"), "");

// ---------------------------------------------------------------- 载入右阵：防御之力透传
const MESSAGE = { uid: 101, name: "甲", cf: { ps: "-1#2061#0#0#0#0#0#0#0" }, cl: [{ i: 1 }] };
const DETAIL = {
  uid: 101, name: "甲", formation: { ps: [{ p: 1, r: 2061 }], sc: {} },
  names: { "2061": "乙" }, extra: { affix: 6, defense_buff: 25 },
};
const SIDE = data.liveSide(DETAIL, MESSAGE);
eq("排位守阵：bi 补进 pvp.message.defense_buff", SIDE.pvp.message.defense_buff, 25);
eq("原始消息没有被改动", MESSAGE.defense_buff, undefined);
eq("pvp.message 保留 uid/name/cf/cl", [SIDE.pvp.message.uid, SIDE.pvp.message.name,
  SIDE.pvp.message.cf, SIDE.pvp.message.cl], [101, "甲", MESSAGE.cf, MESSAGE.cl]);
eq("pvp.label 仍是实时对手", SIDE.pvp.label, { player: "甲", scene: "实时对手" });
eq("右阵加成来自 extra", SIDE.affix, 6);
eq("右阵不带 pvp.code", "code" in SIDE.pvp, false);
eq("右阵场景插件为空", [SIDE.scene_plugins_off, SIDE.scene_plugins_add], [[], []]);

const KEEP = { uid: 102, name: "乙", cf: { ps: "0#0#0#0#0#0#0#0#0" }, cl: [], bi: 24 };
const KEEP_SIDE = data.liveSide({ formation: { ps: [], sc: {} }, extra: { defense_buff: 25 } }, KEEP);
eq("消息里已有 bi 时不覆盖", KEEP_SIDE.pvp.message.bi, 24);
eq("消息里已有 bi 时不再补 defense_buff",
  Object.prototype.hasOwnProperty.call(KEEP_SIDE.pvp.message, "defense_buff"), false);

const EXISTING = { uid: 103, name: "丙", cf: { ps: "0#0#0#0#0#0#0#0#0" }, cl: [], defense_buff: 22 };
const EXISTING_SIDE = data.liveSide({ formation: { ps: [], sc: {} }, extra: { defense_buff: 25 } }, EXISTING);
eq("消息里已有 defense_buff 时不覆盖", EXISTING_SIDE.pvp.message.defense_buff, 22);

const NO_BUFF = data.liveSide({ formation: { ps: [], sc: {} }, extra: { affix: 0 } }, MESSAGE);
eq("竞技场（没有 defense_buff 键）保持原消息", NO_BUFF.pvp.message, MESSAGE);
eq("没有防御之力时不新增键", Object.prototype.hasOwnProperty.call(NO_BUFF.pvp.message, "defense_buff"), false);

const NULL_BUFF = data.liveSide({ formation: { ps: [], sc: {} }, extra: { defense_buff: null } }, MESSAGE);
eq("防御之力为 null（旧数据）时不补键", Object.prototype.hasOwnProperty.call(NULL_BUFF.pvp.message, "defense_buff"), false);

// ---------------------------------------------------------------- 结果
if (failures.length) {
  console.error("实时对手 PVP 入口自检失败 " + failures.length + " 项：");
  for (const item of failures) console.error(" - " + item);
  process.exit(1);
}
console.log("全部通过（通过 " + passed + "/" + passed + "）");
