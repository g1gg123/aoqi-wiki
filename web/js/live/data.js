// 实时对手页（#/live）：纯函数（命令号中文名、状态卡文案、对手列表行、阵型代码行、
// 载入试用模拟器敌方、下载文件名、轮询间隔）。
// #/live 页面与 Node 自检共用；**不 import 官方资源**：名称/技能名/逐只配置都由
// `/api/live/detail` 与 `/api/live/config` 按需返回（拿不到就退回只显示编号）。
// 棋盘与配置文案直接复用排行榜守阵页的纯函数（同一套九宫格与配置表口径）。
export {
  DISPLAY_SLOTS, boardCells, configLines, equipmentRows, extraLines, panelRows, skillRows, unknownText,
} from "../arena/data.js";

// 试用模拟器的三个 PVP 场景（与 aoqi_sim/lineup.py 的 PVP_SCENES 同一口径）。
export const PVP_SCENES = ["排位赛", "经典竞技场", "传奇竞技场"];

/**
 * 实时对手 → 试用模拟器场景：排位赛（16_6_*）固定「排位赛」；竞技场（16_24_*）消息本身
 * 不区分经典/传奇（16_24_F 只有 p/r，r 实测恒为 1，不能当依据），所以沿用当前选择，
 * 没有有效选择时默认「经典竞技场」（用户可在模拟器里切传奇）。其他命令返回空串（不改场景）。
 */
export function sceneFor(mode, current) {
  const text = String(mode === null || mode === undefined ? "" : mode).trim();
  if (text === "paiwei") return "排位赛";
  if (text === "arena") return current === "传奇竞技场" ? "传奇竞技场" : "经典竞技场";
  return "";
}

// ---------------------------------------------------------------- 命令号（消息口径）

// 竞技场 `16_24_*`、排位赛 `16_6_*` 的中文名，取自逆向报告《AI排位》的消息表：
// 16_24_A 竞技场主信息（一次给经典+传奇两套）、16_24_E 补充信息、16_24_F 对手阵容（守阵）；
// 16_6_x 是排位赛的匹配/对手/我方信息，16_6_2 是「查看守阵」（排位守阵详情）。
export const CMD_LABELS = {
  "16_24_A": "竞技场主信息",
  "16_24_E": "竞技场补充信息",
  "16_24_F": "竞技场对手阵容",
  "16_6_2": "排位守阵",
  "16_6_5": "排位赛信息",
  "16_6_6": "排位对手信息",
  "16_6_7": "排位我方信息",
  "16_6_11": "排位匹配成功",
};

/** 命令号 → 中文名：不认识的命令照实写编号，不猜用途。 */
export function cmdLabel(cmd) {
  const text = String(cmd === null || cmd === undefined ? "" : cmd).trim();
  if (!text) return "未知命令";
  return CMD_LABELS[text] || ("其他命令 " + text);
}

export const MODE_LABELS = { arena: "竞技场", paiwei: "排位赛", other: "其他" };

/** 场景 → 中文名（后端给 arena / paiwei / other）。 */
export function modeLabel(mode) {
  const text = String(mode === null || mode === undefined ? "" : mode).trim();
  if (!text) return "未知场景";
  return MODE_LABELS[text] || ("其他（" + text + "）");
}

// ---------------------------------------------------------------- 状态

/** 后端 phase → 中文：stopped/starting/watching/error/unsupported。 */
export function phaseText(phase) {
  const text = String(phase === null || phase === undefined ? "" : phase).trim();
  if (text === "stopped") return "未监听";
  if (text === "starting") return "正在开始";
  if (text === "watching") return "正在监听";
  if (text === "error") return "出错";
  if (text === "unsupported") return "本机不支持";
  if (!text) return "未知";
  return "未知状态（" + text + "）";
}

/** 是否算「在听」（starting/watching）：决定按钮可用性与轮询节奏。 */
export function isRunning(state) {
  const phase = state && state.phase;
  return phase === "starting" || phase === "watching";
}

/**
 * phase → 一段中文提示（状态卡与空状态都用它）。
 *
 * 口径（`docs/research/2026-11-09-实时对手-消息口径.md` §5.1–§5.3）：**竞技场不会主动下发对手阵容**，
 * 只有用户在游戏里点「查看守阵」（`16_24_F`）时才有；排位赛是匹配成功后的服务器推送（`16_6_x`）。
 * 所以文案绝不能承诺「一进竞技场就有」——那会让用户以为功能坏了。unsupported 也只表示
 * 「非 Windows / 缺采集模块」：只读内存采集**不需要管理员权限**（权限不足走的是 error）。
 */
export function phaseHint(state) {
  const phase = state && state.phase;
  if (phase === "unsupported") {
    return "当前系统不支持只读内存采集（仅 Windows 能读取本机游戏进程内存；模块缺失时也一样）。"
      + "这个功能只读游戏内存，不需要管理员权限。";
  }
  if (phase === "error") {
    const error = state && state.error;
    return "采集进程出错了" + (error ? "：" + error : "") + "；先点「停止监听」，再点「开始监听」重试。";
  }
  if (phase === "starting") {
    return "正在找到游戏窗口并开始只读采集（可能要 10–20 秒），稍等一下…";
  }
  if (phase === "watching") {
    return "正在只读监听游戏下行的对手阵容消息：竞技场需要点开对手的「查看守阵」，"
      + "排位赛在匹配成功后自动出现。只统计开始监听之后收到的消息，点了没反应请再点一次。";
  }
  return "还没开始监听：点「开始监听」，然后去游戏里点开对手的「查看守阵」（竞技场）或匹配排位赛。";
}

function num(value) {
  const number = Number(value);
  return Number.isFinite(number) ? String(number) : "—";
}

/** 字节数 → 人读文案（采集流量）。 */
export function bytesText(bytes) {
  if (bytes === null || bytes === undefined || bytes === "") return "—";
  const number = Number(bytes);
  if (!Number.isFinite(number) || number < 0) return "—";
  if (number < 1024) return number + " B";
  if (number < 1024 * 1024) return (Math.round(number / 102.4) / 10) + " KB";
  return (Math.round(number / 104857.6) / 10) + " MB";
}

/** 时间戳（秒）→ `MM-DD HH:MM:SS`；缺省写「—」。 */
export function clockText(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value <= 0) return "—";
  const date = new Date(value * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return pad(date.getMonth() + 1) + "-" + pad(date.getDate())
    + " " + pad(date.getHours()) + ":" + pad(date.getMinutes()) + ":" + pad(date.getSeconds());
}

/** 命令计数（`{16_24_F: 3}`）→ `竞技场对手阵容（16_24_F）×3`，按次数降序。 */
export function commandsText(commands) {
  const table = commands && typeof commands === "object" ? commands : {};
  const rows = Object.keys(table)
    .filter((cmd) => Number(table[cmd]) > 0)
    .sort((a, b) => Number(table[b]) - Number(table[a]) || (a < b ? -1 : 1));
  if (!rows.length) return "—";
  return rows.map((cmd) => cmdLabel(cmd) + "（" + cmd + "）×" + num(table[cmd])).join("、");
}

/**
 * 状态卡文案：`[{label, value, title?}]`。
 * 统计与命令一律照后端给的值显示，缺字段写「—」，不编数字。
 */
export function stateLines(state) {
  const st = state || {};
  const stats = st.stats || {};
  return [
    { label: "状态", value: phaseText(st.phase) },
    { label: "进程", value: st.pid === null || st.pid === undefined ? "—" : "pid " + st.pid },
    { label: "窗口", value: st.title ? String(st.title) : "—" },
    { label: "开始监听", value: clockText(st.started_at) },
    { label: "最后一条", value: clockText(st.last_frame_at) },
    { label: "帧数", value: num(stats.frames) },
    { label: "扫描次数", value: num(stats.scans) },
    { label: "区域", value: num(stats.regions) },
    { label: "流量", value: bytesText(stats.bytes) },
    { label: "读取被拒", value: num(stats.denied) },
    { label: "命令", value: commandsText(st.commands) },
  ];
}

// ---------------------------------------------------------------- 对手列表

/**
 * 对手列表行：**新到在前**（按 found_at 降序，同一时间保持后端顺序）。
 * `key` 是后端给这份快照的标识，点选与详情请求都用它。
 */
export function opponentRows(state) {
  const snapshots = state && Array.isArray(state.snapshots) ? state.snapshots : [];
  const latest = state && state.latest !== null && state.latest !== undefined ? String(state.latest) : "";
  const rows = snapshots.map((snap, index) => {
    const item = snap || {};
    const ps = (item.formation && item.formation.ps) || [];
    return {
      key: item.key === null || item.key === undefined ? "" : String(item.key),
      order: index,
      cmd: item.cmd === null || item.cmd === undefined ? "" : String(item.cmd),
      cmd_text: cmdLabel(item.cmd),
      mode: item.mode === null || item.mode === undefined ? "other" : String(item.mode),
      mode_text: modeLabel(item.mode),
      uid: item.uid === null || item.uid === undefined ? null : item.uid,
      name: item.name ? String(item.name) : "",
      found_at: Number(item.found_at) > 0 ? Number(item.found_at) : 0,
      time_text: clockText(item.found_at),
      power: item.power,
      count: ps.length,
      latest: latest !== "" && latest === String(item.key),
    };
  });
  return rows.sort((a, b) => (b.found_at - a.found_at) || (a.order - b.order));
}

/** 新快照到了该不该自动选中：当前没有选中（或选中的那条已经不在列表里）才跟最新的走。 */
export function autoKeyOf(rows, selectedKey) {
  const list = rows || [];
  if (!list.length) return "";
  const current = String(selectedKey === null || selectedKey === undefined ? "" : selectedKey);
  if (current && list.some((row) => row.key === current)) return "";
  const latest = list.find((row) => row.latest) || list[0];
  return latest.key;
}

// ---------------------------------------------------------------- 阵型代码

/**
 * 阵型代码行：`[{label, code, note}]`。
 * - 「记录原样代码」= `detail.code`（官方资源还没换算时里面可能是皮肤编号）；
 * - 「本体代码」= 加载官方配置后拿到的 `config.code_base`（推荐导入游戏的那一份）。
 * 没有代码就不出行，绝不拼假代码。
 */
export function codeRows(detail, config) {
  const out = [];
  const raw = detail && detail.code ? String(detail.code) : "";
  if (raw) {
    out.push({
      label: "记录原样代码",
      code: raw,
      note: detail && detail.base_applied
        ? "已按官方资源换算成本体编号"
        : "还没加载官方资源时，里面可能是皮肤编号（游戏导入时按本体匹配背包精灵）",
    });
  }
  const base = config && config.code_base ? String(config.code_base) : "";
  if (base) {
    out.push({
      label: "本体代码（官方资源换算）",
      code: base,
      note: base === raw ? "与记录原样代码相同" : "推荐导入游戏的那一份",
    });
  }
  return out;
}

// ---------------------------------------------------------------- 载入试用模拟器

/**
 * 详情 + 原始消息 → 试用模拟器右阵（敌方）Side，结构与 `store.setSide` / `normalizeSide` 一致。
 * `pvp.message` 原样放对手下行消息（uid/name/cf/cl），`names` 是记录里的名称表，
 * `label.scene` 固定「实时对手」；不带 `pvp.code`（右阵不是从阵型代码解出来的）。
 */
export function liveSide(detail, message) {
  const d = detail || {};
  const extra = d.extra || {};
  const name = d.name || (message && message.name) || "";
  // /api/live/detail 返回的 message 是 {uid,name,cf,cl}，**不带** 16_6_2 顶层的 bi；
  // 排位守阵的防御之力在 detail.extra.defense_buff（竞技场的 extra 没有这个键）。
  // 这里补进 message，后端 opponent_from_message 就能原样带进 pvp_input（不覆盖已有 bi/defense_buff）。
  const msg = Object.assign({}, message || {});
  const buff = extra.defense_buff;
  if (buff !== null && buff !== undefined && msg.defense_buff === undefined && msg.bi === undefined) {
    msg.defense_buff = Number(buff);
  }
  return {
    formation: d.formation || { ps: [], sc: {} },
    affix: Number.isInteger(extra.affix) ? extra.affix : 0,
    scene_plugins_off: [],
    scene_plugins_add: [],
    extras: {},
    pvp: {
      message: msg,
      names: d.names || {},
      uid: d.uid !== null && d.uid !== undefined ? d.uid : (msg.uid !== null && msg.uid !== undefined ? msg.uid : null),
      label: { player: name, scene: "实时对手" },
    },
  };
}

/** 下载文件名的安全片段：去掉路径分隔符与空格。 */
function safePart(text, fallback) {
  const value = String(text === null || text === undefined ? "" : text)
    .replace(/[\\/:*?"<>|\s]+/g, "_")
    .replace(/^_+|_+$/g, "");
  return value || fallback;
}

function stampText(seconds) {
  const value = Number(seconds);
  if (!Number.isFinite(value) || value <= 0) return "unknown";
  const date = new Date(value * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return date.getFullYear() + pad(date.getMonth() + 1) + pad(date.getDate())
    + "-" + pad(date.getHours()) + pad(date.getMinutes()) + pad(date.getSeconds());
}

/** 下载对手 JSON 的文件名：`live-<场景>-<玩家>-<收到时间>.json`。 */
export function downloadName(row) {
  const item = row || {};
  return "live-" + safePart(item.mode, "other") + "-" + safePart(item.name, "opponent")
    + "-" + stampText(item.found_at) + ".json";
}

// ---------------------------------------------------------------- 轮询

/**
 * 下一次拉 `/api/live/state` 的间隔（毫秒）：在听时每 1 秒，未开始/出错时放慢，
 * 只为了看见「从游戏侧或另一处开始/停止监听」这类变化。
 */
export function pollDelay(state) {
  const phase = state && state.phase;
  if (phase === "starting" || phase === "watching") return 1000;
  if (!state) return 2000;
  return 3000;
}
