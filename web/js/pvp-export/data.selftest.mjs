// PVP 基准导出页纯函数自检（Node，不联网、不读真实数据）：node web/js/pvp-export/data.selftest.mjs
// 只断言纯函数与文案；页面接线由 pages.selftest.mjs 用 DOM 桩跑真实模块。退出码 0 = 全部通过。
import {
  FALLBACK_NOTICES, READY_FILTERS, SCENE_FILTERS, SCENE_LABELS, SCENE_OPTIONS, SCENE_PATCH_OPTIONS,
  MISSING_LABELS, SOURCE_LABELS, WINNER_PATCH_OPTIONS, actionKindText, actionRows, activityText,
  attackerRows, battleSummaryRows, captureCandidateText, clockText, defenseBuffText, defenderRows,
  eventLines, formatTime, importRequest, importSummaryText, liveRequest, liveStateRows,
  missingBadges, missingText, patchRequest, pollDelay, readLabel, recordRows, recordsQuery,
  sceneLabel, sceneSourceText, sourceLabel, statsRows, syncRequest, syncSummaryText, unitRows,
  viewerLiveHint, watchRequest, watchStateRows, winnerText,
} from "./data.js";

const failures = [];
let passed = 0;
function check(name, ok, extra) {
  if (ok) { passed += 1; return; }
  failures.push(name + (extra === undefined ? "" : "：" + String(extra)));
}
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual));
const EVIL = '<img src=x onerror="alert(1)">';
const CODE = "AQ" + "合成".repeat(3) + "LEGEND";

// ---- 标签表
eq("场景标签全", Object.keys(SCENE_LABELS).sort(),
  ["all", "arena", "auto", "legend", "rank", "unknown"].sort());
eq("经典竞技场", sceneLabel("arena"), "经典竞技场");
eq("未知场景回未判定", sceneLabel("nope"), "未判定");
eq("null 场景回未判定", sceneLabel(null), "未判定");
eq("导出场景选项 4 项", SCENE_OPTIONS.map(([v]) => v), ["auto", "arena", "legend", "rank"]);
eq("筛选场景多 all/unknown", SCENE_FILTERS.map(([v]) => v), ["all", "arena", "legend", "rank", "unknown"]);
eq("就绪筛选", READY_FILTERS.map(([v]) => v), ["all", "ready", "incomplete"]);
eq("补录场景含清空", SCENE_PATCH_OPTIONS.map(([v]) => v), ["", "arena", "legend", "rank", "clear"]);
eq("补录胜负含清空", WINNER_PATCH_OPTIONS.map(([v]) => v), ["", "0", "1", "clear"]);
eq("缺失字段中文", MISSING_LABELS.attacker_formation_code, "阵型码");
eq("来源中文", SOURCE_LABELS.live, "实时内存");
eq("场景来源中文", sceneSourceText("command"), "命令族");
eq("人工补录来源", sceneSourceText("manual"), "人工补录");
eq("未知来源", sceneSourceText("zzz"), "未判定");
eq("就绪文本 true", readLabel(true), "就绪");
eq("就绪文本 false", readLabel(false), "待补");
eq("胜负 0", winnerText(0), "我方胜");
eq("胜负 1", winnerText(1), "敌方胜");
eq("胜负 null", winnerText(null), "未判定");
eq("空动作类型原文", actionKindText("weird"), "weird");
eq("动作 skill", actionKindText("skill"), "出手");
eq("防御之力 none", defenseBuffText(null), "未记录");
eq("防御之力 25", defenseBuffText(25), "25 号");

// ---- 文本
eq("缺失字段拼接", missingText(["defender", "attacker_formation_code"]), "缺守阵、阵型码");
eq("没有缺失", missingText([]), "");
eq("非数组缺失", missingText(null), "");
eq("未知字段原样", missingText(["other"]), "缺other");
check("时间格式化含年", formatTime("2026-11-25T20:00:00+08:00").includes("2026"));
eq("空时间", formatTime(""), "—");
eq("坏时间原样", formatTime("not-a-date"), "not-a-date");
eq("clock 空", clockText(null), "—");
eq("说明有 4 条", FALLBACK_NOTICES.length, 4);
check("说明含只读", FALLBACK_NOTICES[0].includes("只读"));
check("说明含 4 条命令", FALLBACK_NOTICES[2].includes("16_6_25") && FALLBACK_NOTICES[2].includes("16_24_H"));

// ---- recordsQuery
eq("默认筛选", recordsQuery({}), { scene: "all", ready: "all", limit: 200 });
eq("带关键词", recordsQuery({ q: " 对手 ", scene: "arena", ready: "ready" }),
  { scene: "arena", ready: "ready", limit: 200, q: "对手" });
eq("空格关键词不传", recordsQuery({ q: "   " }), { scene: "all", ready: "all", limit: 200 });

// ---- recordRows（含 XSS 文本必须原样作为文字）
const payload = {
  total: 1,
  records: [{
    record_key: "bi_1", battle_id: 9001, created_at: "2026-11-25T20:00:00+08:00",
    scene: "arena", scene_source: "command", source_kind: "live", winner: 0,
    opponent_name: EVIL, player_name: "我", attacker_formation_code: CODE,
    attacker_formation_code_present: true, calibration_ready: false,
    missing_fields: ["defender"], command: "16_24_E",
    defender: { matched: false },
  }],
};
const rows = recordRows(payload);
eq("行数", rows.length, 1);
eq("键", rows[0].key, "bi_1");
eq("battle 文本", rows[0].battleId, "9001");
eq("场景文本", rows[0].sceneText, "经典竞技场");
eq("场景来源", rows[0].sceneSource, "命令族");
eq("来源文本", rows[0].sourceText, "实时内存");
eq("对手原样（含尖括号）", rows[0].opponent, EVIL);
eq("胜负文本", rows[0].winner, "我方胜");
eq("守阵未配对", rows[0].defenderText, "未配对");
eq("阵型码文本", rows[0].codeText, CODE);
eq("待补文本", rows[0].readyText, "待补");
eq("缺失文本", rows[0].missingText, "缺守阵");
eq("空 payload", recordRows(null), []);
const matched = recordRows({ records: [{ record_key: "k", defender: { matched: true, name: "甲", defense_buff: 25 },
  calibration_ready: true, missing_fields: [], attacker_formation_code_present: false }] });
eq("守阵已配对带防御之力", matched[0].defenderText, "甲（防御之力 25）");
eq("缺阵型码文本", matched[0].codeText, "缺");
eq("就绪文本", matched[0].readyText, "就绪");

// ---- 统计与徽标
const summary = { total: 7, by_scene: { arena: 3, legend: 1, rank: 2, unknown: 1 },
  calibration_ready: 4, calibration_blocked: 3,
  missing: { defender: 2, attacker_formation_code: 3, scene: 1, actual_winner: 0 } };
eq("统计 7 行", statsRows(summary).length, 7);
eq("总场数", statsRows(summary)[0], { key: "total", label: "总场数", value: 7 });
eq("经典 3", statsRows(summary)[1].value, 3);
eq("空统计不崩", statsRows(null).map((r) => r.value), [0, 0, 0, 0, 0, 0, 0]);
eq("缺失徽标只留非 0", missingBadges(summary).map((b) => b.field), ["defender", "attacker_formation_code", "scene"]);
eq("缺失徽标中文", missingBadges(summary)[1].label, "阵型码");
eq("缺失徽标计数", missingBadges(summary)[1].count, 3);

// ---- 状态行
const live = { running: true, pid: 4000, window_title: "Air奥奇传说", poll: 1, scene: "arena",
  code: CODE, auto_sync_calibration: true, defender_cache_count: 5, pending_battles_count: 2,
  exported_count: 3, duplicate_count: 1, rounds: 9, last_scan_at: "2026-11-25T20:00:00+08:00",
  last_error: null };
const liveRows = liveStateRows(live);
eq("live 行数", liveRows.length, 15);
eq("live 状态文本", liveRows[0].value, "采集中");
eq("live 场景", liveRows[4].value, "经典竞技场");
eq("live 阵型码简称", liveRows[5].value.startsWith("已设置（"), true);
eq("live 补配成功", liveRows[9].value, "—");
eq("live 错误为无", liveRows[14].value, "无");
eq("live 缺字段不崩", liveStateRows(null)[1].value, "—");
const watchRows = watchStateRows({ running: false, watch_dir: "C:\\x", poll: 2, processed_count: 4 });
eq("watch 状态", watchRows[0].value, "未运行");
eq("watch 目录", watchRows[1].value, "C:\\x");
eq("watch 已处理", watchRows[5].value, "4");

// ---- 事件日志
eq("事件倒序", eventLines({ recent_events: ["a", "b", "c"] }), ["c", "b", "a"]);
eq("事件上限", eventLines({ recent_events: ["1", "2", "3"] }, 2), ["3", "2"]);
eq("事件空", eventLines(null), []);
eq("事件里 null 转空串", eventLines({ recent_events: [null] }), [""]);

// ---- 请求体
eq("live 默认体", liveRequest({}), { body: {
  title: "Air奥奇传说", scene: "auto", auto_sync_calibration: false,
  no_warmup: false, use_capture_fallback: true,
} });
eq("live 全量体", liveRequest({ title: "My奥奇传说Pro", pid: "4000", poll: "0.5", scene: "rank",
  code: " " + CODE + " ", autoSync: true, noWarmup: true, captureFallback: false }), {
  body: { title: "My奥奇传说Pro", scene: "rank", auto_sync_calibration: true, no_warmup: true,
    use_capture_fallback: false, poll: 0.5, pid: 4000, code: CODE },
});
check("live 轮询过小", Boolean(liveRequest({ poll: "0.1" }).error));
check("live 轮询过大", Boolean(liveRequest({ poll: "61" }).error));
check("live 轮询非数字", Boolean(liveRequest({ poll: "abc" }).error));
check("live PID 非整数", Boolean(liveRequest({ pid: "4.5" }).error));
check("live PID 负数", Boolean(liveRequest({ pid: "-3" }).error));
eq("watch 缺目录", String(watchRequest({}).error || "").includes("导出目录"), true);
eq("watch 默认体", watchRequest({ watchDir: " C:\\inbox " }), {
  body: { watch_dir: "C:\\inbox", scene: "auto", auto_sync_calibration: false,
    use_capture_fallback: true },
});
check("watch 轮询过小", Boolean(watchRequest({ watchDir: "x", poll: "0.1" }).error));
check("watch 轮询过大", Boolean(watchRequest({ watchDir: "x", poll: "301" }).error));
eq("import 公共参数", importRequest({ scene: "rank", code: CODE, syncCalibration: true,
  captureFallback: false }), { scene: "rank", use_capture_fallback: false,
  sync_calibration: true, code: CODE });
eq("import 默认", importRequest(null), { scene: "auto", use_capture_fallback: true,
  sync_calibration: false });

// ---- patchRequest
eq("空补录报错", Boolean(patchRequest({}).error), true);
check("空补录提示没有修改", patchRequest({}).error.includes("没有需要修改的字段"));
eq("场景补录", patchRequest({ scene: "legend" }).body, { scene: "legend" });
eq("清空场景", patchRequest({ scene: "clear" }).body, { scene: null });
eq("胜负我方胜", patchRequest({ actualWinner: "0" }).body, { actual_winner: 0 });
eq("清空胜负", patchRequest({ actualWinner: "clear" }).body, { actual_winner: null });
eq("阵型码补录", patchRequest({ code: " " + CODE + " " }).body, { attacker_formation_code: CODE });
eq("清空阵型码优先", patchRequest({ code: CODE, clearCode: true }).body,
  { attacker_formation_code: null });
eq("防御之力", patchRequest({ defenseBuff: "25" }).body, { defense_buff: 25 });
check("防御之力越界", Boolean(patchRequest({ defenseBuff: "0" }).error));
check("防御之力非整数", Boolean(patchRequest({ defenseBuff: "2.5" }).error));
eq("清空防御之力", patchRequest({ clearBuff: true }).body, { defense_buff: null });
eq("备注", patchRequest({ notes: " 人工看过 " }).body, { notes: "人工看过" });
eq("标签按逗号/空格拆", patchRequest({ tags: "竞技场, 手动  复盘" }).body,
  { tags: ["竞技场", "手动", "复盘"] });
eq("修改项列表", patchRequest({ scene: "arena", notes: "x" }).changes, ["场景", "备注"]);
eq("sync 默认预演", syncRequest(undefined, "all"), { dry_run: false });
eq("sync 显式预演", syncRequest(true, "rank"), { dry_run: true, scene: "rank" });
eq("sync 全部不传 scene", syncRequest(true, "all"), { dry_run: true });

// ---- 轮询与顶部文案
eq("运行中 2 秒", pollDelay({ live: { running: true } }), 2000);
eq("都在停 6 秒", pollDelay({ live: { running: false }, watch: { running: false } }), 6000);
eq("watch 在跑也 2 秒", pollDelay({ watch: { running: true } }), 2000);
eq("空状态 6 秒", pollDelay(null), 6000);
eq("顶部文案：两路都停", activityText({ summary: { total: 2, calibration_ready: 1, calibration_blocked: 1 },
  live: { running: false }, watch: { running: false } }),
  "两路采集都未运行；共 2 场，就绪 1，待补 1");
check("顶部文案：live 在跑", activityText({ summary: {}, live: { running: true, exported_count: 3 },
  watch: {} }).includes("实时采集运行中（已导出 3）"));
check("顶部文案：watch 在跑", activityText({ summary: {}, live: {}, watch: { running: true,
  exported_count: 2 } }).includes("目录监听运行中（已导出 2）"));
eq("空状态文案", activityText(null), "正在读取基准库...");
check("viewer live 提示", viewerLiveHint({ viewer_live_running: true }).includes("互不锁进程"));
eq("viewer live 没跑不提示", viewerLiveHint({ viewer_live_running: false }), "");
eq("viewer live 空状态", viewerLiveHint(null), "");

// ---- 详情里的表格行
const battle = { available: true, size_bytes: 2 * 1048576, rounds: 3, actions: 53, unit_total: 15,
  protocol_status: "client_mapped_unverified", command: "16_24_E" };
eq("战报概览 7 行", battleSummaryRows(battle).length, 7);
eq("回合", battleSummaryRows(battle)[1].value, "3");
eq("文件大小", battleSummaryRows(battle)[6].value, "2.00 MB");
eq("缺战报文件", battleSummaryRows({ available: false })[0].value, "缺少文件");
const actionRowsOut = actionRows({ action_preview: [{ index: 1, kind: "skill", team_id: 0,
  player_name: "我", skill_id: 107631, round: 1, targets: 1 }] });
eq("行动行", actionRowsOut[0], { index: "1", kind: "出手", team: "0", player: "我",
  skill: "107631", round: "1", targets: "1" });
const unitRowsOut = unitRows({ units: [{ fighter_id: 1001, name: "甲", race_id: 7631, team_id: 0,
  slot: 0, hp: 1000, max_hp: 1200 }] });
eq("单位格号 +1", unitRowsOut[0].slot, "1");
eq("单位名", unitRowsOut[0].name, "甲");
eq("单位空", unitRows(null), []);
const ownRows = attackerRows({ fighters: [{ name: "乙", race_id: 7381, slot: 2, hp: 900, max_hp: 900 }] });
eq("己方格号 +1", ownRows[0].slot, "3");
const defenderRowsOut = defenderRows({ name: "对手甲", uid: 200429530, source: "capture:classic-zone1",
  records: { 2181: {}, 2182: {} }, cf: { id: 17, hs: 307616 }, defense_buff: 25 });
eq("守阵玩家", defenderRowsOut[0].value, "对手甲");
eq("守阵来源", defenderRowsOut[2].value, "capture:classic-zone1");
eq("守阵记录数", defenderRowsOut[3].value, "2");
eq("守阵防御之力", defenderRowsOut[6].value, "25 号");
eq("守阵空", defenderRows(null)[0].value, "—");
eq("候选文字", captureCandidateText({ name: "甲", uid: 1, scene: "排位赛", power: 400000, pet_count: 8 }),
  "甲 · UID 1 · 排位赛 · 战力 400000 · 8 只");
eq("候选空", captureCandidateText(null), "—");

// ---- 结果摘要
eq("导入摘要", importSummaryText({ added: 1, updated: 2, duplicate: 3, pve: 0, ready: 1,
  incomplete: 2, failed: 0 }), "新增 1 / 补全 2 / 重复 3 / 就绪 1 / 待补 2");
check("导入摘要含失败", importSummaryText({ failed: 2 }).includes("失败 2"));
eq("同步摘要预演", syncSummaryText({ dry_run: true, added: 1, duplicate: 0,
  skipped_not_ready: 2, invalid: 0 }), "预演（未写盘） / 新增 1 / 重复 0 / 跳过(未就绪) 2");
check("同步摘要含非法", syncSummaryText({ dry_run: false, invalid: 1 }).includes("非法 1"));

// ---------------------------------------------------------------- 结果
const total = passed + failures.length;
if (failures.length) {
  console.error("失败 " + failures.length + "/" + total + "：");
  for (const item of failures) console.error("  - " + item);
  process.exit(1);
}
console.log("通过 " + passed + "/" + total);
