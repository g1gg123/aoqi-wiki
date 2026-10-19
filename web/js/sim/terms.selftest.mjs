// 技能词条切分与说明的纯函数自检（Node，不连网络、不读真实资源）：
//   node web/js/sim/terms.selftest.mjs
// 退出码 0 = 全部通过；失败时打印每条失败原因并退出码 1。
import { missingDetail, splitTerms, termDetail } from "./terms.js";

const failures = [];
let passed = 0;
function check(name, ok, extra) {
  if (ok) { passed += 1; return; }
  failures.push(name + (extra === undefined ? "" : "：" + String(extra)));
}
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual));

// 后端 terms 表（键是技能里的写法）
const TERMS = {
  "连携储备": { text: "连携储备", base: "连携储备", arg: "", type: "通用", source: "词条",
    desc: "储备1次连携次数", refs: ["连携"] },
  "连携": { text: "连携", base: "连携", arg: "", type: "通用", source: "词条",
    desc: "与队友合力攻击", refs: [] },
  "死亡复生·50%": { text: "死亡复生·50%", base: "死亡复生", arg: "50%", type: "专属", source: "词条",
    desc: "首次阵亡时以50%生命复活", refs: [] },
  "生命补给·50%": { text: "生命补给·50%", base: "生命补给", arg: "50%", type: "状态说明",
    source: "状态", desc: "回合开始时恢复50%生命，精灵获得护盾", refs: [] },
  "集中·横向": { text: "集中·横向", base: "集中", arg: "横向", type: "通用", source: "词条",
    desc: "攻击时显示横向范围", refs: [] },
};
const MISSING = ["灵初被动"];

// ---------------------------------------------------------------- 空输入
eq("空字符串", splitTerms("", TERMS, MISSING), []);
eq("undefined 输入", splitTerms(undefined, TERMS, MISSING), []);
eq("null 输入", splitTerms(null, TERMS, MISSING), []);
eq("数字输入按文本处理", splitTerms(5, TERMS, MISSING), [{ kind: "text", text: "5" }]);
eq("没有词条表也不报错", splitTerms("[连携储备]", undefined, undefined),
  [{ kind: "term", text: "[连携储备]", written: "连携储备", known: false, listed: false }]);

// ---------------------------------------------------------------- 无词条
eq("纯文本只有一段 text", splitTerms("造成200%伤害，无词条", TERMS, MISSING),
  [{ kind: "text", text: "造成200%伤害，无词条" }]);

// ---------------------------------------------------------------- 多个词条
const MIXED = "获得[连携储备]；若目标已阵亡则触发[死亡复生·50%]。";
eq("多个词条按顺序切分", splitTerms(MIXED, TERMS, MISSING), [
  { kind: "text", text: "获得" },
  { kind: "term", text: "[连携储备]", written: "连携储备", known: true, listed: false },
  { kind: "text", text: "；若目标已阵亡则触发" },
  { kind: "term", text: "[死亡复生·50%]", written: "死亡复生·50%", known: true, listed: false },
  { kind: "text", text: "。" },
]);
check("片段拼回原文", splitTerms(MIXED, TERMS, MISSING).map((f) => f.text).join("") === MIXED);
eq("紧邻两个词条之间不插空片段", splitTerms("[连携][连携储备]", TERMS, MISSING).map((f) => f.kind),
  ["term", "term"]);

// ---------------------------------------------------------------- 未知词条
eq("未知词条 known=false 且在缺失列表里", splitTerms("拥有[灵初被动]效果", TERMS, MISSING)[1],
  { kind: "term", text: "[灵初被动]", written: "灵初被动", known: false, listed: true });
eq("未知且不在缺失列表里", splitTerms("[查无此条]", TERMS, [])[0],
  { kind: "term", text: "[查无此条]", written: "查无此条", known: false, listed: false });
check("已知与未知混合", splitTerms("[连携][查无此条]", TERMS, MISSING).map((f) => f.known)
  .join(",") === "true,false");

// ---------------------------------------------------------------- · 参数写法
eq("· 参数写法命中整条", splitTerms("[死亡复生·50%]", TERMS, MISSING)[0].known, true);
eq("· 参数写法保留写法", splitTerms("[死亡复生·50%]", TERMS, MISSING)[0].written, "死亡复生·50%");
eq("状态表兜底的写法也算已知", splitTerms("[生命补给·50%]", TERMS, MISSING)[0].known, true);

// ---------------------------------------------------------------- 嵌套方括号（按最内层切分）
eq("嵌套方括号按最内层切分", splitTerms("前[连携[储备]]后", TERMS, MISSING), [
  { kind: "text", text: "前[连携" },
  { kind: "term", text: "[储备]", written: "储备", known: false, listed: false },
  { kind: "text", text: "]后" },
]);
eq("只有左括号不切分", splitTerms("前[连携储备", TERMS, MISSING), [{ kind: "text", text: "前[连携储备" }]);
eq("空方括号不切分", splitTerms("前[]后", TERMS, MISSING), [{ kind: "text", text: "前[]后" }]);

// ---------------------------------------------------------------- termDetail
const detail = termDetail("连携储备", TERMS);
eq("说明框标题", detail.title, "连携储备");
eq("说明框标签", detail.typeLabel, "通用");
eq("说明框来源", detail.sourceLabel, "官方词条表");
eq("说明框正文", detail.desc, "储备1次连携次数");
eq("说明框引用", detail.refs, ["连携"]);
eq("状态来源标签", termDetail("生命补给·50%", TERMS).sourceLabel, "官方状态表");
eq("说明文字照抄后端", termDetail("集中·横向", TERMS).desc, "攻击时显示横向范围");
eq("未知写法返回 null", termDetail("查无此条", TERMS), null);
eq("空表返回 null", termDetail("连携储备", null), null);
eq("参数写法返回 null 之外的对象", typeof termDetail("死亡复生·50%", TERMS), "object");
check("refs 是副本（改动不写回表）", (() => {
  const one = termDetail("连携储备", TERMS);
  one.refs.push("污染");
  return TERMS["连携储备"].refs.length === 1;
})());


// ---------------------------------------------------------------- 同族与无单独说明的写法
eq("同族来源标签", termDetail("集中", { "集中": { text: "集中", source: "同族", type: "同族词条",
  desc: "x", refs: ["集中·横向"] } }).sourceLabel, "官方词条表（同族）");
const REFERRED = {
  "龙尊觉醒": { text: "龙尊觉醒", source: "词条", type: "通用", desc: "获得[龙尊权能]", refs: ["龙尊权能"] },
  "龙尊秩序": { text: "龙尊秩序", source: "词条", type: "专属", desc: "需要[龙尊权能]", refs: ["龙尊权能", "龙尊觉醒"] },
};
const ref = missingDetail("龙尊权能", REFERRED);
eq("无说明写法列出引用方", ref.refs, ["龙尊觉醒", "龙尊秩序"]);
check("无说明写法的正文带可点开的引用方", ref.desc.includes("[龙尊觉醒]") && ref.desc.includes("[龙尊秩序]"), ref.desc);
eq("无说明写法的标签", ref.typeLabel, "无单独说明");
eq("没有任何引用方返回 null", missingDetail("查无此条", REFERRED), null);
eq("已有说明的写法不走这里", missingDetail("龙尊觉醒", REFERRED), null);
eq("空表返回 null", missingDetail("龙尊权能", null), null);

// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);
