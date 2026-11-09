// 实时对手页纯函数的自检（Node，不碰 DOM、不联网、不读官方资源）：
//   node web/js/live/data.selftest.mjs
// 覆盖命令号中文名、场景名、phase 文案与提示、状态卡行、对手列表排序/自动选中、
// 阵型代码行、载入试用模拟器右阵、下载文件名、轮询间隔，以及复用的九宫格。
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
const has = (name, text, needle) => check(name, String(text).includes(needle), text);
const not = (name, text, needle) => check(name, !String(text).includes(needle), text);

// ---------------------------------------------------------------- 命令号与场景
eq("16_24_F 是竞技场对手阵容", data.cmdLabel("16_24_F"), "竞技场对手阵容");
eq("16_6_11 是排位匹配成功", data.cmdLabel("16_6_11"), "排位匹配成功");
eq("16_6_2 是排位守阵", data.cmdLabel("16_6_2"), "排位守阵");
eq("16_24_A 是竞技场主信息", data.cmdLabel("16_24_A"), "竞技场主信息");
eq("16_6_5 是排位赛信息", data.cmdLabel("16_6_5"), "排位赛信息");
eq("16_6_6 是排位对手信息", data.cmdLabel("16_6_6"), "排位对手信息");
eq("16_6_7 是排位我方信息", data.cmdLabel("16_6_7"), "排位我方信息");
eq("16_24_E 是竞技场补充信息", data.cmdLabel("16_24_E"), "竞技场补充信息");
eq("不认识的命令照实写编号", data.cmdLabel("16_24_Z"), "其他命令 16_24_Z");
eq("空命令写未知命令", data.cmdLabel(""), "未知命令");
eq("null 命令不变成文字", data.cmdLabel(null), "未知命令");
eq("场景 arena", data.modeLabel("arena"), "竞技场");
eq("场景 paiwei", data.modeLabel("paiwei"), "排位赛");
eq("场景 other", data.modeLabel("other"), "其他");
eq("未知场景照实写", data.modeLabel("duel"), "其他（duel）");
eq("缺场景写未知场景", data.modeLabel(undefined), "未知场景");

// ---------------------------------------------------------------- phase
const PHASES = { stopped: "未监听", starting: "正在开始", watching: "正在监听",
  error: "出错", unsupported: "本机不支持" };
for (const [phase, text] of Object.entries(PHASES)) {
  eq("phase " + phase + " → " + text, data.phaseText(phase), text);
}
eq("未知 phase 照实写", data.phaseText("paused"), "未知状态（paused）");
eq("缺 phase 写未知", data.phaseText(undefined), "未知");
eq("watching 算在听", data.isRunning({ phase: "watching" }), true);
eq("starting 算在听", data.isRunning({ phase: "starting" }), true);
eq("stopped 不算在听", data.isRunning({ phase: "stopped" }), false);
eq("空状态不算在听", data.isRunning(null), false);
// 口径文档 §5.1–§5.3：竞技场必须点「查看守阵」才有 16_24_F，排位是匹配成功推送；
// unsupported 只表示「非 Windows / 缺采集模块」，只读内存采集不需要管理员权限。
const UNSUPPORTED_HINT = data.phaseHint({ phase: "unsupported" });
has("unsupported 的提示写清系统要求", UNSUPPORTED_HINT, "仅 Windows");
has("unsupported 的提示写明不需要管理员权限", UNSUPPORTED_HINT, "不需要管理员权限");
not("unsupported 的提示不再要求用管理员身份启动", UNSUPPORTED_HINT, "请用管理员身份启动");
const WATCHING_HINT = data.phaseHint({ phase: "watching" });
has("watching 的提示说竞技场要点「查看守阵」", WATCHING_HINT, "查看守阵");
has("watching 的提示说排位匹配成功才出现", WATCHING_HINT, "匹配成功");
not("watching 的提示不再承诺打开就自动出现", WATCHING_HINT, "打开竞技场");
has("watching 的提示说明只算开始监听之后", WATCHING_HINT, "开始监听之后");
has("starting 的提示说明可能要等一会儿", data.phaseHint({ phase: "starting" }), "10–20 秒");
has("error 的提示带上后端原因", data.phaseHint({ phase: "error", error: "读不到窗口" }), "读不到窗口");
has("stopped 的提示让点开始监听", data.phaseHint({ phase: "stopped" }), "开始监听");
has("stopped 的提示也提「查看守阵」", data.phaseHint({ phase: "stopped" }), "查看守阵");

// ---------------------------------------------------------------- 状态卡
eq("字节 0", data.bytesText(0), "0 B");
eq("字节 2048 写成 KB", data.bytesText(2048), "2 KB");
eq("字节 3 MB 写成 MB", data.bytesText(3 * 1024 * 1024), "3 MB");
eq("字节缺字段写 —", data.bytesText(null), "—");
const stamp = 1792400000;
const date = new Date(stamp * 1000);
const pad = (n) => String(n).padStart(2, "0");
const stampText = pad(date.getMonth() + 1) + "-" + pad(date.getDate()) + " " + pad(date.getHours())
  + ":" + pad(date.getMinutes()) + ":" + pad(date.getSeconds());
eq("时间戳格式是 MM-DD HH:MM:SS", data.clockText(stamp), stampText);
check("时间戳带秒", /^\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(data.clockText(stamp)), data.clockText(stamp));
eq("缺时间写 —", data.clockText(null), "—");
eq("命令计数按次数排序", data.commandsText({ "16_6_11": 1, "16_24_F": 3 }),
  "竞技场对手阵容（16_24_F）×3、排位匹配成功（16_6_11）×1");
eq("没有命令计数写 —", data.commandsText({}), "—");
eq("非对象命令计数写 —", data.commandsText(null), "—");

const STATE = {
  running: true, phase: "watching", pid: 4242, title: "My奥奇传说Pro  Ver3.4.1",
  started_at: stamp, last_frame_at: stamp + 70,
  stats: { scans: 12, frames: 34, regions: 2, bytes: 2048, denied: 1 },
  commands: { "16_24_F": 3 }, snapshots: [], latest: null, notes: ["只读：没有发送上行包"], error: null,
};
const LINES = data.stateLines(STATE);
const lineOf = (label) => (LINES.find((line) => line.label === label) || {}).value;
eq("状态卡有 11 行", LINES.length, 11);
eq("状态卡：状态", lineOf("状态"), "正在监听");
eq("状态卡：进程", lineOf("进程"), "pid 4242");
eq("状态卡：窗口", lineOf("窗口"), "My奥奇传说Pro  Ver3.4.1");
eq("状态卡：开始监听", lineOf("开始监听"), stampText);
eq("状态卡：帧数", lineOf("帧数"), "34");
eq("状态卡：扫描次数", lineOf("扫描次数"), "12");
eq("状态卡：区域", lineOf("区域"), "2");
eq("状态卡：流量", lineOf("流量"), "2 KB");
eq("状态卡：读取被拒", lineOf("读取被拒"), "1");
has("状态卡：命令带中文名", lineOf("命令"), "竞技场对手阵容");
eq("状态卡：缺 pid 写 —", data.stateLines({ phase: "stopped" }).find((l) => l.label === "进程").value, "—");
eq("状态卡：空 stats 不写 null", data.stateLines({}).find((l) => l.label === "帧数").value, "—");

// ---------------------------------------------------------------- 对手列表
const SNAPS = [
  { key: "k1", cmd: "16_24_F", mode: "arena", uid: 101, name: "甲", found_at: stamp,
    power: 409707, formation: { ps: [{ p: 0, r: 6984 }, { p: 4, r: 6985 }], sc: {} }, names: {}, code: "AQ1LEGEND" },
  { key: "k2", cmd: "16_6_11", mode: "paiwei", uid: 102, name: "乙", found_at: stamp + 120,
    power: 500000, formation: { ps: [{ p: 0, r: 7577 }], sc: {} }, names: {}, code: "AQ2LEGEND" },
  { key: "k3", cmd: "16_24_F", mode: "arena", uid: null, name: "", found_at: 0,
    formation: null, names: {}, code: "" },
];
const ROWS = data.opponentRows({ snapshots: SNAPS, latest: "k2" });
eq("三条快照都出列表", ROWS.length, 3);
eq("新到在前：第一条是乙", ROWS[0].key, "k2");
eq("新到在前：第二条是甲", ROWS[1].key, "k1");
eq("没有时间的排最后", ROWS[2].key, "k3");
eq("列表行带命令中文名", ROWS[1].cmd_text, "竞技场对手阵容");
eq("列表行带场景中文名", ROWS[1].mode_text, "竞技场");
eq("列表行时间格式", ROWS[1].time_text, stampText);
eq("latest 标记在最新那条上", ROWS[0].latest, true);
eq("其它行不是 latest", ROWS[1].latest, false);
eq("行里数得出阵容只数", ROWS[1].count, 2);
eq("缺名字写空串（页面显示 —）", ROWS[2].name, "");
eq("缺时间写 —", ROWS[2].time_text, "—");
eq("空状态没有行", data.opponentRows(null).length, 0);

eq("没有选中时自动选 latest", data.autoKeyOf(ROWS, ""), "k2");
eq("选中还在列表里就不动", data.autoKeyOf(ROWS, "k1"), "");
eq("选中的已经不在列表里就回到最新", data.autoKeyOf(ROWS, "k9"), "k2");
eq("列表为空时不自动选", data.autoKeyOf([], ""), "");
eq("没有 latest 标记时选第一行", data.autoKeyOf(data.opponentRows({ snapshots: SNAPS }), ""), "k2");

// ---------------------------------------------------------------- 阵型代码
const DETAIL = { uid: 101, name: "甲", code: "AQrawLEGEND", base_applied: false,
  formation: { ps: [{ p: 0, r: 6984 }], sc: {} }, names: { "6984": "雷" }, extra: { affix: 6, hero_skill: 306362 },
  speed: 1200, power: 409707, pets: [] };
const RAW_ONLY = data.codeRows(DETAIL, null);
eq("没有配置时只有原样代码", RAW_ONLY.length, 1);
eq("原样代码的标签", RAW_ONLY[0].label, "记录原样代码");
eq("原样代码的值", RAW_ONLY[0].code, "AQrawLEGEND");
has("原样代码提示可能含皮肤", RAW_ONLY[0].note, "皮肤");
const BASED = data.codeRows(DETAIL, { code_base: "AQbaseLEGEND", base_applied: true });
eq("配置回来后有两条代码", BASED.length, 2);
eq("第二条是本体代码", BASED[1].code, "AQbaseLEGEND");
has("本体代码推荐导入", BASED[1].note, "推荐导入");
eq("本体代码与原文相同时标注", data.codeRows(DETAIL, { code_base: "AQrawLEGEND" })[1].note,
  "与记录原样代码相同");
eq("base_applied 为真时原样代码已换算", data.codeRows({ code: "AQ1LEGEND", base_applied: true }, null)[0].note,
  "已按官方资源换算成本体编号");
eq("没有代码就不出行", data.codeRows({ code: "" }, null).length, 0);
eq("没有详情也不出行", data.codeRows(null, { code_base: "AQLEGEND" }).length, 1);

// ---------------------------------------------------------------- 载入试用模拟器敌方
const MESSAGE = { uid: 101, name: "甲", cf: { ps: [{ p: 0, r: 6984 }] }, cl: [{ i: 1 }] };
const SIDE = data.liveSide(DETAIL, MESSAGE);
eq("右阵阵型来自详情", SIDE.formation, DETAIL.formation);
eq("右阵加成来自 extra", SIDE.affix, 6);
eq("右阵是 PVP 侧", Boolean(SIDE.pvp), true);
eq("pvp.message 原样放原始消息", SIDE.pvp.message, MESSAGE);
eq("pvp.names 来自详情", SIDE.pvp.names, DETAIL.names);
eq("pvp.label 玩家名", SIDE.pvp.label.player, "甲");
eq("pvp.label 场景写实时对手", SIDE.pvp.label.scene, "实时对手");
eq("pvp 带 uid", SIDE.pvp.uid, 101);
eq("右阵不带 pvp.code（不从代码解）", "code" in SIDE.pvp, false);
eq("右阵 extras 为空对象", SIDE.extras, {});
eq("右阵场景插件为空", [SIDE.scene_plugins_off, SIDE.scene_plugins_add], [[], []]);
const NO_EXTRA = data.liveSide({ formation: { ps: [], sc: {} } }, null);
eq("没有加成时 affix 是 0", NO_EXTRA.affix, 0);
eq("没有消息时 message 是空对象（不是 null）", NO_EXTRA.pvp.message, {});
eq("没有名字时 label.player 是空串", NO_EXTRA.pvp.label.player, "");

// ---------------------------------------------------------------- 下载文件名与轮询
const FILE = data.downloadName({ mode: "arena", name: "甲 玩家", found_at: stamp, key: "k1" });
check("下载名以 live- 开头", FILE.startsWith("live-arena-"), FILE);
has("下载名带时间戳片段", FILE, data.clockText(stamp).slice(0, 5).replace("-", ""));
not("下载名里没有空格", FILE, " ");
check("下载名以 .json 结尾", FILE.endsWith(".json"), FILE);
eq("缺字段的下载名也安全", data.downloadName(null), "live-other-opponent-unknown.json");

eq("在听时 1 秒轮询", data.pollDelay({ phase: "watching" }), 1000);
eq("启动中 1 秒轮询", data.pollDelay({ phase: "starting" }), 1000);
eq("未监听时放慢", data.pollDelay({ phase: "stopped" }), 3000);
eq("出错时放慢", data.pollDelay({ phase: "error" }), 3000);
eq("还没拿到状态时 2 秒", data.pollDelay(null), 2000);

// ---------------------------------------------------------------- 复用的九宫格
const CELLS = data.boardCells({ ps: [{ p: 0, r: 6984, a: { p: 8, r: 6990 }, ar: 2 }] }, { "6984": "雷", "6990": "契约" });
eq("九宫格九个格", CELLS.length, 9);
eq("敌方视角第一列在最左（0 号格在最前）", CELLS[0].slot, 0);
eq("0 号格有精灵名", CELLS[0].name, "雷");
eq("同格附属也带名字", CELLS[0].companion.name, "契约");
eq("空格标空", CELLS[1].empty, true);
eq("铺满加成档位的本地表可用", data.configLines(DETAIL.extra, null, null)[0].label, "阵型加成");

// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);
