// 排行榜守阵页面纯函数自检（Node）：node web/js/arena/data.selftest.mjs
// 断言的是页面依赖的行为（棋盘、覆盖率、榜单行、载入模拟器敌方），不测 DOM。
import {
  DISPLAY_SLOTS, arenaSide, boardCells, collectTime, coverageShort, coverageText, downloadName,
  extraLines, formatTime, nameOf, pvpLabel, rankRows, roleOf, sourceOptions,
} from "./data.js";

let passed = 0;
const failures = [];
function check(name, ok, extra) {
  if (ok) { passed++; return; }
  failures.push(name + (extra === undefined ? "" : "：" + String(extra)));
}
function eq(name, actual, expected) {
  check(name, JSON.stringify(actual) === JSON.stringify(expected), "实际 " + JSON.stringify(actual));
}

const names = { "6982": "[灵初]甲", "7577": "[灵初]乙" };
const formation = {
  ps: [{ p: 0, r: 6982, ar: 2, a: { p: 0, r: 7577 } }, { p: 8, r: 7577 }, { p: 4, r: 9002 }],
  sc: { h: { i: 306362 } },
};

// ---- 棋盘
const cells = boardCells(formation, names);
eq("棋盘 9 格", cells.length, 9);
eq("棋盘显示顺序（第 1 纵列在最左）", DISPLAY_SLOTS, [0, 3, 6, 1, 4, 7, 2, 5, 8]);
eq("0 号格名字", cells[0].name, "[灵初]甲");
eq("0 号格同格附属", cells[0].companion, { race: 7577, name: "[灵初]乙" });
check("0 号格不是空", cells[0].empty === false);
eq("8 号格名字", cells[8].name, "[灵初]乙");
check("8 号格没有同格附属", cells[8].companion === null);
check("空格 empty", cells[1].empty === true);
eq("名字表缺失时退回 raceId", nameOf({}, 123), "123");

// ---- 覆盖率
eq("完整覆盖率文案", coverageText({ top: 3, got: 3, missing: [] }), "已抓 3/3，完整");
check("缺名次文案", coverageText({ top: 5, got: 2, missing: [2, 4] }).includes("缺名次 2、4"));
eq("覆盖率简写", coverageShort({ top: 50, got: 14 }), "14/50");
eq("无覆盖率", coverageText(null), "");

// ---- 榜单行
const task = {
  ranks: [
    { rank: 1, username: "u1", nick_name: "昵称1", ever_max_zdl: 500000 },
    { rank: 2, username: "u2", nick_name: "", ever_max_zdl: 400000 },
    { rank: 3, username: "u3", ever_max_zdl: 300000 },
  ],
  defends: [
    { uid: 101, name: "u1", rank: 1, rank_source: "rank_list", power: 12 },
    { uid: 103, name: "u3", rank: 3, power: 13 },
    { uid: 109, name: "u9", rank: 7, power: 14 },           // 榜单没抓到：按守阵 rank 列出
    { uid: 105, name: "u5", rank: null, power: 15 },        // 没名次：排最后
  ],
  coverage: { top: 3, got: 2, missing: [2], rank_linked: 1 },
};
const rows = rankRows(task);
eq("榜单行数", rows.length, 5);
eq("第 1 行有名次与守阵", [rows[0].rank, rows[0].display, Boolean(rows[0].defend)], [1, "昵称1", true]);
check("第 2 行缺守阵", rows[1].missing === true && rows[1].defend === null);
eq("第 3 行长名次守阵", [rows[2].rank, rows[2].display, Boolean(rows[2].defend)], [3, "u3", true]);
check("榜单没抓到的守阵也列出", rows[3].rank === 7 && rows[3].display === "u9");
check("守阵行按名次排在最后", rows[4].rank === null && rows[4].display === "u5");
check("没有榜单时按守阵 rank 列出", rankRows({ ranks: [], defends: [{ name: "a", rank: 2 }] })
  .map((row) => row.rank).join(",") === "2");
check("没名次的守阵按名字回榜单", Boolean(rankRows({ ranks: [{ rank: 1, username: "z" }],
  defends: [{ name: "z", rank: null }] })[0].defend));

// ---- 详情摘要
eq("同格附属身份", roleOf({ companion_to: 0 }), "同格附属");
eq("契约精灵身份", roleOf({ companion_to: null, contract: true }), "契约精灵");
eq("主精灵身份", roleOf({ companion_to: null, contract: false }), "主精灵");
eq("技能行只显示技能号", extraLines({ affix: 6, hero_skill: 306362, psychic_skill: 806250,
  element_skill_id: 507396, tsd: "507396&12:0$" }),
  [["阵型加成", "6 档"], ["英雄技", "306362"], ["通灵技", "806250"], ["元素技", "507396"]]);
eq("没有技能号", extraLines({}), []);
eq("元能技兜底", extraLines({ tsd: "507396&12:0$" }), [["元能技", "507396&12:0$"]]);

// ---- 时间与数据源
eq("采集时间取最新", collectTime([{ mtime: 100 }, { mtime: 200 }]), 200);
check("时间格式", /^\d{4}-\d{2}-\d{2} \d{2}:\d{2}$/.test(formatTime(1792290500)), formatTime(1792290500));
eq("空时间", formatTime(0), "—");
const options = sourceOptions([
  { name: "capture/a-rank-data.json", stats: { defends: 5 } },
  { name: "capture/mem-merged.json", stats: { defends: 3 } },
]);
eq("数据源首项是合并全部", options[0].label, "合并全部（2 个文件，8 条守阵）");
eq("数据源显示短文件名", options[1].label, "a-rank-data.json（5 条）");

// ---- 右阵来源
check("排行榜来源文案", pvpLabel({ arena: { task: "classic-zone1", name: "甲" },
  label: { task: "经典·战区1（希望）", rank: 1, player: "甲" } })
  === "排行榜：经典·战区1（希望） 第 1 名 甲");
check("抓包来源文案", pvpLabel({ pcap: "a.pcapng", uid: 77 }).includes("对手 UID 77"));
eq("没有来源", pvpLabel(null), "");

// ---- 载入模拟器敌方
const detail = {
  formation: { ps: [{ p: 0, r: 6982 }], sc: {} },
  names: { "6982": "[灵初]甲" },
  extra: { affix: 6, hero_skill: 306362 },
  rank: 1, uid: 77, name: "甲", file: "capture/a-rank-data.json",
};
const defTask = { key: "classic-zone1", name: "经典·战区1（希望）", scene: "经典竞技场" };
const side = arenaSide(detail, defTask);
eq("右阵阵型", side.formation, detail.formation);
eq("右阵加成", side.affix, 6);
eq("右阵来源任务", side.pvp.arena, { task: "classic-zone1", uid: 77, name: "甲",
  file: "capture/a-rank-data.json" });
eq("右阵名字表", side.pvp.names, detail.names);
eq("右阵标签", [side.pvp.label.player, side.pvp.label.rank, side.pvp.label.task],
  ["甲", 1, "经典·战区1（希望）"]);
eq("下载文件名", downloadName(defTask, detail), "arena-classic-zone1-rank1-甲.json");
eq("无名次下载文件名", downloadName(defTask, { rank: null, name: "乙" }), "arena-classic-zone1-unranked-乙.json");

const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);
