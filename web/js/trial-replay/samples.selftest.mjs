// 试用回放样本表纯函数自检：node web/js/trial-replay/samples.selftest.mjs
import { filterSamples, pageOf, exportQuery, sampleRow } from "./samples.js";

let failed = 0;
const eq = (a, b, msg) => { if (JSON.stringify(a) !== JSON.stringify(b)) { failed++; console.error("失败：" + msg, a, b); } };

const S = [
  { battle_dir: "01-a", actor: "0:1", target: "1:3", skill_id: 1, actual: 10, predicted: 10, skip: null, critical: true, block: false },
  { battle_dir: "01-a", actor: "0:1", target: "1:3", skill_id: 2, actual: 9, predicted: 10, skip: null, critical: false, block: false },
  { battle_dir: "01-a", actor: "1:3", target: "0:1", skill_id: 1, actual: 3, predicted: null, skip: "缺少面板", critical: false, block: true },
];
eq(filterSamples(S, { result: "match" }).length, 1, "一致");
eq(filterSamples(S, { result: "mismatch" }).length, 1, "不一致");
eq(filterSamples(S, { result: "skip" }).length, 1, "跳过");
eq(filterSamples(S, { block: "1" }).length, 1, "格挡");
eq(filterSamples(S, { actor: "0:1", skill: "2" }).length, 1, "攻方 + 技能");
eq(filterSamples(S, {}).length, 3, "空筛选");
const many = Array.from({ length: 4500 }, (_, i) => i);
eq(pageOf(many, 3).rows.length, 500, "末页条数");
eq(pageOf(many, 99).page, 3, "越界夹回");
eq(pageOf([], 1).pages, 1, "空表一页");
eq(exportQuery("研究1", "csv", { actor: "0:1", skill: "" }),
   "/api/trial-replay/samples?study=" + encodeURIComponent("研究1") + "&format=csv&actor=0%3A1", "导出地址");
eq(sampleRow(S[1])[16], "0.9000", "比值");
eq(sampleRow(S[2])[16], "", "无预测时比值为空");

if (failed) { console.error("自检失败 " + failed + " 项"); process.exit(1); }
console.log("试用回放样本表自检通过");
