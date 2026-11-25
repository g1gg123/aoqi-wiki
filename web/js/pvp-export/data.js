// PVP 基准导出页（#/pvp-export）的纯函数与文案：筛选/查询串、状态表行、请求体校验与显示文本。
// 不碰 DOM、不联网、不读 assets：页面（home.js）只负责画，口径都放这里，Node 自检可直接跑。
export const SCENE_LABELS = {
  all: "全部场景", arena: "经典竞技场", legend: "传奇竞技场", rank: "排位赛", unknown: "未判定",
  auto: "自动（按命令族）",
};

// 采集/导入默认场景：auto = 按命令族推断（16_24_* 竞技场、16_6_* 排位赛）
export const SCENE_OPTIONS = [
  ["auto", "自动（按命令族）"], ["arena", "经典竞技场"], ["legend", "传奇竞技场"], ["rank", "排位赛"],
];
// 记录列表的场景筛选：多一个 all 与 unknown
export const SCENE_FILTERS = [
  ["all", "全部场景"], ["arena", "经典竞技场"], ["legend", "传奇竞技场"], ["rank", "排位赛"],
  ["unknown", "未判定"],
];
export const READY_FILTERS = [["all", "全部"], ["ready", "仅就绪"], ["incomplete", "仅待补"]];
// 补录面板的场景下拉：空串 = 不修改
export const SCENE_PATCH_OPTIONS = [
  ["", "不修改"], ["arena", "经典竞技场"], ["legend", "传奇竞技场"], ["rank", "排位赛"],
  ["clear", "清空场景"],
];
export const WINNER_PATCH_OPTIONS = [["", "不修改"], ["0", "我方胜"], ["1", "敌方胜"], ["clear", "清空胜负"]];

export const MISSING_LABELS = {
  scene: "场景", actual_winner: "胜负", defender: "守阵", attacker_formation_code: "阵型码",
};
export const SOURCE_LABELS = {
  "aoqi-battle-replay": "回放文件", replay: "回放文件", "raw-message": "原始消息", pcapng: "抓包",
  report: "裸战报", "battle-inspection": "检查结果", live: "实时内存", unknown: "未知",
};
export const SCENE_SOURCE_LABELS = {
  explicit: "人工指定", command: "命令族", unknown: "未判定", manual: "人工补录",
};
export const ACTION_KIND_LABELS = {
  skill: "出手", representer_event: "代表事件", unclassified: "未分类",
};
export const READY_TEXT = { ready: "就绪", incomplete: "待补" };

// 页面顶部的诚实说明（与后端 /api/pvp-export/status 的 notices 同一口径，前端先给一份兜底）
export const FALLBACK_NOTICES = [
  "只读内存扫描：只用 PROCESS_VM_READ 读游戏下行帧，不写内存、不注入、不点击，游戏一个字节都不会被改。",
  "只存本机：战报与守阵只落在本机 data/pvp_benchmarks/（.gitignore 整份忽略），不入库、不外发。",
  "4 条回顾命令 16_6_25 / 16_24_H / 16_6_12 / 16_6_29 尚未实机验证（没有实机样本），记录一律 protocol_verified=false。",
  "已知限制：defender.json 的 records 键在 JSON 里必然是字符串（原消息是整数实例号）。",
];

export function sceneLabel(scene) {
  return SCENE_LABELS[scene] || SCENE_LABELS[String(scene || "")] || "未判定";
}

export function readLabel(ready) {
  if (ready === true) return READY_TEXT.ready;
  if (ready === false) return READY_TEXT.incomplete;
  return "—";
}

export function winnerText(winner) {
  if (winner === 0) return "我方胜";
  if (winner === 1) return "敌方胜";
  return "未判定";
}

export function sourceLabel(kind) {
  return SOURCE_LABELS[kind] || "未知";
}

export function sceneSourceText(source) {
  return SCENE_SOURCE_LABELS[source] || "未判定";
}

export function actionKindText(kind) {
  return ACTION_KIND_LABELS[kind] || String(kind || "—");
}

export function defenseBuffText(value) {
  if (value === null || value === undefined || value === "") return "未记录";
  return String(value) + " 号";
}

/** missing_fields -> "缺守阵、缺阵型码"；空数组返回空串（就绪）。 */
export function missingText(fields) {
  const list = Array.isArray(fields) ? fields : [];
  if (!list.length) return "";
  return "缺" + list.map((field) => MISSING_LABELS[field] || field).join("、");
}

/** ISO 时间 -> 本地可读时间；解析失败原样返回（不编时间）。 */
export function formatTime(value) {
  if (!value) return "—";
  const date = new Date(String(value));
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleString("zh-CN", { hour12: false });
}

export function clockText(value) {
  if (!value) return "—";
  const date = new Date(String(value));
  if (Number.isNaN(date.getTime())) return String(value);
  return date.toLocaleTimeString("zh-CN", { hour12: false });
}

/** 列表筛选表单 -> 查询参数（limit 固定 200；空关键词不传）。 */
export function recordsQuery(filters) {
  const f = filters || {};
  const query = { scene: f.scene || "all", ready: f.ready || "all", limit: 200 };
  const keyword = String(f.q === null || f.q === undefined ? "" : f.q).trim();
  if (keyword) query.q = keyword;
  return query;
}

/** /records 返回 -> 表格行（所有展示文本都先转成字符串，页面只用 textContent 写）。 */
export function recordRows(payload) {
  const rows = [];
  for (const item of (payload && payload.records) || []) {
    if (!item) continue;
    const defender = item.defender || {};
    rows.push({
      key: String(item.record_key === null || item.record_key === undefined ? "" : item.record_key),
      battleId: item.battle_id === null || item.battle_id === undefined ? "—" : String(item.battle_id),
      createdAt: formatTime(item.created_at),
      scene: item.scene || null,
      sceneText: sceneLabel(item.scene),
      sceneSource: sceneSourceText(item.scene_source),
      sourceText: sourceLabel(item.source_kind),
      opponent: String(item.opponent_name || ""),
      playerName: String(item.player_name || ""),
      winner: winnerText(item.winner),
      defenderText: defender.matched
        ? String(defender.name || "—") + (defender.defense_buff ? "（防御之力 " + defender.defense_buff + "）" : "")
        : "未配对",
      defenderMatched: Boolean(defender.matched),
      codeText: item.attacker_formation_code_present === false ? "缺" : (item.attacker_formation_code || "缺"),
      ready: Boolean(item.calibration_ready),
      readyText: Boolean(item.calibration_ready) ? "就绪" : "待补",
      missingText: missingText(item.missing_fields),
      missingFields: Array.isArray(item.missing_fields) ? item.missing_fields.slice() : [],
      command: item.command || "",
    });
  }
  return rows;
}

/** 统计卡：总场数 / 分场景 / 就绪 / 待补。 */
export function statsRows(summary) {
  const s = summary || {};
  const byScene = s.by_scene || {};
  return [
    { key: "total", label: "总场数", value: s.total || 0 },
    { key: "arena", label: "经典竞技场", value: byScene.arena || 0 },
    { key: "legend", label: "传奇竞技场", value: byScene.legend || 0 },
    { key: "rank", label: "排位赛", value: byScene.rank || 0 },
    { key: "unknown", label: "未判定", value: byScene.unknown || 0 },
    { key: "ready", label: "校准就绪", value: s.calibration_ready || 0 },
    { key: "blocked", label: "待补缺项", value: s.calibration_blocked || 0 },
  ];
}

/** 缺失字段徽标（缺守阵 N / 缺阵型码 M / 缺场景 K …）。 */
export function missingBadges(summary) {
  const missing = (summary && summary.missing) || {};
  const out = [];
  for (const field of Object.keys(missing)) {
    const count = Number(missing[field]) || 0;
    if (!count) continue;
    out.push({ field, label: MISSING_LABELS[field] || field, count });
  }
  return out;
}

/** live 状态 -> 状态表行（值是字符串，缺就 —）。 */
export function liveStateRows(live) {
  const st = live || {};
  const num = (value) => (value === null || value === undefined || value === "" ? "—" : String(value));
  return [
    { label: "状态", value: st.running ? "采集中" : "未运行" },
    { label: "命中进程", value: st.pid ? String(st.pid) : "—" },
    { label: "窗口标题", value: String(st.window_title || "—") },
    { label: "轮询", value: st.poll ? String(st.poll) + " 秒" : "—" },
    { label: "默认场景", value: sceneLabel(st.scene) },
    { label: "我方阵型码", value: st.code ? "已设置（" + String(st.code).slice(0, 12) + "…）" : "未设置" },
    { label: "就绪自动同步", value: st.auto_sync_calibration ? "开" : "关" },
    { label: "守阵缓存池", value: num(st.defender_cache_count) },
    { label: "待补配战报", value: num(st.pending_battles_count) },
    { label: "补配成功", value: num(st.paired_pending) },
    { label: "本次已导出", value: num(st.exported_count) },
    { label: "去重", value: num(st.duplicate_count) },
    { label: "扫描轮数", value: num(st.rounds) },
    { label: "最近扫描", value: clockText(st.last_scan_at) },
    { label: "最近错误", value: st.last_error ? String(st.last_error) : "无" },
  ];
}

/** watch 状态 -> 状态表行。 */
export function watchStateRows(watch) {
  const st = watch || {};
  const num = (value) => (value === null || value === undefined || value === "" ? "—" : String(value));
  return [
    { label: "状态", value: st.running ? "监听中" : "未运行" },
    { label: "监听目录", value: String(st.watch_dir || "—") },
    { label: "轮询", value: st.poll ? String(st.poll) + " 秒" : "—" },
    { label: "默认场景", value: sceneLabel(st.scene) },
    { label: "就绪自动同步", value: st.auto_sync_calibration ? "开" : "关" },
    { label: "已处理文件", value: num(st.processed_count) },
    { label: "已导出", value: num(st.exported_count) },
    { label: "去重", value: num(st.duplicate_count) },
    { label: "就绪", value: num(st.ready_count) },
    { label: "失败", value: num(st.failed_count) },
    { label: "最近扫描", value: clockText(st.last_scan_at) },
    { label: "最近错误", value: st.last_error ? String(st.last_error) : "无" },
  ];
}

/** 最近事件：后端给的是「HH:MM:SS 文本」，倒序（新的在上）最多 limit 条。 */
export function eventLines(state, limit) {
  const list = (state && Array.isArray(state.recent_events)) ? state.recent_events.slice() : [];
  return list.reverse().slice(0, limit || 20).map((line) => String(line === null || line === undefined ? "" : line));
}

function numberOrNull(value) {
  const text = String(value === null || value === undefined ? "" : value).trim();
  if (!text) return null;
  const number = Number(text);
  return Number.isFinite(number) ? number : NaN;
}

/** live 表单 -> 请求体（轮询区间与 PID 在前端先挡一次；阵型码交给服务端严格解码校验）。 */
export function liveRequest(form) {
  const f = form || {};
  const body = {
    title: String(f.title === null || f.title === undefined ? "" : f.title).trim() || "Air奥奇传说",
    scene: f.scene && f.scene !== "" ? String(f.scene) : "auto",
    auto_sync_calibration: Boolean(f.autoSync),
    no_warmup: Boolean(f.noWarmup),
    use_capture_fallback: f.captureFallback !== false,
  };
  const poll = numberOrNull(f.poll);
  if (Number.isNaN(poll)) return { error: "轮询秒数应为数字" };
  if (poll !== null) {
    if (poll < 0.2 || poll > 60) return { error: "轮询秒数应在 0.2 ~ 60 之间（默认 1.0）" };
    body.poll = poll;
  }
  const pidText = String(f.pid === null || f.pid === undefined ? "" : f.pid).trim();
  if (pidText) {
    const pid = Number(pidText);
    if (!Number.isInteger(pid) || pid <= 0) return { error: "PID 应为正整数（留空表示按窗口标题自动找）" };
    body.pid = pid;
  }
  const code = String(f.code === null || f.code === undefined ? "" : f.code).trim();
  if (code) body.code = code;
  return { body };
}

/** watch 表单 -> 请求体（目录必填，轮询 0.5 ~ 300）。 */
export function watchRequest(form) {
  const f = form || {};
  const dir = String(f.watchDir === null || f.watchDir === undefined ? "" : f.watchDir).trim();
  if (!dir) return { error: "请填写要监听的导出目录（Air 面板导出到的目录）" };
  const body = {
    watch_dir: dir,
    scene: f.scene && f.scene !== "" ? String(f.scene) : "auto",
    auto_sync_calibration: Boolean(f.autoSync),
    use_capture_fallback: f.captureFallback !== false,
  };
  const poll = numberOrNull(f.poll);
  if (Number.isNaN(poll)) return { error: "轮询秒数应为数字" };
  if (poll !== null) {
    if (poll < 0.5 || poll > 300) return { error: "轮询秒数应在 0.5 ~ 300 之间（默认 2.0）" };
    body.poll = poll;
  }
  const code = String(f.code === null || f.code === undefined ? "" : f.code).trim();
  if (code) body.code = code;
  return { body };
}

/** 导入的公共参数（场景/阵型码/守阵兜底/就绪同步）；文件与本地路径由页面自己拼。 */
export function importRequest(form) {
  const f = form || {};
  const body = {
    scene: f.scene && f.scene !== "" ? String(f.scene) : "auto",
    use_capture_fallback: f.captureFallback !== false,
    sync_calibration: Boolean(f.syncCalibration),
  };
  const code = String(f.code === null || f.code === undefined ? "" : f.code).trim();
  if (code) body.code = code;
  return body;
}

/**
 * 补录表单 -> 请求体；没有任何修改时返回 { error }（页面不发空请求）。
 * 表单约定："" = 不修改；"clear" = 清空；clearCode / clearBuff 是「清空」复选。
 */
export function patchRequest(form) {
  const f = form || {};
  const body = {};
  const changes = [];
  if (f.scene !== undefined && f.scene !== null && f.scene !== "") {
    body.scene = f.scene === "clear" ? null : String(f.scene);
    changes.push("场景");
  }
  if (f.actualWinner !== undefined && f.actualWinner !== null && f.actualWinner !== "") {
    if (f.actualWinner === "clear") body.actual_winner = null;
    else body.actual_winner = Number(f.actualWinner);
    changes.push("胜负");
  }
  if (f.clearCode) {
    body.attacker_formation_code = null;
    changes.push("清空阵型码");
  } else {
    const code = String(f.code === null || f.code === undefined ? "" : f.code).trim();
    if (code) {
      body.attacker_formation_code = code;
      changes.push("阵型码");
    }
  }
  if (f.clearBuff) {
    body.defense_buff = null;
    changes.push("清空防御之力");
  } else {
    const buff = String(f.defenseBuff === null || f.defenseBuff === undefined ? "" : f.defenseBuff).trim();
    if (buff) {
      const number = Number(buff);
      if (!Number.isInteger(number) || number < 1 || number > 9999) {
        return { error: "防御之力应为 1 ~ 9999 的整数（排位赛才有）" };
      }
      body.defense_buff = number;
      changes.push("防御之力");
    }
  }
  const notes = String(f.notes === null || f.notes === undefined ? "" : f.notes).trim();
  if (notes) {
    body.notes = notes;
    changes.push("备注");
  }
  const tagsRaw = String(f.tags === null || f.tags === undefined ? "" : f.tags).trim();
  if (tagsRaw) {
    const tags = tagsRaw.split(/[,，\s]+/).filter(Boolean);
    if (tags.length) {
      body.tags = tags;
      changes.push("标签");
    }
  }
  if (!changes.length) return { error: "没有需要修改的字段：请先改场景 / 阵型码 / 胜负 / 防御之力，或填备注" };
  return { body, changes };
}

/** 同步校准集的请求体：dry_run 默认 true（安全优先）。 */
export function syncRequest(dryRun, scene) {
  const body = { dry_run: Boolean(dryRun) };
  const text = String(scene === null || scene === undefined ? "" : scene).trim();
  if (text && text !== "all") body.scene = text;
  return body;
}

/** 运行中 2 秒刷一次；两份都停着时放慢到 6 秒（只更新统计，不打扰编辑）。 */
export function pollDelay(status) {
  const st = status || {};
  const running = Boolean((st.live && st.live.running) || (st.watch && st.watch.running));
  return running ? 2000 : 6000;
}

/** 顶部一句话：哪一路在跑、共几场、几条就绪。 */
export function activityText(status) {
  if (!status || !status.summary) return "正在读取基准库...";
  const live = status.live || {};
  const watch = status.watch || {};
  const parts = [];
  if (live.running) parts.push("实时采集运行中（已导出 " + (live.exported_count || 0) + "）");
  if (watch.running) parts.push("目录监听运行中（已导出 " + (watch.exported_count || 0) + "）");
  if (!parts.length) parts.push("两路采集都未运行");
  const summary = status.summary || {};
  parts.push("共 " + (summary.total || 0) + " 场，就绪 " + (summary.calibration_ready || 0)
    + "，待补 " + (summary.calibration_blocked || 0));
  return parts.join("；");
}

/** 顶部提示：查看器 /api/live 也在采集时给一句友好说明（两者互不锁进程）。 */
export function viewerLiveHint(status) {
  if (!status || !status.viewer_live_running) return "";
  return "查看器的「实时对手」(/api/live) 也在只读采集：两者都是 PROCESS_VM_READ 只读、互不锁进程，"
    + "可以同时开；只是同一批下行帧会被各收一遍（本页的帧会照常入库）。";
}

/** 战报概览行：回合 / 行动 / 参战单位 / 协议状态 / 文件大小。 */
export function battleSummaryRows(summary) {
  const s = summary || {};
  const size = Number(s.size_bytes);
  return [
    { label: "状态", value: s.available ? "已解析" : "缺少文件" },
    { label: "回合", value: s.rounds === null || s.rounds === undefined ? "—" : String(s.rounds) },
    { label: "行动数", value: s.actions === null || s.actions === undefined ? "—" : String(s.actions) },
    { label: "参战单位", value: s.unit_total === null || s.unit_total === undefined ? "—" : String(s.unit_total) },
    { label: "协议状态", value: String(s.protocol_status || "—") },
    { label: "命令", value: String(s.command || "—") },
    { label: "文件大小", value: Number.isFinite(size) && size > 0 ? (size / 1048576).toFixed(2) + " MB" : "—" },
  ];
}

/** 行动概览行（后端只给前 40 条）。 */
export function actionRows(summary) {
  const rows = [];
  for (const item of (summary && summary.action_preview) || []) {
    if (!item) continue;
    rows.push({
      index: item.index === null || item.index === undefined ? "—" : String(item.index),
      kind: actionKindText(item.kind),
      team: item.team_id === null || item.team_id === undefined ? "—" : String(item.team_id),
      player: String(item.player_name || "—"),
      skill: item.skill_id === null || item.skill_id === undefined ? "—" : String(item.skill_id),
      round: item.round === null || item.round === undefined ? "—" : String(item.round),
      targets: String(item.targets === null || item.targets === undefined ? 0 : item.targets),
    });
  }
  return rows;
}

/** 参战单位行（后端只给前 40 只）。 */
export function unitRows(summary) {
  const rows = [];
  for (const item of (summary && summary.units) || []) {
    if (!item) continue;
    rows.push({
      fighter: item.fighter_id === null || item.fighter_id === undefined ? "—" : String(item.fighter_id),
      name: String(item.name || "—"),
      race: item.race_id === null || item.race_id === undefined ? "—" : String(item.race_id),
      team: item.team_id === null || item.team_id === undefined ? "—" : String(item.team_id),
      slot: item.slot === null || item.slot === undefined ? "—" : String(item.slot + 1),
      hp: item.hp === null || item.hp === undefined ? "—" : String(item.hp),
      maxHp: item.max_hp === null || item.max_hp === undefined ? "—" : String(item.max_hp),
    });
  }
  return rows;
}

/** 己方上阵摘要（attacker_summary.fighters）：格子按 n = y*3 + x 编号。 */
export function attackerRows(attackerSummary) {
  const rows = [];
  for (const item of (attackerSummary && attackerSummary.fighters) || []) {
    if (!item) continue;
    rows.push({
      name: String(item.name || "—"),
      race: item.race_id === null || item.race_id === undefined ? "—" : String(item.race_id),
      slot: item.slot === null || item.slot === undefined ? "—" : String(item.slot + 1),
      hp: item.hp === null || item.hp === undefined ? "—" : String(item.hp),
      maxHp: item.max_hp === null || item.max_hp === undefined ? "—" : String(item.max_hp),
    });
  }
  return rows;
}

/** 守阵明细行。 */
export function defenderRows(defender) {
  const d = defender || {};
  const formation = d.cf || {};
  const records = d.records && typeof d.records === "object" ? Object.keys(d.records).length : 0;
  return [
    { label: "玩家", value: String(d.name || "—") },
    { label: "UID", value: d.uid === null || d.uid === undefined ? "—" : String(d.uid) },
    { label: "来源", value: String(d.source || "—") },
    { label: "阵容记录", value: String(records) },
    { label: "阵型 id", value: formation.id === null || formation.id === undefined ? "—" : String(formation.id) },
    { label: "英雄技", value: formation.hs === null || formation.hs === undefined ? "—" : String(formation.hs) },
    { label: "防御之力", value: defenseBuffText(d.defense_buff) },
  ];
}

/** capture 守阵候选 -> 下拉项文字。 */
export function captureCandidateText(row) {
  if (!row) return "—";
  const bits = [String(row.name || "—")];
  if (row.uid !== null && row.uid !== undefined) bits.push("UID " + row.uid);
  if (row.scene) bits.push(String(row.scene));
  if (row.power) bits.push("战力 " + row.power);
  if (row.pet_count) bits.push(row.pet_count + " 只");
  return bits.join(" · ");
}

/** 导入结果 -> 一行摘要文字。 */
export function importSummaryText(result) {
  const r = result || {};
  const parts = [];
  parts.push("新增 " + (r.added || 0));
  parts.push("补全 " + (r.updated || 0));
  parts.push("重复 " + (r.duplicate || 0));
  if (r.pve) parts.push("PVE 跳过 " + r.pve);
  parts.push("就绪 " + (r.ready || 0));
  parts.push("待补 " + (r.incomplete || 0));
  if (r.failed) parts.push("失败 " + r.failed);
  return parts.join(" / ");
}

/** 同步结果 -> 一行摘要文字。 */
export function syncSummaryText(result) {
  const r = result || {};
  const parts = [];
  parts.push(r.dry_run ? "预演（未写盘）" : "已写入");
  parts.push("新增 " + (r.added || 0));
  parts.push("重复 " + (r.duplicate || 0));
  parts.push("跳过(未就绪) " + (r.skipped_not_ready || 0));
  if (r.invalid) parts.push("非法 " + r.invalid);
  return parts.join(" / ");
}
