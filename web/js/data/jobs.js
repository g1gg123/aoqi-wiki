// 更新数据页（#/data）的纯函数与文案：两个抓包工具的请求体、合并后的任务列表、工具名。
// 守阵那侧的种类表、表单校验与状态文案沿用 web/js/arena/data.js
// （jobRequest / jobStateText / jobSummary / formatTime），这里只加背包更新与两工具合并的部分。
export const TOOLS = { arena: "守阵抓取", roster: "背包更新" };

/** 工具中文名（拿不到就用原键）。 */
export function toolText(tool) {
  return TOOLS[tool] || String(tool || "");
}

// 守阵抓取前的提醒（原文照规格 A4）：提权与游戏状态都由用户确认，网页不能替用户点 UAC。
export const ARENA_HINT = "开始前请确认：游戏已登录并停在大厅、窗口不要最小化；建议先重启 Air奥奇传说 / My登录器。"
  + "点开始后会弹出 Windows 管理员确认（UAC），请点『是』。全量约 35–50 分钟，期间可继续用电脑。";

// 背包/仓库更新前的提醒：这条要在可见的控制台窗口里按回车，所以窗口不会最小化。
export const ROSTER_HINT = "点开始后会弹出 Windows 管理员确认（UAC），请点『是』；"
  + "随后会打开一个控制台窗口（不要关掉、不要最小化）：可以在里面重新登录游戏刷新背包，"
  + "或打开精灵仓库逐只点开要读取的精灵（不用重新登录），完成后在窗口里按回车停止抓包并解析。"
  + "默认并入已有导出：这次没抓到的精灵会保留。";

/** 背包更新表单值 → 请求体；阵型代码留空就只更新精灵（不解析阵位），格式不对返回 `{ error }`。 */
export function rosterRequest(form) {
  const values = form || {};
  const body = { kind: "roster" };
  const code = String(values.code === null || values.code === undefined ? "" : values.code).trim();
  if (!code) return body;
  if (!code.startsWith("AQ") || !code.endsWith("LEGEND")) {
    return { error: "阵型代码应以 AQ 开头、LEGEND 结尾（留空则只更新精灵，不解析阵位）" };
  }
  body.code = code;
  return body;
}

/**
 * 两个工具的任务列表 → 一行一条（带 `tool`），按开始时间倒序。
 * `groups` 每项是 `{tool, kinds, jobs, running}`（后端 `/api/{arena,roster}/jobs` 的返回）。
 */
export function mergeJobs(groups) {
  const rows = [];
  for (const group of groups || []) {
    for (const job of (group && group.jobs) || []) {
      rows.push({ tool: group.tool, kinds: (group && group.kinds) || {}, job });
    }
  }
  return rows.sort((a, b) => (Number(b.job.started) || 0) - (Number(a.job.started) || 0)
    || String(a.job.job_id || "").localeCompare(String(b.job.job_id || "")));
}

/** 正在跑的任务（两个工具里第一条「运行中/等待提权」）→ `{tool, kinds, job}`；没有就返回 null。 */
export function runningOf(groups) {
  for (const group of groups || []) {
    if (group && group.running) {
      return { tool: group.tool, kinds: group.kinds || {}, job: group.running };
    }
  }
  return null;
}


/** 内存自动同步状态 -> 卡片视图（纯函数，不读 DOM）。phase 六种固定取值，文案与按钮标签集中这里。 */
export const ROSTER_LIVE_PHASES = {
  stopped: "已暂停", waiting_game: "等待游戏启动", watching: "监听中", scanning: "扫描中",
  unsupported: "当前平台不支持", error: "同步异常"
};

export function rosterLiveView(state) {
  const st = state && typeof state === "object" ? state : {};
  const phase = ROSTER_LIVE_PHASES[st.phase] ? st.phase : "stopped";
  const running = phase === "watching" || phase === "waiting_game" || phase === "scanning";
  const title = (st.window_title || "") + (st.pid ? "（PID " + st.pid + "）" : "");
  return {
    phase,
    label: ROSTER_LIVE_PHASES[phase],
    running,
    supported: st.supported !== false,
    pidText: title || "未附着游戏进程",
    countText: (st.roster_count === null || st.roster_count === undefined ? "—" : st.roster_count)
      + " 只" + (st.warehouse_pending_count ? "（仓库待点开灵初 " + st.warehouse_pending_count + " 只）" : ""),
    lastSyncText: st.last_sync_at || st.roster_generated_at || "—",
    summaryText: st.last_summary || "尚未同步到新数据（打开游戏后自动更新背包，仓库精灵点开看过即同步详情）。",
    notes: Array.isArray(st.notes) ? st.notes.slice() : [],
    errorText: st.error || "",
    toggleLabel: running ? "暂停同步" : "开启自动同步",
  };
}

/** 快扫结果 -> 就地提示文案（推荐页横幅按钮共用；reason=no_game 走规格原文）。 */
export function rosterLiveScanText(result) {
  if (!result || typeof result !== "object") return "从游戏内存刷新失败：没有返回结果（请确认本地服务正在运行）。";
  if (result.reason === "no_game") return "未检测到运行中的游戏窗口，请先打开 Air/My 奥奇后再点刷新。";
  if (result.reason === "timeout") return "内存快扫超时（3 秒内没有扫完），请确认游戏窗口没有最小化后再试一次。";
  if (result.ok === false) {
    const err = result.error || (result.state && result.state.error) || "未知错误";
    return "从游戏内存刷新失败：" + err;
  }
  const st = result.state || {};
  const when = st.last_sync_at || st.roster_generated_at || "刚刚";
  const summary = st.last_summary || "已从游戏内存同步最新背包。";
  return "已刷新（" + when + "）：" + summary;
}

/** 刚跑完的任务在卡片里的横幅文案：退出码 0 才算「更新完成」，其他是失败、没写完成是中断。 */
export function doneText(job) {
  if (!job || !job.finished) return "更新中断（窗口被关掉或进程被结束），";
  const code = job.exit_code;
  if (code === 0) return "更新完成，";
  return "更新失败（退出码 " + (code === null || code === undefined ? "?" : code) + "），";
}
