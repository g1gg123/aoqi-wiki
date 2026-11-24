// 新精灵检测与一键自动建模（前端侧）：缺口摘要、可自动建模判定、页面提示条与 3 秒轻量轮询。
//
// 纯函数（gapCounts / gapRows / canStartBuild / bannerState / buildSummaryText）不碰 DOM 与网络，
// 由 Node 自检（web/js/model-sync.selftest.mjs）直接单测；mountModelBanner 是页面挂载控制器，
// #/sim 与 #/sim/edit 各挂一个，对标 avatar-sync.js 的 banner / maybeStart 用法。
//
// 口径：
// - 任务状态词与后端 aoqi_sim/model_jobs 一致：只有「运行中」「启动中」算在跑
//   （建模任务不需要管理员，后端把「等待提权」改叫「启动中」）；
// - 缺口明细读 status.scan.gaps（status_summary 追加的字段），数字读 status.scan.state；
// - 未知字段保留 null（不伪造 0），页面用 util.fmt 显示成「—」；
// - 热重载版本 status.reload.version 每次成功重载 +1（服务启动后累计）。
import { api } from "./api.js";
import { el, fill } from "./util.js";

// 运行中每 3 秒查一次（与更新数据页、头像补齐同频）
export const POLL_MS = 3000;
// 在跑的任务状态（后端 model_jobs.RUNNING_STATES 的镜像）
export const RUNNING_STATES = ["运行中", "启动中"];
// 提示条链接目标（扫描进度、缺口处理都在更新数据页）
export const DATA_HREF = "#/data";
// 退出码 → 中文（与 aoqi_sim/model_sync.EXIT_TEXT 一致；失败时页面要说清「已回滚」）
export const EXIT_TEXT = {
  0: "完成",
  1: "未预期异常",
  2: "前置条件不满足",
  3: "写面越界（已回滚）",
  4: "已有任务在跑",
  5: "官方资源不可用",
  6: "门禁校验不通过（已回滚）",
  7: "dsh 执行失败或超时",
};

function intOf(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  if (!Number.isFinite(number)) return null;
  return Math.trunc(number);
}

function strOf(value) {
  if (typeof value !== "string") return null;
  const text = value.trim();
  return text ? text : null;
}

function listOf(value) {
  return Array.isArray(value) ? value : [];
}

function message(err) {
  return err && err.message ? err.message : String(err);
}

/** 任务是否还在跑（运行中 / 启动中）。 */
export function jobRunning(job) {
  return !!(job && RUNNING_STATES.includes(job.state));
}

/** 当前在跑的建模任务：status.running 优先，其次在 status.jobs 里找第一条在跑的。 */
export function runningJob(status) {
  const body = status || {};
  if (jobRunning(body.running)) return body.running;
  for (const job of listOf(body.jobs)) {
    if (jobRunning(job)) return job;
  }
  return null;
}

/** 覆盖与缺口数字（缺什么就 null，绝不拿 0 冒充「没有缺口」）。 */
export function gapCounts(status) {
  const scan = (status || {}).scan || {};
  const state = scan.state && typeof scan.state === "object" ? scan.state : null;
  const report = scan.report && typeof scan.report === "object" ? scan.report : null;
  const pick = (key) => {
    const fromState = state ? intOf(state[key]) : null;
    if (fromState !== null) return fromState;
    return report ? intOf(report[key]) : null;
  };
  const addedOf = (source) => {
    if (!source || !Array.isArray(source.added_races)) return null;
    return source.added_races.length;
  };
  const addedCount = addedOf(state) !== null ? addedOf(state) : addedOf(report);
  const offline = state && typeof state.offline_fallback === "boolean"
    ? state.offline_fallback
    : (report && typeof report.offline_fallback === "boolean" ? report.offline_fallback : null);
  return {
    known: Boolean(scan.known || state || report),
    total: pick("total"),
    covered: pick("covered"),
    partial: pick("partial"),
    unmodeled: pick("unmodeled"),
    // 后端的键是 auto_candidates / manual_only（数字）；和 scan.gaps 里的同名数组不是一层
    autoCount: pick("auto_candidates"),
    manualCount: pick("manual_only"),
    addedCount,
    version: (state && strOf(state.version)) || (report && strOf(report.version)) || null,
    checkedAt: (state && strOf(state.checked_at)) || (report && strOf(report.checked_at)) || null,
    offlineFallback: offline,
  };
}

/** 一只精灵的缺口条目 → 一行可读展示（raceId / 名称 / 品质 / NEW 标 / 中文摘要）。 */
function rowOf(item, kind) {
  const data = item && typeof item === "object" ? item : {};
  const raceId = intOf(data.race_id);
  const name = strOf(data.name) || (raceId === null ? "未知精灵" : "#" + raceId);
  const quality = strOf(data.quality) || "—";
  const isNew = data.is_new === true;
  if (kind === "auto") {
    return { raceId, name, quality, isNew, kind, summary: autoSummary(data),
      details: listOf(data.clauses).map((text) => String(text)) };
  }
  return { raceId, name, quality, isNew, kind, summary: manualSummary(data),
    details: listOf(data.reasons).map((text) => String(text)) };
}

/** 可自动建模的缺口摘要：「未建模子句 2 条、缺词条：光影轮回之门、缺英雄技 307690」。 */
function autoSummary(data) {
  const parts = [];
  const clauses = listOf(data.clauses);
  if (clauses.length) parts.push("未建模子句 " + clauses.length + " 条");
  const entries = listOf(data.entries).map((entry) => String(entry)).filter((entry) => entry.trim());
  if (entries.length) parts.push("缺词条：" + entries.join("、"));
  const hero = listOf(data.hero_gaps)
    .map((item) => intOf(item && item.skill_id))
    .filter((skillId) => skillId !== null);
  if (hero.length) parts.push("缺英雄技 " + hero.join("、"));
  return parts.length ? parts.join("、") : "有未建模技能";
}

/** 需人工处理的缺口摘要（元素技 / 通灵技 / 龙尊专属技能）。 */
function manualSummary(data) {
  const parts = [];
  if (listOf(data.element_gaps).length) parts.push("元素技需人工登记");
  if (listOf(data.psychic_gaps).length) parts.push("通灵技需人工补规则");
  if (listOf(data.almighty_gaps).length) parts.push("龙尊专属技能需人工支持");
  if (parts.length) return parts.join("；");
  const reasons = listOf(data.reasons).map((text) => String(text)).filter((text) => text.trim());
  return reasons.length ? reasons[0] : "需要人工处理";
}

/** status.scan.gaps 的两张清单 → 展示行（auto 在前、manual 在后；没有明细返回空数组）。 */
export function gapRows(status) {
  const gaps = ((status || {}).scan || {}).gaps;
  const table = gaps && typeof gaps === "object" ? gaps : {};
  const rows = [];
  for (const item of listOf(table.auto_candidates)) rows.push(rowOf(item, "auto"));
  for (const item of listOf(table.manual_only)) rows.push(rowOf(item, "manual"));
  return rows;
}

/** 现在能不能点「一键自动建模」：给 {ok, reason}（reason 是给人看的中文禁用原因）。 */
export function canStartBuild(status) {
  const body = status || {};
  const running = runningJob(body);
  if (running) {
    return { ok: false, reason: "已有建模任务在运行（" + (running.job_id || "—") + "），等它结束再点" };
  }
  const dsh = body.dsh && typeof body.dsh === "object" ? body.dsh : {};
  if (dsh.available !== true) {
    return { ok: false, reason: strOf(dsh.reason) || "本机没有可用的 dsh，不能自动建模" };
  }
  const counts = gapCounts(body);
  if (counts.autoCount === null) {
    return { ok: false, reason: "还没有扫描过：先点『立即扫描新精灵』" };
  }
  if (counts.autoCount <= 0) {
    return {
      ok: false,
      reason: counts.manualCount !== null && counts.manualCount > 0
        ? "没有可一键自动建模的缺口（剩下的都需要人工处理）"
        : "没有需要建模的新精灵（全部已覆盖）",
    };
  }
  return { ok: true, reason: null };
}

/** 上次 build 成功且有变更（新增或修改了插件文件）。 */
function buildSucceededWithChanges(lastBuild) {
  if (!lastBuild || typeof lastBuild !== "object") return false;
  if (intOf(lastBuild.exit_code) !== 0) return false;
  const added = listOf(lastBuild.added_files).length;
  const modified = listOf(lastBuild.modified_files).length;
  return Boolean(lastBuild.changed || added || modified);
}

/** 缺口涉及的精灵只数（同一只可同时出现在两边，按 raceId 去重）。 */
function gapRaceCount(status, rows) {
  const ids = new Set();
  let unknown = 0;
  for (const row of rows) {
    if (row.raceId === null) unknown += 1;
    else ids.add(row.raceId);
  }
  if (ids.size || unknown) return ids.size + unknown;
  // 旧后端没有明细（rows 为空）时按计数兜底：同一只两边都出现的情况取较大值更保守
  const counts = gapCounts(status);
  return Math.max(counts.autoCount || 0, counts.manualCount || 0);
}

/**
 * 模拟页那一行提示条的状态：null = 没有要说的话（不占位置）。
 *
 * 返回 {tone, text, linkHref, linkText, reloaded}：
 * - 运行中：tone="info"，文案取后端 running.text（「正在扫描建模缺口…」之类），链接去 #/data 看进度；
 * - 刚完成热重载：tone="ok"，reloaded=true（同一版本号只提示一次，见 mountModelBanner）；
 * - 有缺口：tone="warn"，说清几只、其中几只可一键自动建模；
 * - 全部已覆盖且无在跑任务：null（零噪音）。
 *
 * prevReloadVersion 传「上一次看到的版本」（null = 第一次看，不算「刚完成」）。
 */
export function bannerState(status, prevReloadVersion) {
  const body = status || {};
  const running = runningJob(body);
  if (running) {
    const text = strOf(running.text)
      || (running.state === "启动中" ? "正在启动自动建模任务…" : "正在扫描建模缺口…");
    return { tone: "info", text, linkHref: DATA_HREF, linkText: "查看进度", reloaded: false };
  }
  const reload = body.reload && typeof body.reload === "object" ? body.reload : {};
  const version = intOf(reload.version);
  const previous = intOf(prevReloadVersion);
  if (version !== null && previous !== null && version > previous
      && buildSucceededWithChanges(body.last_build)) {
    return {
      tone: "ok",
      text: "新精灵插件已热加载进模拟器（待验证），可以直接布阵试用",
      linkHref: null,
      linkText: null,
      reloaded: true,
    };
  }
  const counts = gapCounts(body);
  const rows = gapRows(body);
  const autoCount = counts.autoCount;
  const manualCount = counts.manualCount;
  const hasAuto = autoCount !== null && autoCount > 0;
  const hasManual = manualCount !== null && manualCount > 0;
  if (hasAuto) {
    const total = gapRaceCount(body, rows);
    return {
      tone: "warn",
      text: "发现 " + total + " 只精灵存在未建模技能（其中 " + autoCount + " 只可一键自动建模）",
      linkHref: DATA_HREF,
      linkText: "去更新数据页处理",
      reloaded: false,
    };
  }
  if (hasManual) {
    // 模拟页顶部提示条只对「新增精灵的需人工缺口」告警；历史遗留人工项在 #/data 卡片展示，不在模拟页常驻打扰
    const newManual = rows.filter((row) => row.kind === "manual" && row.isNew);
    if (newManual.length > 0) {
      return {
        tone: "warn",
        text: "发现 " + newManual.length + " 只新增精灵存在未建模技能（需要人工处理）",
        linkHref: DATA_HREF,
        linkText: "去更新数据页处理",
        reloaded: false,
      };
    }
  }
  return null;
}

/** 门禁结果一句中文（写面 / 静态 / 回归 / 覆盖率）。 */
function gateText(gates) {
  if (!gates || typeof gates !== "object") return "";
  const labels = [["scope", "写面"], ["static", "静态"], ["pytest", "回归"], ["coverage", "覆盖率"]];
  const parts = [];
  for (const [key, label] of labels) {
    if (gates[key] === true) parts.push(label + "通过");
    else if (gates[key] === false) parts.push(label + "未通过");
  }
  return parts.join("、");
}

/**
 * 最近一次建模任务 → 一句中文摘要（没有任务返回 null）。
 *
 * 含：完成/失败与回滚原因（退出码口径）、新增与修改的「待验证」文件数、门禁结果、DSH 会话 ID。
 */
export function buildSummaryText(lastBuild) {
  if (!lastBuild || typeof lastBuild !== "object") return null;
  const code = intOf(lastBuild.exit_code);
  const added = listOf(lastBuild.added_files);
  const modified = listOf(lastBuild.modified_files);
  const gates = gateText(lastBuild.gates);
  const session = strOf(lastBuild.dsh_session_id);
  if (code === 0) {
    const files = [];
    if (added.length) files.push("新增 " + added.length + " 个");
    if (modified.length) files.push("修改 " + modified.length + " 个");
    return "建模完成"
      + (files.length ? "：" + files.join("、") + "「待验证」插件" : "：没有新增或修改（缺口可能都需要人工处理）")
      + (gates ? "；门禁 " + gates : "")
      + (session ? "；DSH 会话 " + session : "");
  }
  const reason = EXIT_TEXT[code] || (code === null ? "状态未知" : "退出码 " + code);
  const error = strOf(lastBuild.error);
  return "建模未完成：" + reason + (error ? "（" + error + "）" : "")
    + (session ? "；DSH 会话 " + session : "");
}

/** bannerState 的结果 → 一行 .asset-sync（null 返回 null；给了 root 就换掉它的子节点）。 */
export function banner(root, state) {
  const node = bannerNode(state);
  if (root) fill(root, node);
  return node;
}

function bannerNode(state) {
  if (!state) return null;
  const classes = {
    info: "asset-sync is-busy",
    warn: "asset-sync is-warn",
    ok: "asset-sync is-done",
    err: "asset-sync is-error",
  };
  const link = state.linkHref
    ? el("a", { href: state.linkHref }, state.linkText || "查看")
    : null;
  return el("div", { class: classes[state.tone] || "asset-sync", "aria-live": "polite" },
    state.text || "", link ? "　" : null, link);
}

/**
 * 页面挂载控制器（#/sim、#/sim/edit 各一个）：首次拉一次状态 → 渲染一行提示条；
 * 任务在跑就每 3 秒轮询（结束即停）；页面切换（hashchange）或 dispose() 时清掉定时器；
 * 热重载版本相比页面打开时增大且给了 onReload，就触发一次（同一版本号不重复）。
 *
 * opts：api（注入接口）、onReload(status)、poll:false（不轮询）、
 *       setInterval / clearInterval（自检注入假定时器，零真实定时器）。
 * 返回 {ready, dispose, refresh, polling, status}。
 */
export function mountModelBanner(container, opts) {
  const o = opts || {};
  const call = o.api || api;
  const setTimer = typeof o.setInterval === "function" ? o.setInterval
    : (typeof setInterval === "function" ? setInterval : null);
  const clearTimer = typeof o.clearInterval === "function" ? o.clearInterval
    : (typeof clearInterval === "function" ? clearInterval : null);
  const win = typeof window !== "undefined" && window ? window : null;
  let timer = null;
  let watching = false;
  let disposed = false;
  let baseVersion = null;      // 打开页面时看到的版本（onReload 的门槛）
  let seenVersion = null;      // 上一次渲染看到的版本（「刚完成」只提示一次）
  let reloadedVersion = null;  // 已经触发过 onReload 的版本（同一版本不重复）
  let lastStatus = null;

  function stopPolling() {
    if (timer !== null && typeof clearTimer === "function") clearTimer(timer);
    timer = null;
  }

  function stop() {
    stopPolling();
    if (watching && win && typeof win.removeEventListener === "function") {
      win.removeEventListener("hashchange", dispose);
    }
    watching = false;
  }

  function dispose() {
    disposed = true;
    stop();
  }

  function watchPage() {
    if (watching || !win || typeof win.addEventListener !== "function") return;
    watching = true;
    win.addEventListener("hashchange", dispose);
  }

  function fireReload(status) {
    const version = intOf((status || {}).reload && status.reload.version);
    if (version === null) return;
    if (baseVersion === null) { baseVersion = version; return; }
    if (version <= baseVersion) return;
    baseVersion = version;
    if (reloadedVersion === version) return;
    reloadedVersion = version;
    if (typeof o.onReload === "function") {
      try {
        o.onReload(status);
      } catch (err) {
        // 页面回调失败（例如图鉴重拉挂了）不影响提示条本身
      }
    }
  }

  function render(status) {
    const node = bannerNode(bannerState(status, seenVersion));
    if (container) fill(container, node);
    const version = intOf(((status || {}).reload || {}).version);
    if (version !== null) seenVersion = version;
  }

  function failText(err) {
    if (container) {
      fill(container, el("div", { class: "asset-sync is-muted" },
        "读取新精灵状态失败：" + message(err) + "（模拟页照常可用）"));
    }
  }

  function startPolling() {
    if (disposed || timer !== null || o.poll === false || typeof setTimer !== "function") return;
    watchPage();
    timer = setTimer(() => { refresh().catch(() => {}); }, POLL_MS);
  }

  async function refresh() {
    if (disposed) return null;
    let status = null;
    try {
      status = await call.modelStatus();
    } catch (err) {
      if (!disposed && !lastStatus) failText(err);
      return null;
    }
    if (disposed) return null;
    if (status && status.error && !lastStatus) { failText(status.error); return null; }
    lastStatus = status;
    fireReload(status);
    render(status);
    if (runningJob(status)) startPolling();
    else stopPolling();
    return status;
  }

  watchPage();
  const ready = refresh();
  return {
    ready,
    dispose,
    refresh,
    polling: () => timer !== null,
    status: () => lastStatus,
  };
}
