// 推荐攻阵页（#/recommend）：单守阵推荐 + 通用攻阵扫榜（184 守阵库）。
//
// 口径红线：页面顶部常驻横幅原样展示「模拟参考，不承诺真实胜率」与
// 「星灵/星神/养成方案不随阵型代码自动同步」；所有胜率都只以 Wilson 95% 区间 + 相对排序展示，
// 不出现「真实胜率」点值承诺。
//
// 安全：所有动态字符串一律走 el()/textContent，绝不拼 innerHTML；未知/用户输入
// （守阵名、玩家名、错误原因）在 DOM stub 里也只能变成文字。
import { api as apiClient, getJSON, postJSON } from "../api.js";
import { avatar } from "../assets.js";
import { el, fill, fmt, shortName, showError } from "../util.js";
import * as D from "./data.js";
import { boardCells } from "../arena/data.js";


function rosterLiveScanLine(res) {
  if (!res || typeof res !== "object") return "没有返回结果（请确认本地服务正在运行）。";
  if (res.reason === "no_game") return "未检测到运行中的游戏窗口，请先打开 Air/My 奥奇后再点刷新。";
  if (res.reason === "timeout") return "内存快扫超时，请确认游戏窗口没有最小化后再试一次。";
  if (res.ok === false) {
    const err = res.error || (res.state && res.state.error) || "未知错误";
    return "刷新失败：" + err;
  }
  const st = res.state || {};
  return "已刷新（" + (st.last_sync_at || st.roster_generated_at || "刚刚") + "）："
    + (st.last_summary || "已从游戏内存同步最新背包。");
}
//: 页面离开时必须清掉的定时器（模块级：hash 路由切走不会残留轮询）；
//: 单守阵与扫榜各自独立，切 Tab / 并发跑任务时互不覆盖。
let singlePollTimer = null;
let sweepPollTimer = null;
let liveTimer = null;
let pageAlive = false;

function stopTimers() {
  if (singlePollTimer) { clearTimeout(singlePollTimer); singlePollTimer = null; }
  if (sweepPollTimer) { clearTimeout(sweepPollTimer); sweepPollTimer = null; }
  if (liveTimer) { clearTimeout(liveTimer); liveTimer = null; }
}

function storageGet(key) {
  try { return window.sessionStorage.getItem(key); } catch (err) { return null; }
}

function storageSet(key, value) {
  try { window.sessionStorage.setItem(key, value); } catch (err) { /* 存不了就只留在内存 */ }
}

function storageRemove(key) {
  try { window.sessionStorage.removeItem(key); } catch (err) { /* ignore */ }
}

function pctText(value) {
  return D.pct(value);
}

function textNode(tag, value, attrs) {
  return el(tag, attrs || {}, value === null || value === undefined ? "—" : String(value));
}

function boardNode(formation, names) {
  const nameMap = names || {};
  const cells = boardCells(formation || { ps: [], sc: {} }, nameMap);
  return el("div", { class: "rec-board" }, cells.map((cell) => {
    const fullName = cell.empty ? "" : (nameMap[String(cell.race)] || cell.name || String(cell.race));
    const displayName = cell.empty ? "" : shortName(fullName);
    const compName = cell.companion
      ? shortName(nameMap[String(cell.companion.race)] || cell.companion.name || String(cell.companion.race))
      : "";
    return el("div", {
      class: "rec-cell" + (cell.empty ? " empty" : ""),
      title: cell.empty ? ("空格（格 " + (cell.slot + 1) + "）") : (fullName + "（#" + cell.race + " · 格 " + (cell.slot + 1) + "）"),
    },
    el("span", { class: "slotno" }, String(cell.slot + 1)),
    cell.empty ? "空" : el("div", { class: "rec-unit" },
      avatar({ raceId: cell.race, name: fullName, size: "small" }),
      el("div", { class: "rec-unit-info" },
        el("div", { class: "rec-cell-name" }, displayName),
        el("div", { class: "muted" }, "#" + cell.race),
        cell.companion ? el("div", { class: "rec-unit-comp muted" },
          avatar({ raceId: cell.companion.race, name: compName, size: "small" }),
          el("span", {}, "同格：" + compName)) : null)));
  }));
}

function progressBar(percent) {
  const width = Math.max(0, Math.min(100, Number(percent) || 0));
  return el("div", { class: "rec-progress" }, el("div", { class: "rec-progress-bar",
    style: "width:" + width.toFixed(1) + "%" }), el("span", { class: "rec-progress-text" },
    width.toFixed(1) + "%"));
}

function resultStatusBox() {
  return { box: el("div", { class: "rec-status" }), error: el("div", {}) };
}

export async function render(c, query) {
  stopTimers();
  pageAlive = true;
  const params = query || new URLSearchParams();
  const state = {
    rules: null, mode: D.normalizeMode(params.get("mode"), D.DEFAULT_MODE) || D.DEFAULT_MODE,
    bi: 25, tab: "single", budget: "standard", bans: D.normalizeBans({}),
    opponent: null, opponentRows: [], job: null, sweepJob: null,
    autoFollow: false, lastFingerprint: "", sweepRows: [], expandedRank: null,
    selectedRank: 1, lastLiveAt: null, saving: false, petNames: {},
  };
  const requestedRaces = new Set();

  function rememberNames(map) {
    if (!map || typeof map !== "object") return;
    for (const [k, v] of Object.entries(map)) {
      if (v && String(v) !== String(k)) state.petNames[String(k)] = String(v);
    }
  }

  function rememberNamesFromResult(result) {
    if (!result || typeof result !== "object") return;
    for (const gap of Object.values(result.build_gaps || {})) {
      for (const item of (gap && gap.items) || []) {
        if (item && item.name) {
          if (item.species_id !== undefined && item.species_id !== null) {
            state.petNames[String(item.species_id)] = item.name;
          }
          if (item.base_species_id !== undefined && item.base_species_id !== null) {
            state.petNames[String(item.base_species_id)] = item.name;
          }
        }
      }
    }
    for (const row of D.rankingRows(result)) {
      rememberNames(D.namesFromLineup(row.lineup));
    }
  }

  function missingRacesFromResult(result) {
    const missing = [];
    const seen = new Set();
    for (const row of D.rankingRows(result)) {
      const lineup = row.lineup || {};
      for (const group of [lineup.mains, lineup.links]) {
        for (const item of group || []) {
          if (!item || item.race === undefined || item.race === null) continue;
          const key = String(item.race);
          if (!state.petNames[key] && !requestedRaces.has(key) && !seen.has(key)) {
            seen.add(key);
            missing.push(key);
          }
        }
      }
    }
    return missing;
  }

  async function ensureResultPetNames(job) {
    const result = (job && job.result) || {};
    rememberNamesFromResult(result);
    const missing = missingRacesFromResult(result);
    if (!missing.length) return;
    for (const id of missing) requestedRaces.add(id);
    try {
      const data = await getJSON("/api/catalog?race=" + encodeURIComponent(missing.join(",")));
      if (!pageAlive) return;
      let added = false;
      for (const pet of (data && data.pets) || []) {
        if (pet && pet.name) {
          if (pet.race_id !== undefined && pet.race_id !== null) {
            state.petNames[String(pet.race_id)] = pet.name;
            added = true;
          }
          if (pet.base_race_id !== undefined && pet.base_race_id !== null && !state.petNames[String(pet.base_race_id)]) {
            state.petNames[String(pet.base_race_id)] = pet.name;
            added = true;
          }
        }
      }
      if (added && state.job && state.job.job_id === job.job_id) {
        drawRecommendResult(job, true);
      }
    } catch (err) {
      // 图鉴接口不可用时降级显示 #raceId，不阻断页面
    }
  }
  const ui = {};
  const status = resultStatusBox();
  // 每个页面实例持有自己的 hashchange 监听句柄：dispose 只摘自己那一个
  let hashHandler = null;

  function setStatus(message, isError) {
    fill(status.box, "");
    if (message) status.box.append(el("div", { class: isError ? "error" : "muted" }, message));
  }

  // ---------------------------------------------------------------- 顶部
  c.append(el("h2", {}, "推荐攻阵　", el("a", { href: "#/" }, "← 返回查看器"),
    el("span", { class: "muted" }, "　模拟参考：Wilson 95% 区间 + 相对排序，不承诺真实胜率")));
  c.append(el("div", { class: "rec-redline" },
    D.REDLINES.map((text) => el("div", {}, "⚠ " + text)),
    el("div", { class: "muted" }, D.REFERENCE_NOTE)));

  // ---------------------------------------------------------------- 规则面板
  const modeSelect = el("select", { title: "规则模式" },
    D.MODES.map((item) => el("option", { value: item.key }, item.label)));
  modeSelect.value = state.mode;
  const biSelect = el("select", { title: "排位防御之力（仅排位赛生效）" },
    D.DEFENSE_BUFF_IDS.map((value) => el("option", { value: String(value) },
      "防御之力 " + value)));
  biSelect.value = String(state.bi);
  const biRow = el("span", {}, "排位防御之力：", biSelect,
    el("span", { class: "muted" }, "（22 战意强化 / 24 强敌限制 / 26 繁花成阵；仅排位赛生效）"));
  const speciesInput = el("input", { type: "text", class: "wide", placeholder: "禁用精灵/本体 raceId，逗号分隔（如 7532,7433）" });
  const heroesInput = el("input", { type: "text", class: "wide", placeholder: "禁用英雄技 ID，逗号分隔（如 307605）" });
  const psychicsInput = el("input", { type: "text", class: "wide", placeholder: "禁用通灵技 ID，逗号分隔" });
  const saveRulesBtn = el("button", {}, "保存禁选配置");
  const clearRulesBtn = el("button", {}, "一键清空禁选");
  const rulesHint = el("div", { class: "muted" });

  function applyBansToInputs(bans) {
    speciesInput.value = D.idsText(bans.banned_species);
    heroesInput.value = D.idsText(bans.banned_heroes);
    psychicsInput.value = D.idsText(bans.banned_psychics);
  }

  function currentBans() {
    return D.normalizeBans({
      banned_species: speciesInput.value, banned_heroes: heroesInput.value,
      banned_psychics: psychicsInput.value,
    });
  }

  function drawRules() {
    const info = D.modeInfo(state.mode);
    biRow.style.display = info && info.defenseBuff ? "" : "none";
    if (!info || !info.defenseBuff) biSelect.value = String(state.bi);
    if (state.rules) {
      const persisted = D.modeBans(state.rules, state.mode);
      const overridden = (state.rules.modes || []).some((item) =>
        D.normalizeMode(item.mode, null) === state.mode && item.overridden);
      applyBansToInputs(persisted);
      rulesHint.textContent = "配置：" + (state.rules.path || "内存")
        + (overridden ? "（当前有运行时覆写）" : "")
        + "；保存后作用于该模式的所有推荐与扫榜任务。";
    }
  }

  const rulesBox = el("div", { class: "rec-rules" },
    el("div", { class: "rec-rules-row" }, "规则模式：", modeSelect, biRow),
    el("div", { class: "rec-rules-row" }, "禁选：",
      el("div", { class: "rec-bans" },
        el("label", {}, "禁用精灵 ", speciesInput),
        el("label", {}, "禁用英雄技 ", heroesInput),
        el("label", {}, "禁用通灵技 ", psychicsInput)),
      el("div", { class: "controls" }, saveRulesBtn, clearRulesBtn)),
    rulesHint);

  modeSelect.addEventListener("change", () => {
    state.mode = D.normalizeMode(modeSelect.value, D.DEFAULT_MODE);
    drawRules();
    drawSelected();
  });
  biSelect.addEventListener("change", () => { state.bi = Number(biSelect.value); });

  async function saveRules() {
    if (state.saving) return;
    state.saving = true;
    saveRulesBtn.disabled = true;
    const bans = currentBans();
    if (bans.invalid.length) {
      setStatus("禁选编号不合法：" + bans.invalid.join("、"), true);
      state.saving = false;
      saveRulesBtn.disabled = false;
      return;
    }
    try {
      state.rules = await postJSON("/api/recommend/rules", Object.assign({
        mode: state.mode }, D.bansPayload(bans)));
      drawRules();
      setStatus("禁选配置已保存（" + state.mode + "）");
    } catch (err) {
      setStatus("保存失败：" + D.friendlyError(err), true);
    } finally {
      state.saving = false;
      saveRulesBtn.disabled = false;
    }
  }
  saveRulesBtn.addEventListener("click", saveRules);
  clearRulesBtn.addEventListener("click", async () => {
    applyBansToInputs(D.normalizeBans({}));
    await saveRules();
  });

  // ---------------------------------------------------------------- M4：求解器与硬约束
  // 一次加载即知可用后端：/api/recommend/solvers（rules 响应里也带同一份 solvers 字段）
  const solverState = { report: null, loading: false };
  const solverSelect = el("select", { "data-role": "solver-select",
    title: "求解器后端（不可用的后端会标注「需 .venv-solver」）" });
  const mustIncludeInput = el("input", { type: "text", class: "wide",
    "data-role": "must-include-input",
    placeholder: "必带精灵 raceId，逗号/空格分隔（如 7788,7789；周五新精灵强制入阵）" });
  const speedMarginInput = el("input", { type: "number", step: "1",
    "data-role": "speed-margin-input", placeholder: "不限（如 80）" });
  const zeroTemplateToggle = el("input", { type: "checkbox",
    "data-role": "zero-template-toggle" });
  const zeroTemplateRow = el("label", { class: "rec-check" }, zeroTemplateToggle,
    el("span", {}, "零模板冷启动（关掉模板库与守阵迁移，纯 CP-SAT 从背包搜）"));
  const collectToggle = el("input", { type: "checkbox",
    "data-role": "collect-experience-toggle" });
  const collectRow = el("label", { class: "rec-check" }, collectToggle,
    el("span", {}, "把本次结果写入对局经验池（data/pvp_experience，供计划 2 训练）"));
  const solverHint = el("div", { class: "muted" });
  const solverBox = el("div", { class: "rec-section" },
    el("h3", {}, "求解器与硬约束"),
    el("div", { class: "rec-solver-row" }, "优化目标模式：", solverSelect,
      el("span", { class: "muted" }, "（切换后本 Tab 的推荐/扫榜都按该后端运行）")),
    el("div", { class: "rec-solver-row" }, "必带精灵：", mustIncludeInput,
      "先手速度余量：", speedMarginInput,
      el("span", { class: "muted" }, "（我方全队速度 − 敌方 ≥ 该值；留空不限）")),
    zeroTemplateRow, collectRow, solverHint);

  // 每个 Tab 各自记住自己选的求解器 / 经验池开关（单守阵与扫榜的后端集合不同）
  const solverChoice = { single: D.defaultSolver(), sweep: D.defaultSolver() };
  // 经验池勾选与求解器**互不联动**：默认勾上（新求解器默认自动落盘，与后端同口径），
  // 用户手动改过开关之后完全尊重用户选择
  const collectChoice = { single: true, sweep: true };
  const collectTouched = { single: false, sweep: false };
  //: 零模板只对单守阵有意义：切到扫榜时**记住**用户勾选，切回来不能丢
  let zeroTemplate = false;

  function solverPayload() {
    return solverState.report || {};
  }

  function drawSolverOptions() {
    const tab = state.tab === "sweep" ? "sweep" : "single";
    const options = D.solverOptions(tab, solverPayload());
    fill(solverSelect, options.map((item) => el("option", { value: item.key },
      item.label)));
    // 选中的后端若在当前 Tab 里不存在（切 Tab），退回该 Tab 的第一个可用后端
    const known = options.map((item) => item.key);
    if (!known.includes(solverChoice[tab])) {
      solverChoice[tab] = (options.find((item) => item.available) || options[0] || {}).key
        || D.defaultSolver();
    }
    solverSelect.value = solverChoice[tab];
    collectToggle.checked = Boolean(collectChoice[tab]);
    zeroTemplateRow.style.display = tab === "single" ? "" : "none";
    zeroTemplateToggle.checked = zeroTemplate;
    const chosen = options.find((item) => item.key === solverSelect.value) || {};
    const python = (solverPayload().python || {}).version || "";
    if (!solverState.report) {
      solverHint.textContent = "求解器能力读取中…";
    } else if (chosen.available === false) {
      solverHint.textContent = "该后端在当前环境不可用（Python " + (python || "?") + "）："
        + D.SOLVER_NEEDS_HINT + "请用 Python 3.10 的 .venv-solver 启动服务。";
    } else {
      solverHint.textContent = D.objectiveHint(solverSelect.value) + " 当前环境：Python " + (python || "?")
        + "；求解结果默认自动写入经验池（可手动关掉）。";
    }
  }

  zeroTemplateToggle.addEventListener("change", () => {
    zeroTemplate = Boolean(zeroTemplateToggle.checked);
  });

  solverSelect.addEventListener("change", () => {
    const tab = state.tab === "sweep" ? "sweep" : "single";
    solverChoice[tab] = solverSelect.value;
    // 经验池开关与求解器**不联动**：可选后端都会按后端默认落盘，勾选状态完全由用户决定
    // （drawSolverOptions 只回显本 Tab 记住的勾选）。
    drawSolverOptions();
  });
  collectToggle.addEventListener("change", () => {
    const tab = state.tab === "sweep" ? "sweep" : "single";
    collectTouched[tab] = true;
    collectChoice[tab] = Boolean(collectToggle.checked);
  });

  async function loadSolvers() {
    if (solverState.loading) return;
    solverState.loading = true;
    try {
      const data = await getJSON("/api/recommend/solvers");
      if (!pageAlive) return;
      solverState.report = D.solverState(data).report;
    } catch (err) {
      // 接口不可用时按「全部可用」处理（老服务端没有这个路由）；不阻断页面
      solverState.report = { solvers: [], hint: D.friendlyError(err) };
    } finally {
      solverState.loading = false;
      if (pageAlive) drawSolverOptions();
    }
  }

  function currentSolver() {
    return state.tab === "sweep" ? (solverChoice.sweep || D.defaultSolver())
      : (solverChoice.single || D.defaultSolver());
  }

  function currentCollect() {
    return state.tab === "sweep" ? Boolean(collectChoice.sweep)
      : Boolean(collectChoice.single);
  }

  /**
   * 经验池开关 → 请求体取值（M4-4②）。
   *
   * 用户没手动改过开关时返回 `undefined`：`data.js` 的 `fillSolverFields` 见到
   * 非布尔值就不写键，于是默认状态的请求体不多发 `collect_experience`（默认值按
   * 求解器口径由后端决定：pymoo 等新求解器默认落盘）。用户手动改过开关后明确发布尔值。
   */
  function collectValue() {
    const tab = state.tab === "sweep" ? "sweep" : "single";
    if (!collectTouched[tab]) return undefined;
    return currentCollect();
  }

  function solverForm() {
    return {
      solver: currentSolver(),
      mustInclude: mustIncludeInput.value,
      speedMargin: speedMarginInput.value,
      zeroTemplate: state.tab === "sweep" ? false : zeroTemplate === true,
      collectExperience: collectValue(),
    };
  }

  // ---------------------------------------------------------------- Tab
  const singlePane = el("div", { class: "rec-pane" });
  const sweepPane = el("div", { class: "rec-pane" });
  const tabButtons = {
    single: el("button", { class: "rec-tab active" }, "单守阵破阵（1 个守阵）"),
    sweep: el("button", { class: "rec-tab" }, "多守阵通用扫榜（守阵库）"),
  };
  function switchTab(tab) {
    state.tab = tab;
    for (const [key, button] of Object.entries(tabButtons)) {
      button.className = "rec-tab" + (key === tab ? " active" : "");
    }
    singlePane.style.display = tab === "single" ? "" : "none";
    sweepPane.style.display = tab === "sweep" ? "" : "none";
    drawSolverOptions();                     // M4：切 Tab 换该 Tab 的后端集合
  }
  tabButtons.single.addEventListener("click", () => switchTab("single"));
  tabButtons.sweep.addEventListener("click", () => switchTab("sweep"));
  c.append(el("div", { class: "rec-tabs" }, tabButtons.single, tabButtons.sweep),
    rulesBox, solverBox, singlePane, sweepPane, status.box);

  // ================================================================ 单守阵推荐
  const liveToggle = el("input", { type: "checkbox" });
  const liveChip = el("span", { class: "chip" }, "自动跟随：关");
  const liveNowBtn = el("button", {}, "读取最新实时守阵");
  const liveInfo = el("div", { class: "muted" }, "开启自动跟随后每 2 秒轮询 /api/recommend/live-opponent。");
  const searchInput = el("input", { type: "text", class: "wide", placeholder: "搜索玩家名 / UID / 精灵 ID / 文件名" });
  const opponentModeFilter = el("select", {},
    D.SWEEP_MODES.map((item) => el("option", { value: item.key }, item.label)));
  opponentModeFilter.value = state.mode;
  const searchBtn = el("button", {}, "查询守阵库");
  const opponentListBox = el("div", { class: "rec-opponent-list" });
  const selectedBox = el("div", { class: "rec-selected" });
  const budgetSelect = el("select", {}, D.BUDGETS.map((item) =>
    el("option", { value: item.key }, item.label)));
  budgetSelect.value = state.budget;
  const startBtn = el("button", { class: "primary" }, "开始推荐");
  const cancelBtn = el("button", {}, "取消");
  const jobProgressBox = el("div", { class: "rec-job" });
  const resultsBox = el("div", { class: "rec-results" });
  const gapsBox = el("div", { class: "rec-gaps" });

  singlePane.append(
    el("div", { class: "rec-section" },
      el("h3", {}, "守阵来源"),
      el("div", { class: "rec-live-row" }, liveToggle, el("span", {}, "自动跟随实时守阵"),
        liveChip, liveNowBtn),
      liveInfo,
      el("div", { class: "controls" }, searchInput, opponentModeFilter, searchBtn),
      opponentListBox),
    selectedBox,
    el("div", { class: "rec-section" },
      el("h3", {}, "推荐控制"),
      el("div", { class: "controls" }, "预算：", budgetSelect, startBtn, cancelBtn),
      jobProgressBox),
    el("h3", {}, "候选攻阵（相对排序）"),
    resultsBox,
    el("h3", {}, "养成差异提醒"),
    gapsBox);

  function selectedSummary() {
    const opponent = state.opponent;
    if (!opponent) return null;
    const activeScene = D.sceneForMode(state.mode) || opponent.scene || "—";
    return el("div", {},
      el("h3", {}, opponent.name || "—", "　",
        el("span", { class: "muted" },
          (opponent.taskName ? opponent.taskName + " · " : "")
          + "场景 " + activeScene
          + " · " + (opponent.rankText || "") + " · 战力 " + (opponent.powerText || "—")
          + (opponent.bi ? " · 防御之力 " + opponent.bi : ""))),
      el("div", { class: "rec-selected-body" },
        boardNode(opponent.formation, opponent.names),
        el("div", {},
          el("div", { class: "muted" }, "规则模式：" + ((D.modeInfo(state.mode) || {}).label || state.mode)),
          opponent.kind === "live" && opponent.liveMode === "arena"
            ? el("div", { class: "muted" }, "实时竞技场守阵（16_24_F）经典/传奇共用，推荐与场景以上方规则模式为准。")
            : null,
          el("div", { class: "muted" }, "预算：" + state.budget
            + "；种子与候选由后端按档位决定。"),
          el("div", { class: "muted" }, "推荐结果只作模拟参考，不承诺真实胜率。"))));
  }

  function drawSelected() {
    fill(selectedBox, selectedSummary() || el("div", { class: "muted" },
      "还没有选择守阵：从上方守阵库挑一条，或在 #/live 点「一键推荐攻阵」。"));
  }

  function drawOpponentList(rows) {
    if (!rows.length) {
      fill(opponentListBox, el("div", { class: "muted" }, "没有符合条件的守阵。"));
      return;
    }
    fill(opponentListBox,
      el("div", { class: "muted" }, "共 " + rows.length + " 条（点击一行选中）"),
      el("div", { class: "scroll" }, el("table", {},
        el("tr", {}, el("th", {}, "任务"), el("th", {}, "名次"), el("th", {}, "玩家"),
          el("th", { class: "num" }, "UID"), el("th", {}, "模式"), el("th", { class: "num" }, "战力"),
          el("th", { class: "num" }, "防御之力")),
        rows.map((row) => el("tr", { class: "rec-opponent-row",
          onclick: () => {
            state.opponent = row;
            // 守阵自带的模式/防御之力同步到规则区：否则默认 ranked 下点传奇守阵会在后端
            // 触发「模式与场景不一致」，排位守阵的 bi 也会丢。
            if (row.mode) {
              state.mode = row.mode;
              modeSelect.value = row.mode;
            }
            if (row.bi) {
              state.bi = Number(row.bi);
              biSelect.value = String(state.bi);
            }
            drawRules();
            drawSelected();
          } },
        el("td", {}, row.taskName || row.task),
        el("td", {}, row.rankText || "—"),
        el("td", {}, row.name),
        el("td", { class: "num" }, row.uid === null || row.uid === undefined ? "—" : String(row.uid)),
        el("td", {}, row.modeLabel),
        el("td", { class: "num" }, row.powerText),
        el("td", { class: "num" }, row.bi || "—"))))));
  }

  async function loadOpponents() {
    try {
      const data = await getJSON("/api/recommend/opponents?mode="
        + encodeURIComponent(opponentModeFilter.value)
        + "&limit=200&q=" + encodeURIComponent(searchInput.value || ""));
      state.opponentRows = (data.opponents || []).map(D.opponentRow);
      drawOpponentList(state.opponentRows);
    } catch (err) {
      fill(opponentListBox, el("div", { class: "error" }, "守阵库读取失败：" + D.friendlyError(err)));
    }
  }

  searchBtn.addEventListener("click", loadOpponents);
  opponentModeFilter.addEventListener("change", loadOpponents);

  budgetSelect.addEventListener("change", () => { state.budget = budgetSelect.value; });

  function drawJob(job) {
    const view = D.jobView(job);
    state.job = job;
    fill(jobProgressBox,
      el("div", { class: "controls" }, el("span", { class: "chip" + (view.running ? " active" : "") },
        view.statusText), el("span", { class: "muted" }, view.phase || ""),
        el("span", { class: "muted" }, view.elapsedText)),
      progressBar(view.percent),
      el("div", { class: "muted" }, view.message || ""),
      view.error ? el("div", { class: "error" }, view.error) : null);
    cancelBtn.disabled = !view.running;
  }

  function schedulePoll(kind) {
    if (!pageAlive) return;
    if (kind === "sweep") {
      if (sweepPollTimer) clearTimeout(sweepPollTimer);
      sweepPollTimer = setTimeout(() => { poll("sweep"); }, 1000);
    } else {
      if (singlePollTimer) clearTimeout(singlePollTimer);
      singlePollTimer = setTimeout(() => { poll("single"); }, 1000);
    }
  }

  async function poll(kind) {
    if (!pageAlive) return;
    const jobId = kind === "sweep"
      ? (state.sweepJob && state.sweepJob.job_id) : (state.job && state.job.job_id);
    if (!jobId) return;
    try {
      const job = await getJSON((kind === "sweep" ? "/api/recommend/sweep/jobs/" : "/api/recommend/jobs/")
        + encodeURIComponent(jobId));
      if (!pageAlive) return;                       // 请求回来时页面已经切走：不再画也不再排下一拍
      if (kind === "sweep") {
        state.sweepJob = job;
        drawSweepJob(job);
        if (job.status === "running") schedulePoll("sweep"); else drawSweepResult(job);
      } else {
        state.job = job;
        drawJob(job);
        if (job.status === "running") schedulePoll("single"); else drawRecommendResult(job);
      }
    } catch (err) {
      setStatus("轮询任务失败：" + D.friendlyError(err), true);
      if (pageAlive) schedulePoll(kind);
    }
  }

  async function startRecommend() {
    if (!state.opponent) { setStatus("先选一条守阵（守阵库或实时对手）", true); return; }
    const solverName = currentSolver();
    // 旧版局部搜索移除后不再有「恒可用」的后端：所有后端一视同仁做可用性校验
    if (!D.solverState(solverState.report || {}).isAvailable(solverName)) {
      setStatus("所选求解器后端在当前环境不可用（需 .venv-solver）；请改用其它可用后端，"
        + "或按求解器面板的提示启动 Python 3.10 环境。", true);
      return;
    }
    const must = D.mustIncludeIds(mustIncludeInput.value);
    if (must.invalid.length) {
      setStatus("必带精灵编号不合法：" + must.invalid.join("、"), true);
      return;
    }
    const bans = currentBans();
    if (bans.invalid.length) { setStatus("禁选编号不合法：" + bans.invalid.join("、"), true); return; }
    state.bans = bans;
    const opponent = state.opponent;
    const body = D.recommendBody(Object.assign({
      mode: state.mode, budget: state.budget, bans,
      opponentId: opponent.task && opponent.uid !== null && opponent.uid !== undefined
        ? opponent.task + ":" + opponent.uid : null,
      opponent: opponent.kind === "live" ? (opponent.message || null) : null,
      // 16_24_F 经典/传奇共用协议：scene 始终跟用户当前选中的规则模式走，不传守阵旧 scene
      scene: D.sceneForMode(state.mode),
      captureFile: opponent.captureFile || null,
      // 排位防御之力：只有排位模式有意义（后端也会再校验一次）
      bi: state.mode === "ranked" ? state.bi : null,
    }, solverForm()));
    startBtn.disabled = true;
    state.selectedRank = 1;
    setStatus("正在提交推荐任务…");
    fill(resultsBox, "");
    fill(gapsBox, "");
    try {
      state.job = await postJSON("/api/recommend/jobs", body);
      drawJob(state.job);
      setStatus("任务已提交：" + state.job.job_id);
      schedulePoll("single");
    } catch (err) {
      setStatus("提交失败：" + D.friendlyError(err), true);
      startBtn.disabled = false;
    }
  }

  startBtn.addEventListener("click", startRecommend);
  cancelBtn.addEventListener("click", async () => {
    if (!state.job || !state.job.job_id) return;
    cancelBtn.disabled = true;
    try {
      const data = await postJSON("/api/recommend/jobs/" + encodeURIComponent(state.job.job_id) + "/cancel", {});
      if (data && data.job) drawJob(data.job);
    } catch (err) {
      setStatus("取消失败：" + D.friendlyError(err), true);
    }
  });

  // 复制成功之后**静默**把我方当前出战阵型码上报给服务端（失败不阻塞复制体验）：
  // 服务端只落一个 data/pvp_benchmarks/.active_attack_code.json，live 采集新战报时才用它
  // 与战报 own_team 的出战主精灵核验，一致才自动绑定（诚实红线：核验不过就拒绑）。
  async function reportActiveCode(code, scene) {
    const text = String(code || "").trim();
    if (!text) return;
    try {
      await postJSON("/api/pvp/active-attack-code", {
        code: text, scene: scene || null, source: "recommend-page"});
    } catch (err) { /* 静默失败：不影响复制，也不谎称已上报 */ }
  }

  function copyButton(code, label, activeScene) {
    const button = el("button", {}, label || "复制阵型代码");
    button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(String(code || ""));
        button.textContent = "已复制（养成不随代码同步）";
        setStatus(D.copyNotice());
      } catch (err) {
        button.textContent = "复制失败，请手动全选";
        setStatus("浏览器不允许写剪贴板：" + D.friendlyError(err), true);
        return;
      }
      const scene = activeScene === undefined ? D.sceneForMode(state.mode) : activeScene;
      reportActiveCode(code, scene);
    });
    return button;
  }

  function simButton(row) {
    const button = el("button", {}, "带入 #/sim 复验");
    button.addEventListener("click", async () => {
      await toSimulator(row.code, state.opponent);
    });
    return button;
  }

  function lineupText(lineup, names) {
    if (!lineup) return "—";
    const nameMap = names || state.petNames || {};
    const labelOf = (item) => {
      const raw = item.name || nameMap[String(item.race)];
      return raw ? shortName(raw) : ("#" + item.race);
    };
    const mains = (lineup.mains || []).map(labelOf).join(" / ");
    const links = (lineup.links || []).map((item) => (item.kind || "关联") + " " + labelOf(item)).join("；");
    const hero = lineup.hero ? "英雄技 " + lineup.hero : "无英雄技";
    const psychic = lineup.psychic ? "通灵技 " + lineup.psychic : "无通灵技";
    const transforms = (lineup.transforms || []).map((item) =>
      "元能技 " + item.skill_id + (item.slot === null || item.slot === undefined
        ? "" : "（" + (item.slot + 1) + " 号格）")).join("；");
    return mains + (links ? "；" + links : "") + "（" + hero + "；" + psychic + (transforms ? "；" + transforms : "") + "）";
  }

  function stopPropagation(node) {
    node.addEventListener("click", (event) => {
      if (event && typeof event.stopPropagation === "function") event.stopPropagation();
    });
    return node;
  }

  function drawRecommendResult(job, skipFetch) {
    const view = D.jobView(job);
    startBtn.disabled = view.running;
    cancelBtn.disabled = !view.running;
    if (view.status === "failed") {
      fill(resultsBox, el("div", { class: "error" }, "推荐失败：" + (view.error || "未知原因")));
      return;
    }
    if (view.status === "cancelled") {
      fill(resultsBox, el("div", { class: "muted" }, "任务已取消；已完成的候选可能不完整。"));
      return;
    }
    const result = job.result || {};
    rememberNamesFromResult(result);
    if (!skipFetch) ensureResultPetNames(job);
    const rows = D.rankingRows(result);
    if (!rows.length) {
      fill(resultsBox, el("div", { class: "muted" },
        "没有可展示的候选" + (result.error ? "：" + result.error : "。")));
      return;
    }
    if (!rows.some((row) => row.rank === state.selectedRank)) {
      state.selectedRank = rows[0].rank;
    }
    const nodes = [el("div", { class: "muted" },
      "模式：" + (result.mode_label || state.mode) + "；禁选："
      + "精灵 " + ((result.bans || {}).banned_species || []).length + " 个、英雄技 "
      + ((result.bans || {}).banned_heroes || []).length + " 个、通灵技 "
      + ((result.bans || {}).banned_psychics || []).length + " 个；"
      + "口径：" + D.REFERENCE_NOTE)];
    // M4：求解器后端 / 帕累托前沿 / 网格覆盖率与 QD / 经验池已记录条数
    // Phase 2 修复 4（2026-12-09）：背包快照过期横幅。后端已把 `result.roster_freshness`
    // 透传到 /api/recommend/jobs；这里只在真正过期时画一条告警，stale=false 或缺字段
    // **不插入空节点**（`freshnessView` 的 available/stale 两级判定）。
    const freshness = D.freshnessView(result);
    if (freshness.available && freshness.stale) {
      const warnText = el("span", {}, "⚠ " + freshness.text);
      const warnBtn = el("button", { class: "rec-warn-refresh" }, "从游戏内存刷新");
      const warnNote = el("span", { class: "rec-warn-note" });
      warnBtn.addEventListener("click", async (event) => {
        if (event && typeof event.stopPropagation === "function") event.stopPropagation();
        warnBtn.disabled = true;
        try {
          const res = await apiClient.rosterLiveScan({});
          fill(warnNote, rosterLiveScanLine(res));
          if (res && res.reason !== "no_game") fill(warnText, "⚠ 已刷新，面板以这次同步为准；重新发起推荐即用最新背包。");
        } catch (err) {
          fill(warnNote, "刷新失败：" + (err && err.message ? err.message : err));
        } finally {
          warnBtn.disabled = false;
        }
      });
      nodes.push(el("div", { class: "rec-warn", "data-role": "roster-freshness" },
        warnText, " ", warnBtn, warnNote));
    }
    const badges = D.solverBadges(result);
    if (badges.length) {
      nodes.push(el("div", { class: "rec-badges" }, badges.map((item) =>
        el("span", { class: "rec-badge", "data-role": "result-badge" }, item.label))));
    }
    const cmp = D.paretoCompare(result);
    if (cmp.available) {
      nodes.push(el("div", { class: "rec-pareto-compare" },
        el("div", { class: "rec-pareto-title" }, "帕累托前沿权衡对比（目标1 胜率 × 目标2 稳健性）"),
        el("div", { class: "rec-pareto-items" }, cmp.items.map((it) => el("div", { class: "rec-pareto-item" },
          el("span", { class: "rec-badge" }, "帕累托 · " + (it.paretoTag || "前沿权衡")),
          el("span", {}, "#" + it.rank + " " + it.label),
          el("span", { class: "muted" }, "胜率 " + it.weightedText + " · 稳健性 " + (it.robustness === undefined ? "—" : Number(it.robustness).toFixed(2))))))));
    }
    nodes.push(el("div", { class: "rec-cards" }, rows.map((row) => {
      const mergedNames = Object.assign({}, state.petNames, D.namesFromLineup(row.lineup));
      const card = el("div", { class: "rec-card" + (row.rank === state.selectedRank ? " active" : ""),
        onclick: () => { state.selectedRank = row.rank; drawRecommendResult(job, true); drawGaps(job, row.rank); } },
      el("div", { class: "rec-card-head" }, el("span", { class: "rec-rank" }, "#" + row.rank),
        row.isParetoFront ? el("span", { class: "rec-badge" }, "帕累托 · " + (row.paretoTag || "前沿权衡")) : null,
        el("span", {}, row.label),
        el("span", { class: "muted" }, row.counts ? "（" + row.counts + " 胜场）" : "")),
      el("div", { class: "rec-wilson" },
        el("span", {}, "Wilson 95%：" + (row.wilson ? row.wilson.text : "—")),
        el("span", { class: "muted" }, " 参考胜率 " + row.weightedText + "（不是承诺）")),
      row.wilson ? el("div", { class: "rec-wilson-bar" },
        el("div", { class: "rec-wilson-fill", style: "left:" + row.wilson.leftPct.toFixed(1)
          + "%;width:" + Math.max(1, row.wilson.widthPct).toFixed(1) + "%" })) : null,
      boardNode(D.formationFromLineup(row.lineup), mergedNames),
      row.objectiveMode === "multi_objective" ? el("div", { class: "rec-dual" },
        el("span", {}, "目标1 综合胜率 " + row.weightedText),
        el("span", {}, "目标2 实战稳健性 " + (row.robustness === undefined ? "—" : Number(row.robustness).toFixed(2))))
        : (row.objectiveMode === "single_objective" ? el("div", { class: "rec-dual" },
          el("span", {}, "🎯 单目标 · 纯胜率优先 " + row.weightedText)) : null),
      el("div", { class: "muted" }, "阵容：" + lineupText(row.lineup, mergedNames)),
      el("div", { class: "muted" }, "搜索变更："
        + ((row.raw && (row.raw.mutation_note || row.raw.operator)) || "模板/守阵迁移基线")),
      el("div", { class: "rec-code" }, "阵型代码：" + (row.code || "—")),
      el("div", { class: "controls" }, stopPropagation(copyButton(row.code)),
        stopPropagation(simButton(row))));
      return card;
    })));
    fill(resultsBox, nodes);
    drawGaps(job, state.selectedRank);
  }

  function drawGaps(job, rank) {
    const result = (job && job.result) || {};
    const payload = (result.build_gaps || {})[String(rank)];
    const view = D.gapView(payload || { available: false, reason: "该候选没有养成差异数据" });
    if (!view.available) {
      fill(gapsBox, el("div", { class: "muted" }, view.note || "没有养成差异数据"));
      return;
    }
    fill(gapsBox,
      el("div", { class: "muted" }, (view.summary && view.summary.text) || "",
        "；数据来自 output/roster.json；" + D.REDLINES[1]),
      el("div", { class: "scroll" }, el("table", {},
        el("tr", {}, el("th", {}, "号格"), el("th", {}, "精灵"), el("th", {}, "拥有"),
          el("th", {}, "等级"), el("th", {}, "战力"), el("th", {}, "严重度"), el("th", {}, "差距与建议")),
        view.items.map((item) => el("tr", {},
          el("td", {}, item.posText),
          el("td", {}, item.name, el("div", { class: "muted" }, "#" + item.speciesId
            + (item.baseSpeciesId && item.baseSpeciesId !== item.speciesId
              ? "（本体 " + item.baseSpeciesId + "）" : ""))),
          el("td", {}, item.owned ? "是" : "否"),
          el("td", { class: "num" }, item.level === null || item.level === undefined ? "—" : String(item.level)),
          el("td", { class: "num" }, item.power === null || item.power === undefined ? "—" : fmt(item.power)),
          el("td", {}, el("span", { class: "rec-sev rec-sev-" + item.severity }, item.severityLabel)),
          el("td", {}, item.gaps.length
            ? item.gaps.map((gap) => el("div", {}, "[" + gap.severityLabel + "] " + gap.detail
              + (gap.suggestion ? "（建议：" + gap.suggestion + "）" : "")))
            : item.summary))))));
  }

  // 实时守阵
  function syncModeFromLive(view) {
    if (!view || !view.mode) return;
    // 16_24_F 实时竞技场协议在经典（6+1）与传奇（5+1）里完全共用：
    // 若用户已经处于传奇或经典模式，新到 arena 守阵时保留用户当前选择，不强行改回经典。
    if (view.liveMode === "arena"
        && (state.mode === "arena_legend" || state.mode === "arena_classic")) {
      return;
    }
    state.mode = view.mode;
  }

  function applyLive(view) {
    if (!view) return false;
    if (view.fingerprint && view.fingerprint === state.lastFingerprint) return false;
    state.lastFingerprint = view.fingerprint || "";
    state.lastLiveAt = Date.now();
    if (state.autoFollow) {
      state.opponent = view;
      syncModeFromLive(view);
      if (view.bi) state.bi = view.bi;
      modeSelect.value = state.mode;
      biSelect.value = String(state.bi);
      drawRules();
      drawSelected();
    }
    liveChip.textContent = "自动跟随：开（" + (view.name || "实时对手") + "）";
    return true;
  }

  async function pollLive() {
    if (!pageAlive || !state.autoFollow) return;
    try {
      const data = await getJSON("/api/recommend/live-opponent");
      const view = D.liveOpponentView(data);
      applyLive(view);
      if (!view) liveChip.textContent = "自动跟随：开（等待守阵…）";
    } catch (err) {
      liveChip.textContent = "自动跟随：开（读取失败）";
    }
    if (pageAlive && state.autoFollow) liveTimer = setTimeout(pollLive, 2000);
  }

  liveToggle.addEventListener("change", () => {
    state.autoFollow = Boolean(liveToggle.checked);
    if (state.autoFollow) {
      liveChip.textContent = "自动跟随：开";
      pollLive();
    } else {
      if (liveTimer) { clearTimeout(liveTimer); liveTimer = null; }
      liveChip.textContent = "自动跟随：关";
    }
  });
  liveNowBtn.addEventListener("click", async () => {
    try {
      const data = await getJSON("/api/recommend/live-opponent");
      const view = D.liveOpponentView(data);
      if (!view) { liveInfo.textContent = data.reason || "还没有实时守阵"; return; }
      state.autoFollow = true;
      liveToggle.checked = true;
      state.opponent = view;
      syncModeFromLive(view);
      if (view.bi) state.bi = view.bi;
      modeSelect.value = state.mode;
      biSelect.value = String(state.bi);
      drawRules();
      drawSelected();
      liveChip.textContent = "自动跟随：开（" + view.name + "）";
      liveInfo.textContent = "已载入实时守阵；自动跟随已开启。";
    } catch (err) {
      liveInfo.textContent = "读取实时守阵失败：" + D.friendlyError(err);
    }
  });

  // ================================================================ 扫榜
  const sweepModeSelect = el("select", {}, D.SWEEP_MODES.map((item) =>
    el("option", { value: item.key }, item.label)));
  sweepModeSelect.value = "all";
  const sweepWeightSelect = el("select", {}, D.WEIGHT_MODES.map((item) =>
    el("option", { value: item.key }, item.label)));
  sweepWeightSelect.value = "rank";
  const maxCandidatesInput = el("input", { type: "number", min: "1", max: "20", value: "5" });
  const maxOpponentsInput = el("input", { type: "number", min: "1", placeholder: "全部" });
  const seedsInput = el("input", { type: "number", min: "1", max: "30", value: "2" });
  // M4：互补阵容包套数（1~6）与锚点池规模（5~50，留空按档位）
  const portfolioSizeInput = el("input", { type: "number", min: "1", max: "6", value: "3",
    "data-role": "portfolio-size-input", title: "互补阵容包套数（1~6，默认 3）" });
  const anchorSizeInput = el("input", { type: "number", min: "5", max: "50",
    "data-role": "anchor-size-input", placeholder: "按档位",
    title: "锚点守阵池规模（5~50；留空按预算档位）" });
  const codesInput = el("textarea", { rows: "3", class: "wide",
    placeholder: "可选：自定义 AQ…LEGEND 阵型代码（每行一个；留空则用当前模式模板候选）" });
  const sweepStartBtn = el("button", { class: "primary" }, "开始扫榜");
  const sweepCancelBtn = el("button", {}, "取消");
  const sweepProgressBox = el("div", { class: "rec-job" });
  const leaderboardBox = el("div", { class: "rec-leaderboard" });
  const sweepDetailBox = el("div", { class: "rec-sweep-detail" });

  sweepPane.append(
    el("div", { class: "rec-section" },
      el("h3", {}, "扫榜参数"),
      el("div", { class: "controls" }, "模式：", sweepModeSelect, "加权：", sweepWeightSelect),
      el("div", { class: "controls" }, "候选上限 ", maxCandidatesInput,
        " 守阵上限 ", maxOpponentsInput, " 种子 ", seedsInput,
        " 互补阵容包 ", portfolioSizeInput, " 锚点池 ", anchorSizeInput),
      codesInput,
      el("div", { class: "controls" }, sweepStartBtn, sweepCancelBtn)),
    sweepProgressBox,
    el("h3", {}, "加权通吃率排行榜"),
    leaderboardBox, sweepDetailBox);

  function drawSweepJob(job) {
    const view = D.jobView(job);
    state.sweepJob = job;
    fill(sweepProgressBox,
      el("div", { class: "controls" }, el("span", { class: "chip" + (view.running ? " active" : "") },
        view.statusText), el("span", { class: "muted" }, view.phase || ""),
        el("span", { class: "muted" }, view.elapsedText)),
      progressBar(view.percent),
      el("div", { class: "muted" }, view.message || ""),
      view.error ? el("div", { class: "error" }, view.error) : null);
    sweepCancelBtn.disabled = !view.running;
  }

  async function startSweep() {
    const solverName = currentSolver();
    // M4-3：所有**会提前 return 的校验**必须排在「禁用按钮 + 清空结果区」之前——
    // 旧写法先锁按钮再校验后端可用性，一旦不可用就直接 return，按钮永久卡在 disabled。
    // 所有后端都做可用性校验（旧版局部搜索移除后不再有「恒可用」的后端）
    if (!D.solverState(solverState.report || {}).isAvailable(solverName)) {
      setStatus("该 Tab 的求解器后端在当前环境不可用（需 .venv-solver），请改用其它可用后端"
        + "或按提示启动 Python 3.10 环境。", true);
      return;
    }
    const must = D.mustIncludeIds(mustIncludeInput.value);
    if (must.invalid.length) {
      setStatus("必带精灵编号不合法：" + must.invalid.join("、"), true);
      return;
    }
    const form = Object.assign({
      mode: sweepModeSelect.value, weight: sweepWeightSelect.value,
      maxCandidates: Number(maxCandidatesInput.value || 5),
      maxOpponents: Number(maxOpponentsInput.value || 0),
      seeds: Number(seedsInput.value || 2),
      codes: codesInput.value || "", bans: currentBans(),
      portfolioSize: Number(portfolioSizeInput.value || 3),
      anchorSize: Number(anchorSizeInput.value || 0),
    }, solverForm());
    if (form.bans.invalid.length) {
      setStatus("禁选编号不合法：" + form.bans.invalid.join("、"), true);
      return;
    }
    sweepStartBtn.disabled = true;
    fill(leaderboardBox, "");
    fill(sweepDetailBox, "");
    setStatus("正在提交扫榜任务…");
    try {
      state.sweepJob = await postJSON("/api/recommend/sweep/jobs", D.sweepBody(form));
      drawSweepJob(state.sweepJob);
      setStatus("扫榜任务已提交：" + state.sweepJob.job_id);
      schedulePoll("sweep");
    } catch (err) {
      setStatus("提交失败：" + D.friendlyError(err), true);
      sweepStartBtn.disabled = false;
    }
  }

  sweepStartBtn.addEventListener("click", startSweep);
  sweepCancelBtn.addEventListener("click", async () => {
    if (!state.sweepJob || !state.sweepJob.job_id) return;
    sweepCancelBtn.disabled = true;
    try {
      const data = await postJSON("/api/recommend/sweep/jobs/"
        + encodeURIComponent(state.sweepJob.job_id) + "/cancel", {});
      if (data && data.job) drawSweepJob(data.job);
    } catch (err) {
      setStatus("取消失败：" + D.friendlyError(err), true);
    }
  });

  function drawSweepResult(job) {
    const view = D.jobView(job);
    sweepStartBtn.disabled = view.running;
    sweepCancelBtn.disabled = !view.running;
    if (view.status === "failed") {
      fill(leaderboardBox, el("div", { class: "error" }, "扫榜失败：" + (view.error || "未知原因")));
      return;
    }
    const result = job.result || {};
    const rows = D.rankingRows(result);
    if (!rows.length) {
      fill(leaderboardBox, el("div", { class: "muted" },
        "没有可展示的扫榜结果" + (result.error ? "：" + result.error : "。")));
      return;
    }
    state.sweepRows = rows;
    const info = result.weight_info || {};
    // M4：求解器徽章 + 帕累托权衡对比 + 单套最强通吃阵 / 互补阵容包（Oracle 联合覆盖率与提升 pp）
    const badges = D.solverBadges(result);
    const portfolio = D.portfolioView(result);
    const sweepCmp = D.paretoCompare(result);
    fill(leaderboardBox,
      el("div", { class: "muted" },
        "模式：" + (result.mode_label || result.mode) + "；加权：" + (result.weight_label || result.weight_mode)
        + "；守阵 " + (result.total_opponents || 0) + " 条；完成 " + (result.done_jobs || 0)
        + "/" + (result.total_jobs || 0) + " 组；耗时 " + (result.elapsed_s || 0) + " s"
        + (result.cancelled ? "；已取消（只展示已完成部分）" : "")),
      badges.length ? el("div", { class: "rec-badges" }, badges.map((item) =>
        el("span", { class: "rec-badge", "data-role": "result-badge" }, item.label))) : null,
      sweepCmp.available ? el("div", { class: "rec-pareto-compare" },
        el("div", { class: "rec-pareto-title" }, "帕累托前沿权衡对比（目标1 加权胜率 × 目标2 覆盖/保底）"),
        el("div", { class: "rec-pareto-items" }, sweepCmp.items.map((it) => el("div", { class: "rec-pareto-item" },
          el("span", { class: "rec-badge" }, "帕累托 · " + (it.paretoTag || "前沿权衡")),
          el("span", {}, "#" + it.rank + " " + it.label),
          el("span", { class: "muted" }, "加权胜率 " + it.weightedText + " · 保底质量 "
            + (it.quality === undefined || it.quality === null ? "—" : Number(it.quality).toFixed(2))))))) : null,
      portfolio.single ? el("div", { class: "rec-portfolio" },
        el("h4", {}, "单套最强通吃阵"),
        el("div", { class: "muted" }, "#" + portfolio.single.rank + "　加权通吃 "
          + portfolio.single.weightedText + "　" + portfolio.single.coverage.text70),
        el("code", {}, portfolio.single.code || "—")) : null,
      portfolio.selected.length ? el("div", { class: "rec-portfolio" },
        el("h4", {}, "互补阵容包（" + portfolio.selected.length + " 套）"),
        el("div", { class: "muted" }, portfolio.oracle.text + "，提升 "
          + (portfolio.oracle.gainPp >= 0 ? "+" : "") + Number(portfolio.oracle.gainPp).toFixed(1)
          + " 个百分点"),
        portfolio.selected.map((entry, idx) => el("div", { class: "rec-portfolio-item" },
          // M4-4①：互补阵容包按顺序标 A 阵 / B 阵 / C 阵（旧实现全是硬编码「A 阵」），
          // 每套都带一键复制（复用页面既有的 copyButton，不另造复制逻辑）。
          el("span", { class: "muted" }, String.fromCharCode(65 + idx) + " 阵 #"
            + (entry.rankOverall || entry.rank)
            + "　加权通吃 " + entry.weightedText
            + (entry.coverageText ? "　>=70% " + entry.coverageText : "")
            + (entry.marginalGain === undefined || entry.marginalGain === null
              ? "" : "　边际新增 " + entry.marginalGain + " 条")),
          el("code", {}, entry.code || "—"),
          el("div", { class: "controls" },
            copyButton(entry.code, "复制 " + String.fromCharCode(65 + idx) + " 阵代码")),
          entry.targets.length ? el("div", { class: "muted" }, "主打守阵："
            + entry.targets.slice(0, 4).map((item) => item.label + "（" + item.winText + "）")
              .join("；")) : null))) : null,
      el("div", { class: "muted" }, "加权口径：" + (info.formula || "—")),
      el("div", { class: "scroll" }, el("table", {},
        el("tr", {}, el("th", {}, "#"), el("th", {}, "来源/阵容"), el("th", { class: "num" }, "加权通吃"),
          el("th", {}, "Wilson 95%"), el("th", { class: "num" }, ">=50%"), el("th", { class: "num" }, ">=70%"),
          el("th", {}, "代码")),
        rows.map((row) => el("tr", { class: "rec-leaderboard-row",
          onclick: () => { state.expandedRank = state.expandedRank === row.rank ? null : row.rank; drawSweepDetail(job); } },
        el("td", {}, "#" + row.rank),
        el("td", {}, row.label,
          row.isParetoFront ? el("span", { class: "rec-badge" }, "帕累托 · " + (row.paretoTag || "前沿权衡")) : null,
          el("div", { class: "muted" }, row.summary)),
        el("td", { class: "num" }, row.weightedText),
        el("td", {}, row.wilson ? row.wilson.text : "—"),
        el("td", { class: "num" }, String(row.coverage.c50)),
        el("td", { class: "num" }, String(row.coverage.c70)),
        el("td", {}, el("code", {}, row.code), el("div", { class: "controls" },
          stopPropagation(copyButton(row.code, "复制")))))))));
    drawSweepDetail(job);
  }

  function drawSweepDetail(job) {
    const result = (job && job.result) || {};
    const rows = D.rankingRows(result);
    const row = rows.find((item) => item.rank === state.expandedRank);
    if (!row) { fill(sweepDetailBox, ""); return; }
    const detail = D.matchupRows(row.raw);
    const table = (title, items) => el("div", {},
      el("h4", {}, title),
      items.length ? el("div", { class: "scroll" }, el("table", {},
        el("tr", {}, el("th", {}, "守阵"), el("th", {}, "模式"), el("th", {}, "名次"),
          el("th", { class: "num" }, "权重"), el("th", { class: "num" }, "胜率"), el("th", {}, "Wilson")),
        items.map((item) => el("tr", {},
          el("td", {}, item.name), el("td", {}, item.modeLabel), el("td", {}, item.rankText),
          el("td", { class: "num" }, item.weightText), el("td", { class: "num" }, item.winText),
          el("td", {}, item.wilson ? item.wilson.text : "—"))))) : el("div", { class: "muted" }, "无"));
    fill(sweepDetailBox,
      el("h3", {}, "#" + row.rank + " 守阵克制明细"),
      el("div", { class: "controls" }, copyButton(row.code, "复制该攻阵阵型代码")),
      table("最克守阵", detail.best),
      table("最怕守阵", detail.worst),
      el("details", {}, el("summary", {}, "全部守阵明细（" + detail.matchups.length + " 条）"),
        table("逐守阵胜率", detail.matchups)),
      el("div", { class: "muted" }, D.REDLINES.join("；") + "。" + D.REFERENCE_NOTE));
  }

  // ================================================================ 交接与清理

  function applyHandoff(payload) {
    if (!payload) return;
    state.mode = payload.mode || state.mode;
    state.bi = payload.bi || state.bi;
    modeSelect.value = state.mode;
    biSelect.value = String(state.bi);
    state.opponent = {
      kind: payload.source === "live" ? "live" : "library",
      name: payload.name || (payload.opponent && payload.opponent.name) || "交接守阵",
      uid: payload.uid,
      mode: payload.mode, scene: payload.scene, bi: payload.bi,
      rankText: "交接", powerText: "—", task: "",
      formation: payload.formation || { ps: [], sc: {} },
      names: payload.names || {},
      message: payload.opponent || null,
    };
    switchTab("single");
    drawRules();
    drawSelected();
    setStatus("已从实时对手载入守阵：" + state.opponent.name + "（模式 "
      + ((D.modeInfo(state.mode) || {}).label || state.mode) + "）");
  }

  async function toSimulator(code, opponent) {
    if (!code) { setStatus("这套候选没有阵型代码", true); return; }
    try {
      const decoded = await postJSON("/api/formation/decode", { code });
      const formation = decoded.formation || { ps: [], sc: {} };
      const affix = Number.isInteger(formation.a) ? formation.a : 0;
      const stores = await import("../sim/store.js");
      const patch = { scene: D.sceneForMode(state.mode) || "经典竞技场",
        left: { formation, affix, extras: {}, pvp: { code } } };
      if (opponent && opponent.kind === "live" && opponent.message) {
        patch.right = { formation: opponent.formation || { ps: [], sc: {} },
          pvp: { message: opponent.message, names: opponent.names || {} } };
      } else if (opponent && opponent.task && opponent.uid !== null && opponent.uid !== undefined) {
        const detail = await getJSON("/api/arena/defend?task=" + encodeURIComponent(opponent.task)
          + "&uid=" + encodeURIComponent(opponent.uid));
        patch.right = { formation: detail.formation || { ps: [], sc: {} },
          affix: (detail.extra && detail.extra.affix) || 0, extras: {},
          pvp: { arena: { task: opponent.task, uid: detail.uid, name: detail.name,
            file: detail.file || null },
            names: detail.names || {},
            label: { player: detail.name, rank: detail.rank, task: opponent.taskName,
              scene: D.sceneForMode(state.mode) } } };
      }
      stores.setState(patch);
      location.hash = "#/sim";
    } catch (err) {
      setStatus("带入模拟器失败：" + D.friendlyError(err), true);
    }
  }

  function dispose() {
    pageAlive = false;
    stopTimers();
    if (hashHandler) {
      window.removeEventListener("hashchange", hashHandler);
      hashHandler = null;
    }
  }

  switchTab("single");
  drawRules();
  drawSolverOptions();
  drawSelected();
  drawJob(null);

  // 首次数据：规则（含持久化禁选）+ 守阵库
  try {
    state.rules = await getJSON("/api/recommend/rules");
    drawRules();
  } catch (err) {
    rulesHint.textContent = "规则接口不可用：" + D.friendlyError(err) + "（仍可用默认模式）";
  }
  const handoff = D.decodeHandoff(storageGet(D.HANDOFF_KEY));
  if (handoff) {
    storageRemove(D.HANDOFF_KEY);
    applyHandoff(handoff);
  }
  if (D.normalizeMode(params.get("mode"), null)) {
    state.mode = D.normalizeMode(params.get("mode"), null);
    modeSelect.value = state.mode;
    drawRules();
  }
  if (Number(params.get("bi")) > 0) {
    state.bi = Number(params.get("bi"));
    biSelect.value = String(state.bi);
  }
  // M4：能力列表与守阵库并行加载（有一个失败都不阻断页面）
  await Promise.all([loadOpponents(), loadSolvers()]);

  hashHandler = () => {
    if (!String(location.hash || "").startsWith("#/recommend")) dispose();
  };
  window.addEventListener("hashchange", hashHandler);
}
