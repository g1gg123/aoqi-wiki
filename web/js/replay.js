// 单场重放：标题 + 模块标签 + 协议诊断 + 差异列表 + 九宫格 + 时间轴 + 详情。mountReplay 只依赖传入数据，可复用。
import { api } from "./api.js";
import { el, fill, fmt, keyActivate, rateClass, shortName } from "./util.js";
import { foldState } from "./state.js";
import { renderBoard } from "./board.js";
import { buildIndex } from "./sim/meta.js";
import { createTimeline } from "./timeline.js";
import { renderDetail } from "./detail.js";
import { buildDiagnostics, locateRecord, locateRecordIndex, renderDiagnostics } from "./diagnostics.js";
import { readFilters, readUnit, readView, renderSimRecords, saveFilters, saveUnit, saveView } from "./simrecords.js";

const DAMAGE_KEYS = ["damage_single", "damage_multi", "damage_range"];
// 模拟回放里默认隐藏的记录边界标记（查看器真实重放的默认隐藏集合不变）
const SIM_HIDDEN_EVENTS = ["完整回合开始", "完整回合结束", "出手结束"];

/**
 * 单位列表 → 图鉴元信息索引（`{raceId: metaFromPet(...)}`），只用来给九宫格补属性/职业图标。
 *
 * 纯装饰用途：拿不到就返回 `{}`（官方资源不可用、旧数据没有 race_id、接口失败都不影响页面），
 * 九宫格照常显示头像占位与全部文本。**不会**因为这里失败而让重放页报错。
 */
export async function unitMetaIndex(units) {
  const races = [];
  for (const u of units || []) {
    const race = u && u.race_id;
    if (race === null || race === undefined || !Number.isFinite(Number(race))) continue;
    if (!races.includes(Number(race))) races.push(Number(race));
  }
  if (!races.length) return {};
  try {
    const catalog = await api.catalog({ race: races.join(",") });
    return buildIndex((catalog && catalog.pets) || []);
  } catch (err) {
    return {};
  }
}

function damageDiffs(samples, key) {
  return (samples || []).filter((s) => {
    if (key === "damage_range") return s.range && !(s.range[0] <= s.actual && s.actual <= s.range[1]);
    if (s.skip || s.predicted === null || s.predicted === undefined) return false;
    if (Math.abs(s.actual - s.predicted) < 0.5) return false;
    return key === "damage_single" ? s.hits_in_action === 1 : s.hits_in_action !== 1;
  }).map((s) => ({ module: key, record: s.action_index, round: s.round, unit: s.actor, target: s.target,
    expected: s.actual, predicted: s.predicted, range: s.range, sample: s }));
}

function allDiffs(data) {
  const out = [];
  for (const c of data.checks || []) {
    if (DAMAGE_KEYS.includes(c.key)) out.push(...damageDiffs(data.damage_samples, c.key));
    else for (const d of c.differences || []) out.push(Object.assign({ module: c.key }, d));
  }
  return out.sort((a, b) => (a.record ?? -1) - (b.record ?? -1));
}

export function mountReplay(c, data, options) {
  const log = data.log || [];
  const legacy = log.length > 0 && !("record" in log[0]);
  const units = data.units || [];
  const names = Object.fromEntries(units.map((u) => [u.uid, shortName(u.name)]));
  const nameOf = (uid) => names[uid] || uid;
  const checks = data.checks || [];
  const moduleName = Object.fromEntries(checks.map((x) => [x.key, x.name]));
  const diffs = allDiffs(data);
  let module = options.module || null;
  let selectedDiff = null;

  const samples = data.damage_samples || [];
  const exact = samples.filter((s) => !s.skip && s.predicted != null && Math.abs(s.actual - s.predicted) < 0.5).length;
  const total = samples.filter((s) => !s.skip && s.predicted != null).length;
  const fit = samples.filter((s) => !s.skip && s.predicted != null && (Math.abs(s.actual - s.predicted) < 0.5 ||
    (s.range && s.range[0] <= s.actual && s.actual <= s.range[1]))).length;

  // simulated：试用模拟的独立运行，没有战报可对照，不显示一致率与旧版提示
  const simulated = !!options.simulated;
  // 图鉴元信息（属性/职业图标）由调用方传入：mountReplay 依旧只依赖传入数据，不自己发请求
  const metaIndex = options.meta || null;
  c.append(el("h2", {}, (options.title || "") + (simulated ? "　" : "　战报 ") + (data.battle_id ?? "—") + "　" + (data.status || "")));
  if (!simulated) c.append(el("div", {}, "伤害逐点 " + fmt(exact) + " / " + fmt(total) + "　落在区间 " + fmt(fit) + " / " + fmt(total)));
  if (legacy && !simulated) c.append(el("div", { class: "notice" }, "这份重放结果是旧版生成的，差异定位按大回合/完整回合近似，请用新版 replay 重新生成"));
  if (data.units_error) c.append(el("div", { class: "notice" }, "九宫格缺开战状态：" + data.units_error));

  const chips = el("div", { class: "chips" });
  const diffBox = el("div", { class: "pane difflist" });
  const boardBox = el("div", { class: "pane" });
  const timelineBox = el("div", { class: "pane" });
  const detailBox = el("div", { class: "pane detail" });
  const diagBox = el("div", { class: "pane diagnostics" });
  // 战斗记录视图（试用模拟单场与重放都由服务端注入 data.sim_records）：纯 DOM 容器，渲染逻辑在 simrecords.js
  const recSwitchBar = el("div", { class: "simrec-switch" });
  const recNoteBox = el("div", { class: "simrec-note-box" });
  const recordsBox = el("div", { class: "pane simrec-pane" });

  // 协议诊断高度放大/还原按钮与持久化状态
  let isTall = false;
  try {
    if (typeof localStorage !== "undefined" && localStorage) {
      isTall = localStorage.getItem("aoqi-diag-tall") === "1";
    }
  } catch (e) {
    /* localStorage 不可用时照常工作 */
  }

  const sizeBtn = el("button", {
    class: "diag-size-toggle",
    type: "button",
    onclick: () => {
      isTall = !isTall;
      applyDiagTall(isTall);
      try {
        if (typeof localStorage !== "undefined" && localStorage) {
          localStorage.setItem("aoqi-diag-tall", isTall ? "1" : "0");
        }
      } catch (e) {
        /* localStorage 不可用时照常工作 */
      }
    },
  }, isTall ? "还原" : "放大");

  function applyDiagTall(tall) {
    if (diagBox.classList) {
      diagBox.classList.toggle("diagnostics-tall", tall);
    } else {
      const classes = (diagBox.className || "").split(/\s+/).filter((c) => c && c !== "diagnostics-tall");
      if (tall) classes.push("diagnostics-tall");
      diagBox.className = classes.join(" ");
    }
    if (diagBox.style) {
      diagBox.style.height = "";
    }
    fill(sizeBtn, tall ? "还原" : "放大");
  }

  if (isTall) {
    applyDiagTall(true);
  }

  // 协议诊断：独立于预测的观察区块（不进 log，也不参与一致率）
  const diagnostics = buildDiagnostics(data);
  if (!simulated || diagnostics.available) {
    c.append(el("div", { class: "diag-block" }, el("h3", {}, "协议诊断", sizeBtn), diagBox));
  }
  // DOM 的 append/replaceChildren 会把 null 插成文字「null」，没有模块标签时不传
  if (checks.length) c.append(chips);
  // 切换条只在有战斗记录时才进 DOM（旧运行不显示）
  if (data.sim_records) c.append(recSwitchBar);
  c.append(el("div", { class: "replay" }, checks.length ? diffBox : el("div"),
    el("div", {}, boardBox, data.sim_records ? recordsBox : null, simulated ? recNoteBox : null, timelineBox), detailBox));

  // 当前可见差异涉及的 (记录, 单位) 与伤害 (记录, 出手者, 目标)
  const visibleDiffs = () => diffs.filter((d) => !module || d.module === module);
  const flagSet = () => {
    const s = new Set();
    for (const d of visibleDiffs()) s.add(d.record + "|" + d.unit + "|" + (d.target ?? ""));
    return s;
  };
  let flags = flagSet();
  const recOf = (e) => (legacy ? null : e.record);
  const flagged = (i) => {
    const e = log[i];
    if (e.type === "伤害") return flags.has(recOf(e) + "|" + e.actor + "|" + e.target);
    return flags.has(recOf(e) + "|" + e.unit + "|");
  };

  let highlight = { actor: null, targets: new Set() };
  const showState = (i) => {
    const state = foldState(units, log, i);
    renderBoard(boardBox, state, highlight, (uid) => renderDetail(detailBox, { kind: "unit", data: state.units[uid] }),
      { meta: metaIndex });
  };
  const timeline = createTimeline(timelineBox, log, nameOf, {
    legacy, flagged, hidden: new Set(["计数", "同步", "阵营资源", "效果", "通灵预测"].concat(simulated ? SIM_HIDDEN_EVENTS : [])),
    onSelect: (i) => {
      const e = log[i];
      if (!selectedDiff) highlight = { actor: e.actor || null, targets: new Set([e.target || e.unit].filter(Boolean)) };
      showState(i);
      const sample = e.type === "伤害" ? samples.find((s) => s.action_index === e.record && s.actor === e.actor && s.target === e.target) : null;
      renderDetail(detailBox, { kind: "event", data: e, sample });
      selectedDiff = null;
    },
  });

  // 战斗记录 / 原始事件切换：只在服务端注入了 sim_records 时出现（重放缺输入或日志时保持原样）
  const simRecords = data.sim_records || null;
  const skillNames = data.sim_records_skill_names || {};
  if (simRecords) {
    const filters = readFilters();
    filters.unit = readUnit();
    // 按日志 seq 精确跳到九宫格对应位置（旧日志没有 seq 时不跳，不报错）
    const selectSeq = (seq) => {
      if (seq === null || seq === undefined) return;
      const idx = log.findIndex((e) => e.seq === seq);
      if (idx >= 0) timeline.select(idx);
    };
    let view = readView();
    const buttons = [["records", "战斗记录"], ["raw", "原始事件"]].map(([key, label]) =>
      el("button", { type: "button", onclick: () => setView(key) }, label));
    fill(recSwitchBar, buttons);

    function setView(next) {
      // 这个分支本身只在有 sim_records 时进入，记录区一定在布局里
      view = next === "raw" ? "raw" : "records";
      saveView(view);
      buttons.forEach((btn, i) => {
        const active = (i === 0 ? "records" : "raw") === view;
        btn.className = "simrec-view" + (active ? " active" : "");
      });
      recordsBox.style.display = view === "records" ? "" : "none";
      timelineBox.style.display = view === "raw" ? "" : "none";
    }

    renderSimRecords(recordsBox, simRecords, {
      nameOf, units, names, skillNames, filters, teamSides: data.team_sides || null,
      onSelect: (sel) => { if (sel && sel.seq !== undefined) selectSeq(sel.seq); },
    });    setView(view);
  } else if (simulated) {
    // 旧运行没有战斗记录：不显示切换条，只说明原因
    fill(recNoteBox, el("div", { class: "muted notice" },
      data.sim_records_note || "这份运行没有战斗记录（用新版重新运行后可见）"));
  }

  // 点一条诊断：按 record 找 log 下标并定位；找不到时写「未定位」，不报错
  renderDiagnostics(diagBox, diagnostics, {
    nameOf,
    units,
    log,
    locate: (record) => locateRecord(log, record),
    onSelect: (rec, located) => {
      const idx = typeof located === "object" && located !== null ? located.index : located;
      if (idx >= 0) timeline.select(idx);
      renderDetail(detailBox, { kind: "diagnostics", data: rec, located });
      selectedDiff = null;
    },
  });

  function locate(d) {
    let idx = -1;
    if (!legacy) {
      idx = log.findIndex((e) => e.record === d.record && (d.target ? e.type === "伤害" && e.actor === d.unit && e.target === d.target : true));
      if (idx < 0) idx = log.findIndex((e) => e.record === d.record);
    } else {
      idx = log.findIndex((e) => e.round === d.round && (d.turn === undefined || e.turn === d.turn));
    }
    return idx;
  }

  function drawDiffs() {
    flags = flagSet();
    const list = visibleDiffs();
    diffBox.replaceChildren(el("div", { class: "muted" }, (module ? moduleName[module] : "全部模块") + "：" + list.length + " 条差异"),
      ...list.map((d) => {
        const pick = () => {
          selectedDiff = d;
          highlight = { actor: d.unit || null, targets: new Set([d.target].filter(Boolean)) };
          const idx = locate(d);
          drawDiffs();
          if (idx >= 0) timeline.select(idx); else showState(log.length - 1);
          selectedDiff = d;
          renderDetail(detailBox, { kind: d.sample ? "event" : "diff",
            data: d.sample ? Object.assign({ type: "伤害", value: d.sample.actual }, d.sample) : d, sample: d.sample });
        };
        return el("div", { class: "diff" + (d === selectedDiff ? " selected" : ""), onclick: pick,
          ...keyActivate(pick, "差异 " + (d.record ?? "") + " " + nameOf(d.unit)) },
        el("div", {}, el("span", { class: "mod" }, moduleName[d.module] + "　"), "#" + (d.record ?? "—") + " R" + (d.round ?? "?") + (d.turn !== undefined ? " T" + d.turn : "")),
        el("div", {}, nameOf(d.unit) + (d.target ? " → " + nameOf(d.target) : "")),
        el("div", {}, "战报 " + fmt(d.expected) + "　预测 " + fmt(d.predicted) +
          (d.range ? "　区间 " + fmt(d.range[0]) + "～" + fmt(d.range[1]) : "")));
      }));
    timeline.redraw();
  }

  function drawChips() {
    chips.replaceChildren(...checks.map((x) => {
      const pick = () => { module = module === x.key ? null : x.key; drawChips(); drawDiffs(); };
      return el("span", {
        class: "chip " + rateClass(x.matched, x.checked) + (module === x.key ? " active" : ""),
        onclick: pick, ...keyActivate(pick, "按模块筛选 " + x.name),
      }, x.name + " " + x.matched + "/" + x.checked);
    }));
  }

  drawChips();
  drawDiffs();
  if (log.length) timeline.select(0); else showState(-1);
}

export async function render(c, params) {
  const path = params.get("path");
  const data = await api.replay(path);
  const meta = await unitMetaIndex(data.units);
  mountReplay(c, data, { module: params.get("module"), title: path, meta });
}
