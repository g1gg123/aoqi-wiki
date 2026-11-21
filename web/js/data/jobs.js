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

/** 刚跑完的任务在卡片里的横幅文案：退出码 0 才算「更新完成」，其他是失败、没写完成是中断。 */
export function doneText(job) {
  if (!job || !job.finished) return "更新中断（窗口被关掉或进程被结束），";
  const code = job.exit_code;
  if (code === 0) return "更新完成，";
  return "更新失败（退出码 " + (code === null || code === undefined ? "?" : code) + "），";
}
