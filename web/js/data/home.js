// 更新数据页（#/data）：网页发起本机抓包，更新排行榜守阵数据与背包/仓库灵初精灵数据。
// 两张工具卡都常驻展开；两个工具都用 pktmon（全局只有一个抓包会话），所以任一任务在跑时
// 两个「开始」按钮都禁用，后端也会跨两个任务目录再判一次。
// 页面不加载官方资源：只看任务状态与日志尾部，数据本身在各自的页面里看。
import { api } from "../api.js";
import { el, fill, fmt, keyActivate, showError } from "../util.js";
import { getManifest, onManifestReload, statusText } from "../assets.js";
import { absentText, coverageText, maybeStart } from "../avatar-sync.js";
import * as modelSync from "../model-sync.js";
import { formatTime, jobRequest, jobStateText, jobSummary } from "../arena/data.js";
import { ARENA_HINT, ROSTER_HINT, doneText, mergeJobs, rosterLiveScanText, rosterLiveView, rosterRequest, runningOf, toolText } from "./jobs.js";

const AVATAR_RUNNING = ["运行中", "等待提权"];

function hoursText(hours) {
  const value = Number(hours);
  if (!Number.isFinite(value) || value <= 0) return "冷却已关闭";
  return (Number.isInteger(value) ? String(value) : String(value)) + " 小时";
}

const ONLY_OPTIONS = [["", "全部（经典+传奇+排位）"], ["classic", "只扫经典"],
  ["legend", "只扫传奇"], ["paiwei", "只扫排位"]];

const CLIENT_OPTIONS = [["", "自动识别（My/Air）"], ["Air奥奇传说", "Air奥奇传说"],
  ["My奥奇传说Pro", "My奥奇传说Pro"]];

// 还在跑时补一句：UAC 还没点、或背包更新在等你操作（原文照两个工具的交互方式）
const WAITING_HINT = "还没弹出 UAC 就在 Windows 的确认框里点『是』；"
  + "背包更新的控制台窗口里会让你重新登录游戏或点开仓库精灵，完成后在那个窗口按回车。";

// 轮询句柄与「离开页面就停」的监听都是模块级的：切页面后旧页面不许继续拉接口
let timer = null;
let watch = null;

function stopPolling() {
  if (timer) { clearInterval(timer); timer = null; }
  if (watch) { window.removeEventListener("hashchange", watch); watch = null; }
}

const message = (err) => (err && err.message ? err.message : err);

export async function render(c) {
  stopPolling();

  c.append(el("h2", {}, "更新数据　", el("a", { href: "#/" }, "← 返回查看器"),
    el("span", { class: "muted" }, "　触发本机抓包：排行榜守阵、背包与仓库灵初精灵")));
  c.append(el("div", { class: "notice" },
    el("div", {}, "守阵抓取与背包更新需要管理员权限：点开始后会弹出 Windows 管理员确认（UAC），请点『是』。"),
    el("div", {}, "这两项都用 pktmon 抓包，所以同一时间只能跑一个任务；"
      + "跑的时候可以继续用电脑，完成后回这个页面看状态与日志。"),
    el("div", {}, "新精灵检测与自动建模不需要管理员，也不会和抓包任务互相阻塞。")));
  // 官方静态资源状态只在这里说一句（设计 §7.2：别的页面不为缺图报错，界面自动走 CSS + 文字降级）
  const assetStat = getManifest();
  const assetLine = el("div", { class: "asset-status" + (assetStat.available ? "" : " is-off") },
    statusText(assetStat));
  c.append(assetLine);

  const arenaStatus = el("div", {});
  const rosterStatus = el("div", {});
  const listBox = el("div", {});
  const dirBox = el("div", { class: "muted" });
  const logBox = el("div", { class: "muted" }, "选一条任务看日志尾部。");
  // 精灵头像卡：覆盖率 / 缺口 / 最近同步 / 失败原因 / 手动补齐 / 任务日志
  const avatarStatus = el("div", {});
  const avatarReloadNote = el("div", {});
  const avatarLog = el("div", { class: "muted" }, "同步完成后这里显示日志尾部。");
  const avatarBtn = el("button", { class: "primary" }, "立即补齐");

  // ---------------------------------------------------------------- 守阵抓取卡
  let arenaKinds = {};
  let formBuilt = false;
  let lastRows = [];
  let selected = null;
  const kindBox = el("div", { class: "controls" });
  const taskSelect = el("select", {});
  const ranksInput = el("input", { type: "text", placeholder: "1-5,8", size: "10" });
  const topInput = el("input", { type: "number", min: "1", max: "100", placeholder: "50", size: "4" });
  const onlySelect = el("select", {},
    ONLY_OPTIONS.map(([value, label]) => el("option", { value }, label)));
  const titleSelect = el("select", {},
    CLIENT_OPTIONS.map(([value, label]) => el("option", { value }, label)));
  const foregroundCheck = el("input", { type: "checkbox" });
  const assumeLobbyCheck = el("input", { type: "checkbox" });
  const taskBox = el("span", {}, "任务 ", taskSelect, "　名次 ", ranksInput, "　前 N 名 ", topInput);
  const onlyBox = el("span", {}, "只扫 ", onlySelect);
  const clientBox = el("div", { class: "controls" },
    "客户端 ", titleSelect, "　",
    el("label", {}, foregroundCheck, " 前台真鼠点击（Air/Ruffle 后台无效时）"), "　",
    el("label", {}, assumeLobbyCheck, " 跳过大厅指纹校验（确认已在大厅）"));
  const arenaStart = el("button", { class: "primary" }, "开始抓取");

  const selectedKind = () => {
    const input = kindBox.querySelector('input[name="data-job-kind"]:checked');
    return input ? input.value : "";
  };
  const syncForm = () => {
    const kind = selectedKind();
    taskBox.style.display = kind === "task" ? "" : "none";
    onlyBox.style.display = kind === "sweep_all" ? "" : "none";
    clientBox.style.display = kind === "dry_run" ? "none" : "";
  };
  const buildArenaForm = (data) => {
    arenaKinds = data.kinds || {};
    const names = Object.keys(arenaKinds);
    fill(kindBox, names.map((key) => el("label", { class: "data-job-kind" },
      el("input", { type: "radio", name: "data-job-kind", value: key,
        checked: key === (names.indexOf("pilot") >= 0 ? "pilot" : names[0]),
        onchange: syncForm }), " " + arenaKinds[key])));
    fill(taskSelect, (data.tasks || []).map((task) => el("option", { value: task.key }, task.name)));
    syncForm();
  };
  arenaStart.addEventListener("click", async () => {
    const body = jobRequest({ kind: selectedKind(), task: taskSelect.value, ranks: ranksInput.value,
      top: topInput.value, only: onlySelect.value, title: titleSelect.value,
      foreground: Boolean(foregroundCheck.checked), assume_lobby: Boolean(assumeLobbyCheck.checked) });
    if (body.error) { fill(arenaStatus, el("div", { class: "error" }, body.error)); return; }
    arenaStart.disabled = true;
    try {
      const res = await api.arenaJobStart(body);
      selected = res.job_id;
      finished.arena = null;
      fill(arenaStatus, el("div", {}, "已启动任务 " + res.job_id + "（" + res.state + "）"));
      await refresh();
    } catch (err) {
      fill(arenaStatus, el("div", { class: "error" }, "启动失败：" + message(err)));
      arenaStart.disabled = false;
    }
  });

  // ---------------------------------------------------------------- 背包与仓库内存自动同步卡（方案 C，置于 pktmon 卡之前）
  const rosterLiveBox = el("div", {});
  const rosterLiveNote = el("div", { class: "muted" });
  const rosterLiveScanBtn = el("button", { class: "primary" }, "立即扫一次");
  const rosterLiveToggleBtn = el("button", {}, "开启自动同步");
  let rosterLiveState = null;
  const drawRosterLive = (st) => {
    if (!st || st.error) {
      fill(rosterLiveBox, el("div", { class: "error" }, "读取内存同步状态失败：" + message(st && st.error)));
      rosterLiveScanBtn.disabled = false;
      rosterLiveToggleBtn.disabled = false;
      rosterLiveToggleBtn.textContent = "开启自动同步";
      return;
    }
    rosterLiveState = st;
    const view = rosterLiveView(st);
    const liveLines = [
      el("div", {}, "状态：", el("span", { class: "data-live-phase" }, view.label), "　", view.pidText),
      el("div", {}, "背包共 " + view.countText + "　上次同步 " + view.lastSyncText),
      el("div", { class: "muted" }, view.summaryText),
    ];
    if (view.notes.length) liveLines.push(el("div", { class: "muted" }, view.notes.map((n) => el("div", {}, n))));
    if (view.errorText) liveLines.push(el("div", { class: "error" }, view.errorText));
    fill(rosterLiveBox, liveLines);
    rosterLiveToggleBtn.textContent = view.toggleLabel;
    rosterLiveScanBtn.disabled = !view.supported;
    rosterLiveToggleBtn.disabled = !view.supported;
  };
  rosterLiveScanBtn.addEventListener("click", async () => {
    rosterLiveScanBtn.disabled = true;
    try {
      const res = await api.rosterLiveScan({});
      fill(rosterLiveNote, el("div", {}, rosterLiveScanText(res)));
      drawRosterLive(res && res.state ? res.state : rosterLiveState);
    } catch (err) {
      fill(rosterLiveNote, el("div", { class: "error" }, "立即扫一次失败：" + message(err)));
    } finally {
      rosterLiveScanBtn.disabled = false;
    }
  });
  rosterLiveToggleBtn.addEventListener("click", async () => {
    rosterLiveToggleBtn.disabled = true;
    try {
      const view = rosterLiveView(rosterLiveState);
      const res = view.running ? await api.rosterLiveStop({}) : await api.rosterLiveStart({});
      drawRosterLive(res);
    } catch (err) {
      fill(rosterLiveNote, el("div", { class: "error" }, "切换自动同步失败：" + message(err)));
      rosterLiveToggleBtn.disabled = false;
    }
  });

  // ---------------------------------------------------------------- 背包更新卡（pktmon 管理员兜底）
  const codeInput = el("input", { type: "text",
    placeholder: "阵型代码 AQ…LEGEND（可留空，留空就不解析阵位）" });
  const rosterStart = el("button", { class: "primary" }, "开始更新");
  rosterStart.addEventListener("click", async () => {
    const body = rosterRequest({ code: codeInput.value });
    if (body.error) { fill(rosterStatus, el("div", { class: "error" }, body.error)); return; }
    rosterStart.disabled = true;
    try {
      const res = await api.rosterJobStart(body);
      selected = res.job_id;
      finished.roster = null;
      fill(rosterStatus, el("div", {}, "已启动任务 " + res.job_id + "（" + res.state + "）"));
      await refresh();
    } catch (err) {
      fill(rosterStatus, el("div", { class: "error" }, "启动失败：" + message(err)));
      rosterStart.disabled = false;
    }
  });

  // ---------------------------------------------------------------- 精灵头像卡
  let avatarData = null;
  let avatarLogId = null;

  const loadAvatarLog = async (jobId) => {
    avatarLogId = jobId;
    try {
      const data = await api.avatarSyncLog(jobId, 80);
      fill(avatarLog, el("h4", {}, "头像同步日志（" + jobId + "）"),
        el("pre", { class: "job-log" }, (data.lines || []).join("\n")));
    } catch (err) {
      fill(avatarLog, el("h4", {}, "头像同步日志（" + jobId + "）"),
        el("div", { class: "muted" }, "读不到日志：" + message(err)));
    }
  };

  const drawAvatar = (st) => {
    if (!st || st.error) {
      fill(avatarStatus, el("div", { class: "error" },
        "读取头像状态失败：" + message(st && st.error)));
      avatarBtn.disabled = false;          // 状态读不到也能手动补一次（接口本身可能还好）
      return;
    }
    avatarData = st;
    const gap = st.gap || {};
    const job = st.job || null;
    const running = Boolean(job && AVATAR_RUNNING.includes(job.state));
    const cooled = st.cooldown || {};
    const auto = st.auto || {};
    const lines = [el("div", {}, coverageText(st))];
    if (gap.known) {
      lines.push(el("div", {}, "上次检查（" + (gap.checked_at || "—") + "）：新精灵 "
        + fmt(gap.new_candidates) + " 只，本次补齐 " + fmt(gap.rendered) + " 张，复用 "
        + fmt(gap.reused) + " 张"));
    } else {
      lines.push(el("div", { class: "muted" }, "还没跑过检查：打开这个页面会自动检查一次，也可以点下面的『立即补齐』。"));
    }
    const absent = absentText(st);
    if (absent) lines.push(el("div", { class: "muted" }, absent));
    if (job) {
      const when = formatTime(job.finished || job.started);
      lines.push(el("div", {}, "最近同步 " + (job.job_id || "—") + "（" + when + "）："
        + (job.text || job.state || "—")));
    }
    if (cooled.active && !running) {
      const until = Number(cooled.until) ? formatTime(cooled.until) : "—";
      lines.push(el("div", { class: "muted" }, "冷却中：冷却 " + hoursText(cooled.hours)
        + "，" + until + " 之后才会自动重试（点『立即补齐』可绕过）。"));
    }
    if (auto.enabled === false) {
      lines.push(el("div", { class: "muted" }, "自动补齐已关闭（AOQI_AVATAR_AUTO_SYNC=0）；可在下面手动补齐。"));
    } else if (!auto.renderer) {
      lines.push(el("div", { class: "muted" }, "本机没有便携 FFDec（tmp/ffdec/ffdec.jar），无法后台补齐头像。"));
    }
    fill(avatarStatus, lines);
    avatarBtn.disabled = running;
    avatarBtn.textContent = running ? "运行中：" + job.job_id : "立即补齐";
    // 运行中或失败时顺手带出日志尾部（点「查看日志」也走同一个加载）
    if (job && job.job_id && (running || job.state === "失败") && job.job_id !== avatarLogId) {
      loadAvatarLog(job.job_id);
    }
  };

  avatarBtn.addEventListener("click", async () => {
    avatarBtn.disabled = true;
    try {
      const res = await api.avatarSyncStart({ force: true });
      fill(avatarStatus, el("div", {}, "已启动头像补齐任务 " + res.job_id + "（" + res.state + "）"));
      await refresh();
    } catch (err) {
      fill(avatarStatus, el("div", { class: "error" }, "启动失败：" + message(err)));
      avatarBtn.disabled = false;
    }
  });

  // ---------------------------------------------------------------- 新精灵检测与自动建模卡
  // 数据页不加载官方资源：只读 status（扫描状态 / 报告 / dsh 可用性）与任务日志。
  // 轮询并入下面的 refreshOnce()（同一拍，不新增定时器）。
  let modelData = null;
  let modelLogId = null;
  let selectedModelJob = null;                // 卡片里点选的建模任务（看它的日志）
  const modelBox = el("div", {});
  const modelGapsBox = el("div", {});
  const modelRunBox = el("div", {});
  const modelReloadNote = el("div", {});
  const modelLogBox = el("div", { class: "muted" }, "建模任务运行后这里显示日志尾部。");
  const modelScanBtn = el("button", { class: "primary" }, "立即扫描新精灵");
  const modelBuildBtn = el("button", { class: "primary" }, "一键自动建模");
  const modelReloadBtn = el("button", {}, "热重载插件");
  const modelTeamCheck = el("input", { type: "checkbox" });   // 可选：让 dsh 用智能体团队协作

  let modelLogSeq = 0;                        // 连点任务行时只认最后一次日志响应
  const loadModelLog = async (jobId) => {
    const token = ++modelLogSeq;
    modelLogId = jobId;
    try {
      const data = await api.modelLog(jobId, 80);
      if (token !== modelLogSeq) return;
      fill(modelLogBox, el("h4", {}, "建模任务日志（" + jobId + "）"),
        el("pre", { class: "job-log" }, (data.lines || []).join("\n")));
    } catch (err) {
      if (token !== modelLogSeq) return;
      fill(modelLogBox, el("h4", {}, "建模任务日志（" + jobId + "）"),
        el("div", { class: "muted" }, "读不到日志：" + message(err)));
    }
  };

  const gapGroup = (title, rows, manual) => rows.length ? el("div", { class: "model-gap-group" },
    el("div", { class: "muted" }, title),
    el("ul", { class: "model-gap-list" }, rows.map((row) => el("li", {},
      row.isNew ? el("span", { class: "data-new" }, "NEW") : null,
      el("span", { class: "model-gap-name" }, "#" + (row.raceId === null ? "—" : row.raceId) + " " + row.name),
      el("span", { class: "muted" }, "（" + row.quality + "）"),
      el("div", { class: manual ? "model-gap-why" : "muted" }, row.summary),
      row.details.length ? el("div", { class: "model-gap-detail" }, row.details.join("；")) : null)))) : null;

  const drawModel = (st) => {
    if (!st || st.error) {
      fill(modelBox, el("div", { class: "error" }, "读取新精灵检测状态失败：" + message(st && st.error)));
      modelScanBtn.disabled = false;
      modelBuildBtn.disabled = true;
      modelBuildBtn.setAttribute("title", "状态读不到：先确认本地服务与 /api/model/status 是否正常");
      return;
    }
    modelData = st;
    const counts = modelSync.gapCounts(st);
    const running = modelSync.runningJob(st);
    const reload = st.reload || {};
    const dsh = st.dsh || {};
    const version = Number(reload.version) || 0;
    const lines = [
      el("div", {}, "资源版本：" + (counts.version === null ? "—" : counts.version)
        + "　上次扫描：" + (counts.checkedAt === null ? "—" : counts.checkedAt)
        + (counts.offlineFallback === true ? "（用的是本地缓存）" : "")),
      el("div", {}, "已覆盖 " + fmt(counts.covered) + "/" + fmt(counts.total)
        + "（部分 " + fmt(counts.partial) + "、未建模 " + fmt(counts.unmodeled) + "）"),
      el("div", {}, "可一键自动建模 " + fmt(counts.autoCount) + " 只　需人工跟进 "
        + fmt(counts.manualCount) + " 只"
        + (counts.addedCount === null ? "" : "　本次新增 " + counts.addedCount + " 只")),
      el("div", {}, "热重载版本：v" + version),
      el("div", { class: dsh.available ? "" : "muted" },
        "dsh 桥接：" + (dsh.available ? "可用" : "不可用")
        + (dsh.available ? "" : "（" + (dsh.reason || "原因未知") + "）")),
    ];
    const notes = Array.isArray(st.notes) ? st.notes : [];
    if (notes.length) {
      lines.push(el("div", { class: "model-notes muted" }, notes.map((note) => el("div", {}, note))));
    }
    fill(modelBox, lines);

    // 缺口明细：可一键（纯声明式 JSON）/ 需人工（元素技、通灵、龙尊机制），默认展开
    const rows = modelSync.gapRows(st);
    const autoRows = rows.filter((row) => row.kind === "auto");
    const manualRows = rows.filter((row) => row.kind === "manual");
    if (autoRows.length || manualRows.length) {
      fill(modelGapsBox, el("details", { class: "model-gaps", open: true },
        el("summary", {}, "缺口明细：可一键 " + autoRows.length + " 只、需人工 " + manualRows.length + " 只"),
        gapGroup("可一键自动建模（纯声明式 JSON，标「待验证」）", autoRows, false),
        gapGroup("需人工处理（元素技 / 通灵 / 引擎机制）", manualRows, true)));
    } else if (!counts.known) {
      fill(modelGapsBox, el("div", { class: "muted" },
        "还没有扫描过官方资源：先点『立即扫描新精灵』刷新扫描状态。"));
    } else {
      fill(modelGapsBox, el("div", { class: "muted" }, "没有未建模技能：全部已覆盖，无需建模。"));
    }

    // 运行状态 + 最近一次建模结果 + 最近任务（点一行看日志）
    const runLines = [];
    if (running) {
      runLines.push(el("div", {}, "当前任务 " + (running.job_id || "—") + "："
        + (running.text || running.state || "运行中")));
    }
    const summary = modelSync.buildSummaryText(st.last_build);
    if (summary) {
      runLines.push(el("div", {}, "最近建模：" + summary));
      const added = st.last_build && Array.isArray(st.last_build.added_files) ? st.last_build.added_files : [];
      if (added.length) runLines.push(el("div", { class: "muted" }, "新增「待验证」文件：" + added.join("、")));
    } else {
      runLines.push(el("div", { class: "muted" },
        "还没有建模任务：扫描到可自动建模的缺口后，点『一键自动建模』。"));
    }
    runLines.push(el("div", { class: "muted" },
      "dsh 的会话与日志可在 http://127.0.0.1:3080 查看；自动生成的插件一律标「待验证」，需人工核对后才会升级。"));
    const jobs = (Array.isArray(st.jobs) ? st.jobs : []).slice(0, 8);
    if (jobs.length) {
      runLines.push(el("div", { class: "muted" }, "最近建模任务（点一行看日志）："));
      runLines.push(el("div", { class: "model-job-list" }, jobs.map((job) => {
        const pick = () => { selectedModelJob = job.job_id; loadModelLog(job.job_id); drawModel(modelData); };
        return el("div", Object.assign({
          class: "model-job-row" + (job.job_id === modelLogId ? " is-active" : ""),
        }, keyActivate(pick, "查看建模任务 " + job.job_id)),
        el("span", {}, (job.kind === "build" ? "建模 " : "扫描 ") + (job.job_id || "—")),
        el("span", { class: "muted" }, "　" + (job.text || job.state || "—") + "　" + formatTime(job.started)));
      })));
    }
    fill(modelRunBox, runLines);

    // 按钮状态：运行中禁用「扫描」；「建模」还要求 dsh 可用 + 有可自动缺口
    const decision = modelSync.canStartBuild(st);
    modelBuildBtn.disabled = !decision.ok;
    modelBuildBtn.setAttribute("title", decision.ok
      ? "让 dsh 生成「待验证」JSON 插件并跑门禁（不需要管理员，几分钟）"
      : String(decision.reason || ""));
    modelBuildBtn.textContent = running && running.kind === "build" ? "建模中…" : "一键自动建模";
    modelScanBtn.disabled = Boolean(running);
    modelScanBtn.textContent = running && running.kind === "scan" ? "扫描中…" : "立即扫描新精灵";
    modelReloadBtn.disabled = false;
  };

  modelScanBtn.addEventListener("click", async () => {
    modelScanBtn.disabled = true;
    try {
      const res = await api.startModelScan({ force: true });
      fill(modelRunBox, el("div", {}, "已启动扫描任务 " + res.job_id + "（" + res.state + "）"));
      await refresh();
    } catch (err) {
      fill(modelRunBox, el("div", { class: "error" }, "启动扫描失败：" + message(err)));
      modelScanBtn.disabled = false;
    }
  });

  modelBuildBtn.addEventListener("click", async () => {
    modelBuildBtn.disabled = true;
    const team = Boolean(modelTeamCheck.checked);
    try {
      const res = await api.startModelBuild(team ? { agent_team: true } : {});
      fill(modelRunBox, el("div", {}, "已启动建模任务 " + res.job_id + "（" + res.state + "）"
        + (team ? "，启用智能体团队协作" : "")));
      await refresh();
    } catch (err) {
      fill(modelRunBox, el("div", { class: "error" }, "启动建模失败：" + message(err)));
      modelBuildBtn.disabled = false;
    }
  });

  modelReloadBtn.addEventListener("click", async () => {
    modelReloadBtn.disabled = true;
    try {
      const res = await api.reloadModel();
      const state = (res && res.reload) || {};
      const version = state.version === null || state.version === undefined ? "—" : state.version;
      fill(modelReloadNote, el("div", { class: "notice" },
        "已热重载插件，当前版本 v" + version + "；新增的精灵插件已生效。"));
      await refresh();
    } catch (err) {
      fill(modelReloadNote, el("div", { class: "error" }, "热重载失败：" + message(err)));
    } finally {
      modelReloadBtn.disabled = false;
    }
  });

  c.append(el("div", { class: "data-cards" },
    el("div", { class: "data-card" },
      el("h3", {}, "背包与仓库内存自动同步（免管理员，推荐）"),
      el("div", { class: "muted" }, "游戏开着即可自动更新背包（2_1_10）；仓库精灵在游戏里点开查看过就会自动同步详情（2_1_R），全程无需管理员权限。"),
      rosterLiveBox,
      el("div", { class: "controls" }, rosterLiveScanBtn, rosterLiveToggleBtn),
      rosterLiveNote),
    el("div", { class: "data-card" },
      el("h3", {}, "更新排行榜守阵"),
      el("div", { class: "notice" }, ARENA_HINT),
      kindBox,
      clientBox,
      el("div", { class: "controls" }, taskBox, onlyBox, arenaStart),
      arenaStatus),
    el("div", { class: "data-card" },
      el("h3", {}, "背包与仓库抓包更新（pktmon 管理员兜底，含 Excel 导出）"),
      el("div", { class: "notice" }, ROSTER_HINT),
      el("div", { class: "controls" }, codeInput, rosterStart),
      rosterStatus),
    el("div", { class: "data-card" },
      el("h3", {}, "精灵头像"),
      el("div", { class: "muted" }, "新精灵没有官方头像时，这里可以后台补齐（不需要管理员）；"
        + "补完在布阵页/精灵库里就地换图，不用刷新。"),
      avatarStatus,
      avatarReloadNote,
      el("div", { class: "controls" }, avatarBtn),
      avatarLog),
    el("div", { class: "data-card model-card" },
      el("h3", {}, "新精灵检测与自动建模"),
      el("div", { class: "muted" }, "官方出新精灵或新技能后，先在这里扫描建模缺口；"
        + "可一键让 dsh 生成「待验证」的声明式 JSON 插件（纯数据、不碰引擎源码），"
        + "生成后自动热加载，布阵页与精灵库不用刷新。"),
      modelBox, modelGapsBox,
      el("div", { class: "controls" }, modelScanBtn, modelBuildBtn,
        el("label", {}, modelTeamCheck, " 启用智能体团队协作")),
      el("div", { class: "controls" }, modelReloadBtn),
      modelRunBox, modelReloadNote, modelLogBox)));

  c.append(el("h2", {}, "最近更新任务"),
    el("div", { class: "muted" }, "守阵与背包两类任务合并、按开始时间倒序；点一行看它的日志尾部。"
      + "（新精灵建模任务在上一张卡里单独列出。）"),
    dirBox, listBox, logBox);

  let logSeq = 0;                            // 日志请求序号：连点任务行时只认最后一次
  const loadLog = async (row) => {
    const token = ++logSeq;
    try {
      const data = row.tool === "roster"
        ? await api.rosterJobLog(row.job.job_id, 80)
        : await api.arenaJobLog(row.job.job_id, 80);
      if (token !== logSeq) return;          // 期间点了别的行：丢掉这次响应，别覆盖新的
      fill(logBox, el("h4", {}, "日志尾部（" + row.job.job_id + "）"),
        el("pre", { class: "job-log" }, (data.lines || []).join("\n")));
    } catch (err) {
      if (token !== logSeq) return;
      fill(logBox, el("h4", {}, "日志尾部（" + row.job.job_id + "）"),
        el("div", { class: "muted" }, "读不到日志：" + message(err)));
    }
  };

  // 上一次轮询看到的在跑任务 / 刚跑完的任务：用来给「更新完成，点此刷新数据」入口
  const lastRunning = { arena: null, roster: null };
  const finished = { arena: null, roster: null };

  const drawTable = (rows) => {
    fill(listBox, el("div", { class: "scroll" }, el("table", {},
      el("tr", {}, el("th", {}, "任务 id"), el("th", {}, "工具"), el("th", {}, "种类"),
        el("th", {}, "状态"), el("th", {}, "开始时间"), el("th", { class: "num" }, "退出码")),
      rows.length ? rows.map((row) => el("tr", {
        class: row.job.job_id === selected ? "arena-active" : "",
        onclick: () => { selected = row.job.job_id; drawTable(lastRows); loadLog(row); },
      },
      el("td", {}, row.job.job_id || "—"),
      el("td", {}, toolText(row.tool)),
      el("td", {}, row.kinds[row.job.kind] || row.job.kind || "—"),
      el("td", {}, jobStateText(row.job)),
      el("td", {}, formatTime(row.job.started)),
      el("td", { class: "num" }, row.job.exit_code === null || row.job.exit_code === undefined
        ? "—" : String(row.job.exit_code))))
        : el("tr", {}, el("td", { colspan: 6, class: "muted" }, "还没有更新任务")))));
  };

  const drawStatus = (group) => {
    const box = group.tool === "arena" ? arenaStatus : rosterStatus;
    const job = group.running;
    if (job) lastRunning[group.tool] = job.job_id;
    else if (lastRunning[group.tool]) {
      if (group.jobs.some((item) => item.job_id === lastRunning[group.tool])) {
        finished[group.tool] = lastRunning[group.tool];
      }
      lastRunning[group.tool] = null;
    }
    const done = finished[group.tool]
      ? group.jobs.find((item) => item.job_id === finished[group.tool]) : null;
    fill(box,
      job ? el("div", {}, "正在更新：" + jobSummary(job, group.kinds)) : null,
      job ? el("div", { class: "muted" }, WAITING_HINT) : null,
      done ? el("div", { class: "notice" }, doneText(done),
        el("a", { href: "#", onclick: (e) => { e.preventDefault(); location.reload(); } },
          "点此刷新数据")) : null);
  };

  let refreshing = false;                    // 上一次刷新还没回来就跳过这一拍，别让旧响应盖新状态
  async function refresh() {
    if (refreshing) return;
    refreshing = true;
    try {
      await refreshOnce();
    } finally {
      refreshing = false;
    }
  }

  async function refreshOnce() {
    let arenaData, rosterData, avatarState, modelState;
    try {
      // 建模状态并入同一拍（不新增定时器）；接口单独失败只让那张卡显示错误，不拖垮整页
      const results = await Promise.all([api.arenaJobs(), api.rosterJobs(),
        api.avatarStatus().catch((err) => ({ error: err })),
        api.modelStatus().catch((err) => ({ error: err })),
        api.rosterLive().catch((err) => ({ error: err }))]);
      arenaData = results[0];
      rosterData = results[1];
      avatarState = results[2];
      modelState = results[3];
      drawRosterLive(results[4]);
    } catch (err) {
      fill(listBox, el("div", { class: "error" }, "读取任务状态失败：" + message(err)));
      return;
    }
    if (!formBuilt) { buildArenaForm(arenaData); formBuilt = true; }
    drawAvatar(avatarState);
    drawModel(modelState);
    const groups = [
      { tool: "arena", kinds: arenaData.kinds || arenaKinds, jobs: arenaData.jobs || [],
        running: arenaData.running || null },
      { tool: "roster", kinds: rosterData.kinds || {}, jobs: rosterData.jobs || [],
        running: rosterData.running || null },
    ];
    for (const group of groups) drawStatus(group);

    const busy = Boolean(groups[0].running || groups[1].running);
    arenaStart.disabled = busy;
    rosterStart.disabled = busy;
    arenaStart.textContent = groups[0].running ? "运行中：" + groups[0].running.job_id : "开始抓取";
    rosterStart.textContent = groups[1].running ? "运行中：" + groups[1].running.job_id : "开始更新";

    lastRows = mergeJobs(groups);
    drawTable(lastRows);
    // 任务目录也写上：日志与状态文件都在那里，用户找得到（原来是面板里的一行灰字）
    fill(dirBox, "任务目录：" + (arenaData.job_dir || "—") + "　｜　" + (rosterData.job_dir || "—"));
    // 运行中的任务自动显示日志；否则显示选中的那一条
    const show = runningOf(groups) || lastRows.find((row) => row.job.job_id === selected) || null;
    if (show) await loadLog(show);
    // 建模任务日志：正在跑的建模优先，其次卡片里点选的那条（同一拍内拉，不另起定时器）
    const runningModel = modelSync.runningJob(modelState);
    const modelJobId = (runningModel && runningModel.job_id) || selectedModelJob;
    if (modelJobId && (runningModel || modelJobId !== modelLogId)) await loadModelLog(modelJobId);
  }

  // 从头像补齐完成到「无刷新换图」：清单重新加载 → 这一页只更新状态行与卡片（页面没有头像，
  // 布阵页/精灵库那边才是重绘换图的地方），顺便再拉一次状态（覆盖率/缺口都变了）。
  const offReload = onManifestReload((event) => {
    const manifest = getManifest();
    assetLine.className = "asset-status" + (manifest.available ? "" : " is-off");
    fill(assetLine, statusText(manifest));
    const detail = (event && event.detail) || null;
    if (detail) {
      fill(avatarReloadNote, el("div", { class: "notice" },
        "已补齐 " + detail.added.length + " 只精灵头像（可用头像共 " + detail.index + " 只），无需刷新页面。"));
    }
    refresh();
  });
  // 先挂上「离开页面就停」：首次 refresh 还没回来就切走时，下面的定时器不会再被起起来
  watch = () => { offReload(); stopPolling(); };
  window.addEventListener("hashchange", watch);
  try {
    await refresh();
  } catch (err) {
    showError(c, err);
    return;
  }
  if (!watch) return;                     // 首次 refresh 期间已经离开页面：不起轮询
  timer = setInterval(refresh, 3000);
  // 打开更新数据页也自动查一次（有缺口 + FFDec 可用 + 不在冷却 + 无任务 才真起；失败不弹错）
  maybeStart({}).catch(() => {});
}
