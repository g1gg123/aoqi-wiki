// 排行榜守阵页面纯函数自检（Node）：node web/js/arena/data.selftest.mjs
// 断言的是页面依赖的行为（棋盘、覆盖率、榜单行、载入模拟器敌方），不测 DOM。
import {
  DISPLAY_SLOTS, affixLabel, arenaSide, boardCells, buffCell, buffDistribution, collectTime, configLines, coverageShort, coverageText,
  defenseBuffLabel, downloadName, equipmentRows, extraLines, formatTime, jobRequest, jobStateText, jobSummary,
  filterByBuff, hasBuffColumn, nameOf, nameWithBase, panelRows, percentText, pvpLabel, rankRows, ratio, roleOf, skillLabel, skillRows,
  skinText, sortStats, sourceOptions, taskCountsText, unknownText,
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
check("名次守阵按名字回榜单", Boolean(rankRows({ ranks: [{ rank: 1, username: "z" }],
  defends: [{ name: "z", rank: null }] })[0].defend));

// ---- 抓取任务
eq("已结束带退出码", jobStateText({ state: "已结束", finished: 1, exit_code: 0 }), "已结束（退出码 0）");
eq("失败带退出码", jobStateText({ state: "失败", finished: 1, exit_code: 2 }), "失败（退出码 2）");
eq("运行中不带退出码", jobStateText({ state: "运行中", finished: null, exit_code: null }), "运行中");
eq("等待提权", jobStateText({ state: "等待提权" }), "等待提权");
eq("没有任务时空串", jobStateText(null), "");

eq("表单：单个任务", jobRequest({ kind: "task", task: "legend-zone2", ranks: " 1-5, 8 ", top: "30" }),
  { kind: "task", task: "legend-zone2", ranks: "1-5,8", top: 30 });
eq("表单：名次留空不带字段", jobRequest({ kind: "task", task: "paiwei", ranks: "", top: "" }),
  { kind: "task", task: "paiwei" });
eq("表单：全量只扫", jobRequest({ kind: "sweep_all", only: "classic" }), { kind: "sweep_all", only: "classic" });
eq("表单：全量不带只扫", jobRequest({ kind: "sweep_all", only: "" }), { kind: "sweep_all" });
eq("表单：试点不接受名次", jobRequest({ kind: "pilot", ranks: "1", top: "5" }), { kind: "pilot" });
check("表单：没选种类报错", Boolean(jobRequest({}).error));
check("表单：单个任务没选任务报错", Boolean(jobRequest({ kind: "task" }).error));
check("表单：名次非法报错", Boolean(jobRequest({ kind: "task", task: "paiwei", ranks: "1;a" }).error));
check("表单：前 N 名超范围报错", Boolean(jobRequest({ kind: "task", task: "paiwei", top: "101" }).error));

eq("摘要：已结束", jobSummary({ job_id: "20261018-113000", kind: "sweep_all", state: "已结束",
  finished: 1, exit_code: 0, started: 1792290500, args: { kind: "sweep_all", only: "legend" } },
  { sweep_all: "全量" }), "20261018-113000　全量　已结束（退出码 0）　只扫 legend　开始 " + formatTime(1792290500));
eq("摘要：单个任务", jobSummary({ job_id: "x", kind: "task", state: "运行中",
  args: { task: "paiwei" } }, { task: "单个任务" }), "x　单个任务　运行中　paiwei");
eq("摘要：没有任务", jobSummary(null, {}), "");

// ---- 出场统计
eq("出场率 12.3%", percentText(0.12345), "12.3%");
eq("出场率 100%", percentText(1), "100.0%");
eq("出场率 0", percentText(0), "0.0%");
eq("出场率缺失", percentText(null), "—");
eq("出场率非数字", percentText("甲"), "—");

const statRows = [
  { key: 2, name: "乙", count: 1, rate: 0.5 },
  { key: 1, name: "甲", count: 3, rate: 1 },
  { key: 3, name: "丙", count: 3, rate: 0.25 },
];
eq("按次数降序（同数按 raceId 升序）", sortStats(statRows, "count", true).map((row) => row.key), [1, 3, 2]);
eq("按次数升序", sortStats(statRows, "count", false).map((row) => row.key), [2, 1, 3]);
eq("按出场率降序", sortStats(statRows, "rate", true).map((row) => row.key), [1, 2, 3]);
eq("按名称升序", sortStats(statRows, "name", false).map((row) => row.name), ["丙", "乙", "甲"]);
eq("排序不改原数组", statRows.map((row) => row.key), [2, 1, 3]);

eq("外观文案", skinText([{ race_id: 7433, name: "皮肤甲", count: 3 },
  { race_id: 6984, name: "本体", count: 1 }]), "皮肤甲#7433×3、本体#6984×1");
eq("没有外观", skinText([]), "");
eq("外观缺名字退回 raceId", skinText([{ race_id: 7433, name: null, count: 2 }]), "7433×2");

eq("各任务文案（0 的不列）", taskCountsText({ "classic-zone1": 3, paiwei: 1, "legend-zone2": 0 },
  { "classic-zone1": "经典·战区1", paiwei: "排位赛·传说榜" }), "经典·战区1:3 排位赛·传说榜:1");
eq("没有各任务数据", taskCountsText({}, {}), "");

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

// ---- 官方配置（/api/arena/defend-config 的纯函数）
const localAffixes = ["无加成", "超物攻 +5%", "超魔攻 +5%", "双防 +10%", "暴击率 +15%", "防暴率 +20%",
  "命中率 +20%、抵抗之力 +20", "闪避率 +20%、强化之力 +50", "破击率 +20%", "格挡率 +20%"];
eq("官方阵型加成文字", affixLabel({ affix: 6 }, { affix: { id: 6, desc: "命中率+20%，抵抗之力+20" } }, localAffixes),
  "命中率+20%，抵抗之力+20（第 6 档）");
eq("没有官方文字时用本地表", affixLabel({ affix: 6 }, { affix: { id: 6, desc: null } }, localAffixes),
  "命中率 +20%、抵抗之力 +20（第 6 档，本地表）");
eq("既没有官方表也没有本地表", affixLabel({ affix: 3 }, { affix: { id: 3, desc: null } }, []), "3 档");
eq("0 档是无加成", affixLabel({ affix: 0 }, { affix: { id: 0, desc: "无加成" } }, localAffixes), "无加成");
eq("没有配置时按 extra 的档位", affixLabel({ affix: 2 }, null, localAffixes), "超魔攻 +5%（第 2 档，本地表）");

eq("技能名称与编号", skillLabel({ id: 307605, name: "王血不朽" }, null), "王血不朽（307605）");
eq("技能没有名称", skillLabel({ id: 307605, name: null }, null), "307605");

eq("比例 0.49", ratio(0.49), "49%");
eq("比例 2.18", ratio(2.18), "218%");
eq("比例 0.4", ratio(0.4), "40%");
eq("比例 1.955", ratio(1.955), "195.5%");
eq("比例缺失", ratio(null), "未知");

eq("皮肤名与本体名", nameWithBase({ name: "皮肤名", base_name: "本体名", is_skin: true }), "皮肤名 ｜ 本体：本体名");
eq("本体自己只显示一次", nameWithBase({ name: "本体名", base_name: "本体名", is_skin: false }), "本体名");
eq("本体名未知", nameWithBase({ name: "皮肤名", base_name: null, is_skin: true }), "皮肤名（本体未知）");

const panel = { 生命: 1234567, 速度: 1563, 超物攻: 100, 超魔攻: 200, 超物防: 300, 超魔防: 400,
  暴击率: 0.49, 防暴率: 0.38, 命中率: 2.58, 闪避率: 0.72, 破击率: 1.96, 格挡率: 0.38,
  强化之力: 120, 抵抗之力: 90, 起始气势: 50 };
const panelText = panelRows(panel);
eq("面板行数", panelText.length, 15);
eq("生命用千分位", panelText[0], ["生命", "1,234,567"]);
eq("暴击率是百分数", panelText[6], ["暴击率", "49%"]);
eq("强化之力是整数", panelText[12], ["强化之力", "120"]);
eq("起始气势原样", panelText[14], ["起始气势", "50"]);
eq("没有面板时不给行", panelRows(null), []);

const equipment = {
  stargod: [{ name: "诛敌不息", level: 8, effect: "增伤 12%" }, { name: "神圣守护", level: 6, effect: "减伤 18%" }],
  astrolabe: [{ name: "星迹·核心", base: true, twinkled: false },
    { name: "闪耀星灵甲", base: false, twinkled: true, effect: "效果甲" },
    { name: "星灵乙", base: false, twinkled: false, effect: "" }],
  badge: [{ name: "专属魂", level: 7, kind: "专属", exclusive_active: false },
    { name: "通用魂", level: 6, kind: "通用", exclusive_active: null }],
  sacred: { id: 1107, name: "圣兽", star_level: 8, stage_level: 7, effect: "神觉效果" },
};
const eqRows = equipmentRows(equipment);
eq("养成行数", eqRows.length, 4);
eq("星神名称与等级", [eqRows[0][0], eqRows[0][1]], ["星神", "诛敌不息 Lv8、神圣守护 Lv6"]);
eq("星神悬停是效果换行拼接", eqRows[0][2], "增伤 12%\n减伤 18%");
eq("星轮过滤基座且标注闪耀", eqRows[1][1], "闪耀星灵甲（闪耀）、星灵乙");
eq("元魂未激活标注", eqRows[2][1], "专属魂 Lv7（未激活）、通用魂 Lv6");
eq("源兽神觉文字", eqRows[3][1], "圣兽 星级 8 / 阶级 7");
eq("没装备的四项", equipmentRows({ stargod: [], astrolabe: [], badge: [], sacred: null })
  .map((row) => row[1]), ["未装备", "未装备", "未装备", "无"]);
eq("源兽名称未知", equipmentRows({ sacred: { id: 1107, name: null } })[3][1], "编号 1107（名称未知）");

const skillData = { normal: { id: 1, name: "普通攻击", desc: "说明<br>一" },
  super: { id: 2, name: null, desc: "" }, legend: { id: 3, name: "天命技", text: "天命说明" },
  extras: [{ id: 4, name: "通灵技名", desc: "通灵说明", kind: "通灵技" }] };
const sRows = skillRows(skillData);
eq("技能行数", sRows.length, 4);
eq("普攻去掉标签", sRows[0], ["普攻", "普通攻击（1）", "说明一"]);
eq("超杀没有名称", sRows[1], ["超杀", "2", ""]);
eq("天命取 text", sRows[2], ["天命", "天命技（3）", "天命说明"]);
eq("专属技能按 kind 起头", sRows[3], ["通灵技", "通灵技名（4）", "通灵说明"]);
eq("没有技能时写未知", skillRows(null), [["技能", "未知", ""]]);

const config = {
  affix: { id: 6, desc: "命中率+20%，抵抗之力+20" },
  hero_skill: { id: 307605, name: "王血不朽", desc: "英雄技说明<br>" },
  psychic_skill: { id: 807566, name: "不灭神火归", desc: "通灵说明" },
  transform_skills: [
    { id: 507396, name: "灵初元素极转换技", desc: "元素技<BR>说明", type: 0, type_name: "元素技",
      targets: [{ instance_id: 1818, slot: 0, name: "问道无生·极", base_name: "极", index: 0, attribute: null }] },
    { id: 507560, name: "幻元技名", desc: "", type: 2, type_name: "幻元技",
      targets: [{ instance_id: 1813, slot: 4, name: "皮肤名", base_name: "本体名", index: 1, attribute: "神火" }] },
  ],
};
const lines = configLines({ affix: 6, hero_skill: 307605, psychic_skill: 807566 }, config, localAffixes);
eq("布阵信息行数", lines.length, 5);
eq("阵型加成行", lines[0], { label: "阵型加成", value: "命中率+20%，抵抗之力+20（第 6 档）", title: "" });
eq("英雄技行", [lines[1].label, lines[1].value, lines[1].title], ["英雄技", "王血不朽（307605）", "英雄技说明"]);
eq("通灵技行", [lines[2].label, lines[2].value, lines[2].title], ["通灵技", "不灭神火归（807566）", "通灵说明"]);
eq("元素技带目标格与本体名", lines[3].value, "灵初元素极转换技（507396） → 第 1 格 问道无生·极（极）");
eq("元素技说明去标签", lines[3].title, "元素技说明");
eq("幻元技带选属性", lines[4].value, "幻元技名（507560） → 第 5 格 皮肤名（本体名）　选：神火");
eq("没有配置时退回编号", configLines({ affix: 6, hero_skill: 307605 }, null, localAffixes)
  .map((line) => line.label + "=" + line.value), ["阵型加成=6 档", "英雄技=307605"]);
eq("元能技目标不在守阵里", configLines({}, { affix: { id: 0, desc: null }, transform_skills: [
  { id: 9, name: null, desc: "", type: null, type_name: "元能技（类型未知）",
    targets: [{ instance_id: 9, slot: null, name: null, base_name: null }] }] }, localAffixes)[1].value,
  "9 → 实例 9（不在守阵里）");

eq("加成档位缺失不显示 null", affixLabel({}, { affix: { id: null, desc: null } }, localAffixes),
  "未知（守阵记录没有加成档位）");
eq("元素技没选目标", configLines({}, { affix: { id: 6, desc: "x" }, transform_skills: [
  { id: 507616, name: "王瑞元素技", desc: "", type: 0, type_name: "元素技", targets: [] }] }, localAffixes)[1].value,
  "王瑞元素技（507616）（守阵里没有选目标）");
eq("专属元魂没有等级不写 Lv?", equipmentRows({ stargod: [], astrolabe: [], sacred: null,
  badge: [{ name: "专属魂", level: null, kind: "专属", exclusive_active: true }] })[2][1], "专属魂");

// ---- 防御之力（排位守阵；竞技场的 extra 没有这个键）
eq("防御之力：竞技场没有这个键", defenseBuffLabel({ affix: 6 }, null), null);
eq("防御之力：官方表命中", defenseBuffLabel({ defense_buff: 25 },
  { defense_buff: { id: 25, name: "多职协同", desc: "官方说明" } }), "多职协同（25）");
eq("防御之力：没有官方表只显示编号", defenseBuffLabel({ defense_buff: 25 }, null), "25 号");
eq("防御之力：官方表没有名称只显示编号", defenseBuffLabel({ defense_buff: 22 },
  { defense_buff: { id: 22, name: "", desc: null } }), "22 号");
eq("防御之力：旧数据未记录", defenseBuffLabel({ defense_buff: null },
  { defense_buff: { id: null, name: null, desc: null } }), "未记录（旧数据）");
eq("技能行带防御之力", extraLines({ affix: 6, defense_buff: 25 }),
  [["阵型加成", "6 档"], ["防御之力", "25 号"]]);
check("技能行没有这个键时不追加", extraLines({ affix: 6 }).every(([label]) => label !== "防御之力"));
const buffConfig = { affix: { id: 6, desc: "命中率+20%" },
  defense_buff: { id: 25, name: "多职协同", desc: "进入战斗时，若己阵使用了4种基础职业<br>的精灵…" },
  transform_skills: [] };
eq("布阵信息：防御之力紧跟阵型加成", configLines({ affix: 6, defense_buff: 25 }, buffConfig, localAffixes),
  [{ label: "阵型加成", value: "命中率+20%（第 6 档）", title: "" },
    { label: "防御之力", value: "多职协同（25）", title: "进入战斗时，若己阵使用了4种基础职业的精灵…" }]);
check("布阵信息：没有这个键时不加防御之力行",
  configLines({ affix: 6 }, { affix: { id: 6, desc: "x" }, transform_skills: [] }, localAffixes)
    .every((line) => line.label !== "防御之力"));
eq("布阵信息（无官方配置）带防御之力", configLines({ affix: 6, defense_buff: 22 }, null, localAffixes)
  .map((line) => line.label + "=" + line.value), ["阵型加成=6 档", "防御之力=22 号"]);

// 榜单「防御之力」列（排位守阵摘要带 buff_id；竞技场没有这个键）
const qcTask = {
  ranks: [{ rank: 1, username: "甲" }, { rank: 2, username: "乙" }, { rank: 3, username: "丙" },
    { rank: 4, username: "丁" }, { rank: 5, username: "戊" }],
  defends: [{ uid: 1, name: "甲", rank: 1, buff_id: 25 }, { uid: 2, name: "乙", rank: 2, buff_id: 22 },
    { uid: 3, name: "丙", rank: 3, buff_id: 25 }, { uid: 4, name: "丁", rank: 4, buff_id: null }],
};
const qcRows = rankRows(qcTask);
const qcTable = { "25": { id: 25, name: "多职协同", desc: "<font>进入战斗时</font>" } };
check("防御之力列：排位任务显示", hasBuffColumn(qcTask));
check("防御之力列：竞技场不显示", !hasBuffColumn({ defends: [{ uid: 1, name: "甲", rank: 1 }] }));
eq("榜单行带 buff_id", qcRows.map((row) => row.buff_id), [25, 22, 25, null, undefined]);
eq("单元格：官方表命中", buffCell(qcRows[0], qcTable), { text: "多职协同（25）", title: "进入战斗时" });
eq("单元格：表里没有该 id", buffCell(qcRows[1], qcTable).text, "22 号");
eq("单元格：表没加载只显示编号", buffCell(qcRows[1], null), { text: "22 号", title: "" });
eq("单元格：旧数据未记录", buffCell(qcRows[3], qcTable).text, "未记录");
eq("单元格：缺守阵", buffCell(qcRows[4], qcTable).text, "—");
eq("分布：次数降序，未记录排最后", buffDistribution(qcRows, qcTable).map((item) => item.label + "×" + item.count),
  ["多职协同（25）×2", "22 号×1", "未记录×1"]);
eq("筛选：按 id", filterByBuff(qcRows, "25").map((row) => row.rank), [1, 3]);
eq("筛选：未记录", filterByBuff(qcRows, "none").map((row) => row.rank), [4]);
eq("筛选：空 key 不筛", filterByBuff(qcRows, "").length, 5);

eq("未知字段文案", unknownText({ affix: "表不可用", panel: "编码不完整" }), ["affix：表不可用", "panel：编码不完整"]);
eq("没有未知字段时代码不显示", unknownText(null), []);

// ---- Air奥奇传说 抓取选项透传
eq("表单：带客户端与 Air 选项",
  jobRequest({ kind: "sweep_all", only: "paiwei", title: " Air奥奇传说 ", foreground: true, assume_lobby: true }),
  { kind: "sweep_all", only: "paiwei", title: "Air奥奇传说", foreground: true, assume_lobby: true });
eq("表单：空客户端与未勾选不写字段",
  jobRequest({ kind: "pilot", title: "   ", foreground: false, assume_lobby: false }),
  { kind: "pilot" });
check("表单：窗口标题含控制字符报错", Boolean(jobRequest({ kind: "pilot", title: "Air\nBad" }).error));

const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);
