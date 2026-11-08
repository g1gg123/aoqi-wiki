// 新精灵头像的自动检查与后台补齐（前端侧）：查 status → 满足条件才起一次 → 轮询 → 完成后无刷新换图。
//
// 判定口径与后端 `aoqi_sim/avatar_jobs.py` 完全一致（`checkReasons`/`autoDecision` 是后端纯函数的镜像，
// Node 自检直接用它们；**服务端 `status.auto` 才是权威**，这里只在前端没有那份数据时兜底）。
// 触发页面：#/（main.js）、#/sim（sim/home.js）、#/sim/edit（sim/editor.js）、#/data（data/home.js），
// 每页在 render 末尾调一次 `maybeStart()`；同一标签页只自动触发一次（模块标记 + sessionStorage），
// 服务端 6 小时冷却才是真正的节流。任何网络/接口失败都**不弹错**，只在状态行里写一句灰字。
import { MANIFEST_EVENT, onManifestReload, reloadManifest } from "./assets.js";
import { api } from "./api.js";
import { el, fill } from "./util.js";

export { MANIFEST_EVENT };

export const POLL_MS = 3000;                       // 运行中每 3 秒查一次（与更新数据页同频）
export const TRIED_KEY = "aoqi-avatar-sync-tried"; // 同一标签页只自动触发一次（服务端冷却才是权威）
const RUNNING = ["运行中", "等待提权"];
const OFF_VALUES = ["0", "false", "off", "no"];

// 模块状态：一次页面加载只自动起一次；定时器离开页面（hashchange）就停
let tried = false;
let started = false;
let pending = null;                                 // maybeStart 并发去重（同一拍重复调用只跑一次）
let timer = null;
let watching = false;
let tickHandler = null;
let doneHandler = null;
let lastDone = null;

function intOf(value) {
  if (value === null || value === undefined || value === "") return null;
  const number = Number(value);
  return Number.isFinite(number) ? Math.trunc(number) : null;
}

function message(err) {
  return err && err.message ? err.message : String(err);
}

/** 任务 id 是否还在跑（`运行中` / `等待提权`）。 */
export function jobRunning(job) {
  return !!(job && RUNNING.includes(job.state));
}

/** status 里的当前任务（`status.job`，或直接传一条任务状态）。 */
export function jobOf(status) {
  const body = status || {};
  if (body.job) return body.job;
  return body.job_id ? body : null;
}

/** 与后端 `avatar_jobs.check_reasons` 同口径的中文原因列表（空 = 没看出缺口）。 */
export function checkReasons(status) {
  const state = status || {};
  const manifest = state.manifest || null;
  const local = state.local || {};
  const report = state.report || null;
  if (!manifest) return ["还没有头像清单（manifest.json 读不到）：需要跑一次补齐"];
  const reasons = [];
  if (local.versiondata_is_newer) {
    reasons.push("本地官方清单比头像清单新（" + (manifest.manifest_name || "—") + " → "
      + (local.versiondata || "—") + "），还没检查过");
  }
  const verdict = (report && report.verdict) || {};
  const newCandidates = intOf(verdict.new_candidates);
  const exitCode = intOf(report && report.exit_code);
  if (report && newCandidates !== null && newCandidates > 0 && exitCode !== null && exitCode !== 0) {
    reasons.push("上次检查发现 " + newCandidates + " 只新精灵但没补齐（退出码 " + exitCode + "）");
  }
  if (!report && local.versiondata && manifest.manifest_name === local.versiondata) {
    reasons.push("还没跑过检查");
  }
  return reasons;
}

/** 与后端 `avatar_jobs.auto_decision` 同口径：要不要现在起一次。 */
export function autoDecision(status, enabled) {
  const state = status || {};
  const renderer = !!(state.renderer && state.renderer.jar);
  const job = jobOf(state);
  const running = jobRunning(job);
  const cooldown = state.cooldown || {};
  const reasons = checkReasons(state);
  return {
    should_start: !!(enabled && renderer && !running && !cooldown.active && reasons.length),
    enabled: !!enabled,
    renderer,
    running,
    cooldown,
    reasons,
  };
}

/** 服务端给的 `status.auto` 优先；没有那份数据时按本地镜像判（例如自检、老后端）。 */
function decisionOf(status) {
  const auto = (status && status.auto) || null;
  if (auto && typeof auto.should_start === "boolean") return auto;
  return autoDecision(status, true);
}

async function callStatus(opts) {
  const call = (opts && opts.api) || api;
  return call.avatarStatus();
}

/** 查一次 status（`api.avatarStatus()` 的薄封装，自检可注入别的 api）。 */
export async function status(opts) {
  return callStatus(opts);
}

function defaultStorage() {
  try {
    if (typeof window !== "undefined" && window && window.sessionStorage) return window.sessionStorage;
  } catch (err) { /* 隐私模式禁用 storage：只影响去重，不影响功能 */ }
  return null;
}

function alreadyTried(store) {
  try {
    return !!(store && store.getItem(TRIED_KEY));
  } catch (err) {
    return false;
  }
}

function markTried(store) {
  try {
    if (store) store.setItem(TRIED_KEY, "1");
  } catch (err) { /* 存不下就不存：服务端冷却仍会拦住 */ }
}

function startPolling() {
  if (timer || typeof setInterval !== "function") return;
  if (typeof window !== "undefined" && window && typeof window.addEventListener === "function" && !watching) {
    watching = true;
    window.addEventListener("hashchange", stop);
  }
  timer = setInterval(() => { poll(tickHandler).catch(() => {}); }, POLL_MS);
}

/**
 * 打开页面时的自动检查：查 status → 判 → 满足条件才 POST 起一次。
 *
 * 返回 `{started, status, job, decision, error}`；任何失败都**不抛错**（调用方 `.catch` 只是兜底）。
 * `opts`：`api`（注入接口）、`storage`（注入 sessionStorage）、`onTick`（运行中每拍回调任务）、
 * `onDone`（完成回调 `{job, status, manifest}`）、`poll:false`（不自动起轮询，自检用）。
 */
export async function maybeStart(opts) {
  if (pending) return pending;
  const o = opts || {};
  pending = attemptStart(o).finally(() => { pending = null; });
  return pending;
}

async function attemptStart(o) {
  if (o.onTick) tickHandler = o.onTick;
  if (o.onDone) doneHandler = o.onDone;
  const store = o.storage || defaultStorage();
  const already = tried || started || alreadyTried(store);
  let st = null;
  try {
    st = await callStatus(o);
  } catch (err) {
    return { started: false, status: null, job: null, decision: null, error: err };
  }
  if (jobRunning(jobOf(st)) && o.poll !== false) startPolling();   // 别处起的任务：本页也跟着跟进度
  if (already) return { started: false, status: st, job: jobOf(st), decision: null };
  tried = true;
  const decision = decisionOf(st);
  if (!decision.should_start) return { started: false, status: st, job: jobOf(st), decision };
  started = true;
  try {
    const job = await callStart(o);
    markTried(store);
    if (o.poll !== false) startPolling();
    return { started: true, status: st, job, decision };
  } catch (err) {
    return { started: false, status: st, job: null, decision, error: err };
  }
}

async function callStart(opts) {
  const call = (opts && opts.api) || api;
  return call.avatarSyncStart({ force: false });
}

/**
 * 查一次运行状态；还在跑返回 null，跑完了返回 `{job, status, manifest}`。
 *
 * 完成（`已结束`）时内部做两件事：再查一次 status（拿报告的 `rendered/new_candidates`）、
 * `reloadManifest()`（重读清单并派发 `aoqi:manifest-reload` → 页面就地重绘换图）。
 */
export async function poll(onTick, opts) {
  const o = opts || {};
  const call = o.api || api;
  let job = null;
  try {
    job = await call.avatarSync(o.jobId);
  } catch (err) {
    return { job: null, status: null, manifest: null, error: err };
  }
  if (typeof onTick === "function") onTick(job);
  if (jobRunning(job)) return null;
  stop();
  let fresh = null;
  let detail = null;
  if (job && job.state === "已结束") {
    try { fresh = await call.avatarStatus(); } catch (err) { fresh = null; }
    try { detail = await reloadManifest(); } catch (err) { detail = null; }
  }
  lastDone = { job, status: fresh, manifest: detail };
  if (typeof doneHandler === "function") doneHandler(lastDone);
  return lastDone;
}

/**
 * 一行中文状态（`.asset-sync`）：同步中 / 刚完成 / 失败 / 自动关闭；没有要说的话返回 null。
 *
 * `banner(root, status, opts)`：给了 `root` 就整块换掉它的子节点（`util.fill`，不把 null 插成文字）。
 * `opts.done` 是 finished 的 `gap`（报告的 `rendered/new_candidates`），`opts.note` 是自定义一句灰字。
 */
export function banner(root, statusText, opts) {
  const node = bannerNode(statusText, opts || {});
  if (root) fill(root, node);
  return node;
}

function bannerNode(statusText, o) {
  const body = statusText || {};
  const job = jobOf(body);
  const cooldown = body.cooldown || (body.auto && body.auto.cooldown) || {};
  const hoursValue = Number(cooldown.hours);
  const hours = Number.isFinite(hoursValue) && hoursValue > 0 ? hoursValue : null;
  const retry = hours === null ? "冷却已关闭，可随时手动重试" : hours + " 小时后自动重试";
  if (jobRunning(job)) {
    const progress = job.progress || {};
    const total = intOf(progress.total);
    const done = intOf(progress.done) || 0;
    const text = total
      ? "正在后台补齐头像（" + done + "/" + total + "）…这一页不用刷新"
      : "正在后台检查新精灵头像…这一页不用刷新";
    return el("div", { class: "asset-sync is-busy", "aria-live": "polite" }, text);
  }
  if (job && job.state === "失败") {
    const code = job.exit_code;
    return el("div", { class: "asset-sync is-error", "aria-live": "polite" },
      "补齐头像失败：" + (job.error || "未知原因")
      + "（退出码 " + (code === null || code === undefined ? "—" : code) + "）。旧头像照常显示；"
      + retry,
      "　", el("a", { href: "#/data" }, "查看日志"));
  }
  if (o.done) {
    const rendered = intOf(o.done.rendered);
    const added = intOf(o.done.new_candidates);
    const text = rendered !== null && rendered > 0
      ? "已补齐 " + rendered + " 张头像" + (added ? "（新增 " + added + " 只精灵）" : "") + "，已就地换图"
      : "检查完成：没有新精灵，无需换图";
    return el("div", { class: "asset-sync is-done", "aria-live": "polite" }, text);
  }
  const auto = body.auto || {};
  // 「自动补齐已关闭」只在更新数据页显示（规格 §6：别的页面不显示这类状态行）
  if (auto.enabled === false && o.showOff) {
    return el("div", { class: "asset-sync" }, "自动补齐已关闭（AOQI_AVATAR_AUTO_SYNC=0）；可在下方手动补齐");
  }
  if (o.note) return el("div", { class: "asset-sync" }, String(o.note));
  return null;
}

/** 「这 N 只官方确实没有头像」一句（只在更新数据页显示）；没有就返回 null。 */
export function absentText(status) {
  const gap = (status && status.gap) || {};
  const ids = Array.isArray(gap.absent_race_ids) ? gap.absent_race_ids : null;
  if (!ids || !ids.length) return null;
  const total = intOf(gap.absent_race_total) || ids.length;
  const more = total > ids.length ? "…共 " + total + " 只" : "";
  return "这 " + total + " 只官方确实没有头像：" + ids.join("、") + more + "（不是没检查到）";
}

/** 头像覆盖率一行（更新数据页卡片用）：`索引/候选`。 */
export function coverageText(status) {
  const manifest = (status && status.manifest) || null;
  if (!manifest) return "还没有头像清单（manifest.json 读不到）";
  const index = intOf(manifest.index) || 0;
  const candidates = intOf(manifest.candidates) || index;
  const percent = candidates ? (index / candidates * 100).toFixed(1) + "%" : "—";
  return "头像覆盖 " + index + "/" + candidates + "（" + percent + "）；清单生成于 "
    + (manifest.generated_at || "—");
}

/**
 * 页面级监听：清单重新加载后就地重绘；容器已离开文档（切页面）时自动退订。
 *
 * 页面只要在 render 末尾 `onPageManifestReload(c, redraw)` 一行，就接上了「无刷新换图」。
 */
export function onPageManifestReload(root, redraw) {
  const off = onManifestReload(() => {
    if (root && typeof root.isConnected === "boolean" && !root.isConnected) { off(); return; }
    redraw();
  });
  return off;
}

/** 停掉轮询（离开页面 / 自检用）；幂等。 */
export function stop() {
  if (timer) {
    if (typeof clearInterval === "function") clearInterval(timer);
    timer = null;
  }
  if (watching && typeof window !== "undefined" && window && typeof window.removeEventListener === "function") {
    window.removeEventListener("hashchange", stop);
  }
  watching = false;
}

/** 自检用：清掉模块状态（去重标记、定时器、回调、最近一次完成结果）。 */
export function resetForTests() {
  stop();
  tried = false;
  started = false;
  pending = null;
  tickHandler = null;
  doneHandler = null;
  lastDone = null;
}

/** 最近一次完成结果（`{job, status, manifest}`）；没跑完过是 null。 */
export function lastFinished() {
  return lastDone;
}

/** 自检 / 诊断用：当前模块状态快照（只读副本）。 */
export function state() {
  return { tried, started, polling: !!timer, watching };
}
