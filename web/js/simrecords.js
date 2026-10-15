// 战斗记录视图（试用模拟逐场回放的默认日志视图）：纯函数 + renderSimRecords。
// 数据来自服务端 /api/sim-battle 注入的 sim_records（aoqi_sim/sim_records.py 的 build_records），
// 文字口径尽量与 records_text 一致：普攻/超杀、出手前/攻击中/出手后、完整回合开始前/完整回合结束后、
// 给予者为空写「系统」、旧日志缺 giver 键写「未记录」。DOM 一律用 el/fill + textContent，不用 innerHTML。
import { el, fill, fmt } from "./util.js";
import { attackLines, unitLabel } from "./diagnostics.js";

const VIEW_KEY = "aoqi-simrec-view";
const FILTERS_KEY = "aoqi-simrec-filters";
const UNIT_KEY = "aoqi-simrec-unit";

const OPENER_LABELS = {
  "regular": "常规",
  "抢占先机": "抢占先机",
  "通灵立即出手": "通灵后立即出手",
  "大回合初额外完整回合": "大回合初额外完整回合",
  "完整回合后额外完整回合": "完整回合后额外完整回合",
  "大回合末额外完整回合": "大回合末额外完整回合",
  "额外完整回合（战报）": "额外完整回合（战报）",
  "额外完整回合（近似）": "额外完整回合（近似）",
};

const KIND_TITLES = {
  "start": "开战结算", "round_begin": "大回合开始", "round_end": "大回合结束",
  "end": "战斗结束", "between": "完整回合间结算",
};

const SKILL_KINDS = { normal: "普攻", ultimate: "超杀" };

const PHASE_LABELS = { before: "出手前", during: "攻击中", after: "出手后" };

// ---------- 小工具 ----------

function text(value) {
  if (value === null || value === undefined) return "";
  return String(value);
}

function listText(values, nameOf) {
  const items = (values || []).map((uid) => (uid === null || uid === undefined ? "" : (nameOf ? nameOf(uid) : String(uid))))
    .filter(Boolean);
  const head = items.slice(0, 3).join("、");
  return items.length > 3 ? head + " 等 " + items.length + " 位" : head;
}

// 试用回放可能交换左右：调用方传 teamSides（{"0": "左阵"|"右阵", "1": …}）时按它写，否则队 0 = 左阵
let currentTeamSides = null;

function sideLabel(team) {
  if (currentTeamSides && currentTeamSides[String(team)]) return currentTeamSides[String(team)];
  if (team === 0 || team === "0") return "左阵";
  if (team === 1 || team === "1") return "右阵";
  return "队伍 " + text(team);
}

export function openerLabel(opener) {
  if (!opener || opener === "None") return OPENER_LABELS.regular;
  if (OPENER_LABELS[opener]) return OPENER_LABELS[opener];
  if (opener.endsWith("额外完整回合")) return "额外完整回合（" + opener.slice(0, -"额外完整回合".length) + "）";
  return text(opener);
}

function skillKindLabel(skillKind) {
  return SKILL_KINDS[skillKind] || text(skillKind) || "技能";
}

// 与 records_text 的 _format_skill 同口径：有名称写「超杀「名」(207355)」，没有名称写「超杀 207355」
function skillText(skillId, skillKind, skillNames) {
  const kind = skillKindLabel(skillKind);
  if (skillId === null || skillId === undefined || skillId === "") return kind;
  const name = (skillNames || {})[skillId] || (skillNames || {})[String(skillId)];
  return name ? kind + "「" + name + "」(" + skillId + ")" : kind + " " + skillId;
}

// 给予者：null（引擎系统规则）写「系统」；旧日志没有 giver 键写「未记录」
function hasGiver(item) {
  return item && Object.prototype.hasOwnProperty.call(item, "giver");
}

function giverLabel(item, nameOf) {
  if (!hasGiver(item)) return "未记录";
  if (item.giver === null || item.giver === undefined) return "系统";
  return nameOf(item.giver);
}

function sourceSuffix(source) {
  const label = text(source).trim();
  return label ? "（" + label + "）" : "";
}

function deltaText(value) {
  const num = typeof value === "number" ? value : Number(value);
  if (!Number.isFinite(num)) return text(value);
  return num > 0 ? "+" + fmt(num) : (num < 0 ? "−" + fmt(-num) : "0");
}

function numOrDash(value) {
  return value === null || value === undefined ? "—" : fmt(value);
}

// ---------- 纯函数 ----------

export function recordTitle(rec, names, nameOf, skillNames) {
  const name = nameOf || ((uid) => (names && names[uid]) || uid);
  if (!rec) return "";
  if (rec.kind !== "turn") {
    const base = (KIND_TITLES[rec.kind] || "战斗记录") + (rec.round === null || rec.round === undefined ? "" : "　大回合 " + text(rec.round));
    const count = (rec.effects || []).length;
    return base + (count ? "　" + count + " 项结算" : "");
  }
  const parts = ["大回合 " + text(rec.round), sideLabel(rec.team) + "第 " + text(rec.team_turn) + " 个完整回合（" + openerLabel(rec.opener) + "）"];
  const steps = rec.steps || [];
  if (steps.length) {
    const first = steps[0];
    const attack = first.attack || null;
    const targets = attack && Array.isArray(attack.targets) ? attack.targets.length : 0;
    let summary = name(first.unit, name) + " " + skillText(first.skill_id, first.skill_kind, skillNames);
    if (targets > 0) summary += " → " + targets + " 目标";
    if (steps.length > 1) summary += "，＋连携 " + (steps.length - 1) + " 次";
    else if (first.extra) summary += "，额外：" + text(first.extra);
    parts.push(summary);
  }
  if (rec.immune_count) parts.push("免疫 " + rec.immune_count);
  return parts.join("　");
}

export function effectLines(items, names, nameOf, options) {
  const opt = options || {};
  const name = nameOf || ((uid) => (names && names[uid]) || uid);
  const out = [];
  for (const item of items || []) {
    if (!item || !item.type) continue;
    if (item.type === "计数" && opt.hideCounts) continue;
    if (opt.hideSystem && hasGiver(item) && (item.giver === null || item.giver === undefined)) continue;
    const line = effectLine(item, name, opt);
    if (line) out.push(line);
  }
  return out;
}

function effectLine(item, name, opt) {
  const type = item.type;
  const giver = giverLabel(item, name);
  const prefix = giver + " → ";
  const target = item.merged ? listText(item.units || item.targets, name) + "（" + (item.units || item.targets || []).length + " 位）" : name(item.unit);

  if (type === "状态获得" || type === "状态清除") {
    // 来源就是状态名本身时省略括号（与 records_text 同口径）
    const source = text(item.source).trim();
    const suffix = source && source !== "[" + text(item.name) + "]" ? "（" + source + "）" : "";
    const extra = [];
    if (item.stacks !== null && item.stacks !== undefined) extra.push("层数 " + fmt(item.stacks));
    if (item.charges !== null && item.charges !== undefined) extra.push("次数 " + fmt(item.charges));
    if (item.duration !== null && item.duration !== undefined) extra.push("持续 " + fmt(item.duration));
    const tail = extra.length ? "，" + extra.join("，") : "";
    return { kind: type, text: prefix + target + (type === "状态获得" ? " 获得 [" : " 清除 [") + text(item.name) + "]" + suffix + tail, raw: item };
  }
  if (type === "灵盾") {
    return { kind: type, text: prefix + target + " 获得灵盾 " + numOrDash(item.value) + "（剩余 " + numOrDash(item.after) + "）" + sourceSuffix(item.source), raw: item };
  }
  if (type === "灵盾减少") {
    return { kind: type, text: prefix + target + " 灵盾减少 " + numOrDash(item.value) + "（剩余 " + numOrDash(item.after) + "）" + sourceSuffix(item.source), raw: item };
  }
  if (type === "回血") {
    return { kind: type, text: prefix + target + (item.revived ? " 复活并回血 " : " 回血 ") + numOrDash(item.value) +
      "（" + numOrDash(item.before) + " → " + numOrDash(item.after) + "）", raw: item };
  }
  if (type === "气势") {
    const delta = item.delta !== null && item.delta !== undefined ? item.delta : (Number(item.after) - Number(item.before));
    if (!delta) return null;
    return { kind: type, text: prefix + target + " 气势 " + deltaText(delta) + "（" + numOrDash(item.before) + " → " +
      numOrDash(item.after) + "）" + sourceSuffix(item.source), raw: item };
  }
  if (type === "毁灭伤害") {
    return { kind: type, text: prefix + target + " 毁灭伤害 " + numOrDash(item.value) + sourceSuffix(item.source), raw: item };
  }
  if (type === "阵营资源") {
    const delta = item.delta !== null && item.delta !== undefined ? item.delta : (Number(item.after) - Number(item.before));
    if (!delta) return null;
    return { kind: type, text: sideLabel(item.team) + " 阵营资源「" + text(item.resource) + "」" + deltaText(delta) +
      "（" + numOrDash(item.before) + " → " + numOrDash(item.after) + "）", raw: item };
  }
  if (type === "免疫") {
    const parts = [];
    if (text(item.rule)) parts.push(text(item.rule));
    if (item.note && item.note !== "None") parts.push(text(item.note));
    const detail = parts.length ? "（" + parts.join("，") + "）" : "";
    return { kind: type, text: name(item.unit) + " [" + text(item.what) + "] 被免疫" + detail, raw: item };
  }
  if (type === "变身") {
    return { kind: type, text: name(item.unit) + " 变身" + sourceSuffix(item.source), raw: item };
  }
  if (type === "伴生") {
    return { kind: type, text: name(item.unit) + " 伴生登场" + sourceSuffix(item.source) + (item.owner ? "，主人 " + name(item.owner) : ""), raw: item };
  }
  if (type === "死亡") {
    return { kind: type, text: name(item.unit) + " 被 " + (item.by ? name(item.by) : giver) + " 击倒", raw: item };
  }
  if (type === "通灵") {
    return { kind: type, text: name(item.unit) + " 达成通灵" + sourceSuffix(item.name || item.source), raw: item };
  }
  if (type === "跳过出手") {
    return { kind: type, text: name(item.unit) + " 被控制跳过出手" + (item.reason ? "（" + text(item.reason) + "）" : ""), raw: item };
  }
  if (type === "计数") {
    return { kind: type, text: prefix + target + " 计数「" + text(item.name) + "」" + numOrDash(item.before) + " → " +
      numOrDash(item.after) + sourceSuffix(item.source), raw: item };
  }
  return { kind: type, text: prefix + target + " " + text(type), raw: item };
}

export function snapshotLines(rec, names, nameOf) {
  const name = nameOf || ((uid) => (names && names[uid]) || uid);
  const snapshot = (rec && rec.snapshot) || null;
  if (!snapshot) return [];
  return Object.keys(snapshot).sort().map((uid) => {
    const snap = snapshot[uid] || {};
    const hp = snap.max_hp !== null && snap.max_hp !== undefined
      ? numOrDash(snap.hp) + "/" + numOrDash(snap.max_hp) : numOrDash(snap.hp);
    return {
      kind: "snapshot", unit: uid,
      text: name(uid) + "：生命 " + hp + "　灵盾 " + numOrDash(snap.shield) + "　气势 " + numOrDash(snap.vigour),
      raw: snap,
    };
  });
}

// ---------- 渲染 ----------

function involvedUnits(rec) {
  const uids = new Set();
  const add = (uid) => { if (uid !== null && uid !== undefined) uids.add(uid); };
  for (const s of rec.steps || []) {
    add(s.unit);
    if (s.attack) {
      for (const t of s.attack.targets || []) add(t.uid);
    }
  }
  // 单位筛选看「作用对象」，不看给予者与主人：只给状态/被给状态都算相关，避免一条记录因给予了别人而全被选中
  const effectUnits = (list) => {
    for (const item of list || []) {
      add(item.unit);
      for (const uid of item.units || item.targets || []) add(uid);
    }
  };
  effectUnits(rec.pre_effects);
  effectUnits(rec.post_effects);
  effectUnits(rec.effects);
  for (const s of rec.steps || []) effectUnits(s.effects);
  if (rec.snapshot) for (const uid of Object.keys(rec.snapshot)) add(uid);
  return uids;
}

function lineNode(line, cls) {
  return el("div", { class: cls + " diag-line" }, line.text);
}

// 相邻行合并只按「同一类事件」做（raw.type），状态获得与状态清除必须分开
function effectBlock(lines, cls) {
  const nodes = [];
  let prev = null;
  for (const line of lines) {
    const arrow = line.text.indexOf(" → ");
    const tail = arrow >= 0 ? line.text.slice(arrow + 3) : line.text;
    const key = (line.raw && line.raw.type) || line.kind;
    if (prev && prev.key === key && arrow >= 0) {
      prev.text = prev.text + "；" + tail;
      prev.node.textContent = prev.text;
      continue;
    }
    const node = lineNode(line, cls);
    nodes.push(node);
    prev = { key: key, text: line.text, node };
  }
  return nodes;
}

function phaseGroupedEffectNodes(effects) {
  const nodes = [];
  let phase = null;
  for (const line of effects || []) {
    if (line.phase !== phase) {
      phase = line.phase;
      nodes.push(el("div", { class: "simrec-phase" }, "[" + (PHASE_LABELS[phase] || "攻击中") + "]"));
    }
    nodes.push(...effectBlock([line], "simrec-eff"));
  }
  return nodes;
}

function hiddenCountNote(kinds, options) {
  const hidden = [];
  if (options.filters && options.filters.hideCounts && kinds["计数"]) hidden.push(kinds["计数"] + " 项计数");
  if (options.filters && options.filters.hideSystem && kinds["系统"]) hidden.push(kinds["系统"] + " 项系统效果");
  return hidden.length ? el("div", { class: "muted" }, "已隐藏 " + hidden.join("、")) : null;
}

function countKinds(items, hide) {
  const kinds = {};
  for (const item of items || []) {
    if (item.type === "计数" && hide) kinds["计数"] = (kinds["计数"] || 0) + 1;
    if (hide && hasGiver(item) && (item.giver === null || item.giver === undefined)) kinds["系统"] = (kinds["系统"] || 0) + 1;
  }
  return kinds;
}

function renderTurn(rec, names, nameOf, options) {
  const filters = options.filters || {};
  const skillNames = options.skillNames || {};
  const allEffects = (rec.pre_effects || []).concat(rec.post_effects || []);
  const stepEffects = [];
  for (const s of rec.steps || []) for (const item of s.effects || []) stepEffects.push(item);
  const kinds = {};
  for (const [key, value] of Object.entries(countKinds(allEffects.concat(stepEffects), true))) {
    kinds[key] = (kinds[key] || 0) + value;
  }

  const head = el("summary", { class: "simrec-head" }, el("span", { class: "simrec-title" }, recordTitle(rec, names, nameOf, skillNames)));
  if (filters.unit) head.append(el("span", { class: "muted" }, "　（只看 " + nameOf(filters.unit) + "）"));
  const body = el("div", { class: "simrec-body" });

  const preLines = effectLines(rec.pre_effects, names, nameOf, filters);
  if (preLines.length) {
    body.append(el("div", { class: "simrec-phase-title" }, "完整回合开始前"));
    body.append(...effectBlock(preLines, "simrec-eff"));
  }

  for (const step of rec.steps || []) {
    const stepHead = "  " + step.step + ". " + nameOf(step.unit) + " " + skillText(step.skill_id, step.skill_kind, skillNames) +
      (step.extra ? "（额外：" + text(step.extra) + "）" : "");
    const stepNode = el("div", { class: "simrec-step", title: "点这里跳到这一步的「出手结束」" }, stepHead);
    stepNode.addEventListener("click", () => {
      if (options.onSelect) options.onSelect({ seq: step.seq_to, kind: "step", step: step.step, record: rec.index });
    });
    body.append(stepNode);
    for (const line of attackLines(step, names, nameOf)) {
      let cls = "diag-line diag-attack-line";
      if (line.kind === "attack") cls += " diag-attack-head";
      else if (line.kind === "target") cls += " diag-attack-target";
      else if (line.kind === "seg") cls += " diag-attack-seg";
      else if (line.kind === "counter") cls += " diag-attack-target";
      else if (line.kind === "bystander") cls += " diag-attack-bystander";
      body.append(el("div", { class: cls }, line.text));
    }
    const stepLines = effectLines(step.effects, names, nameOf, filters);
    body.append(...phaseGroupedEffectNodes(stepLines));
  }

  const postLines = effectLines(rec.post_effects, names, nameOf, filters);
  if (postLines.length) {
    body.append(el("div", { class: "simrec-phase-title" }, "完整回合结束后"));
    body.append(...effectBlock(postLines, "simrec-eff"));
  }

  const note = hiddenCountNote(kinds, options);
  if (note) body.append(note);

  const snaps = snapshotLines(rec, names, nameOf);
  if (snaps.length) {
    body.append(el("div", { class: "simrec-phase-title" }, "结算后快照"));
    body.append(el("div", { class: "simrec-snapshot" }, ...snaps.map((line) => el("div", { class: "diag-line" }, line.text))));
  }
  for (const item of rec.unsupported || []) {
    body.append(el("div", { class: "simrec-unsupported" }, "不支持：" + text(item.message) + (item.source ? "（" + text(item.source) + "）" : "")));
  }

  const node = el("details", { class: "simrec" }, head, body);
  head.addEventListener("click", () => {
    if (options.onSelect) options.onSelect({ seq: rec.seq_to, kind: "record", record: rec.index });
  });
  return node;
}

function renderOther(rec, names, nameOf, options) {
  const body = el("div", { class: "simrec-body" });
  const lines = effectLines(rec.effects, names, nameOf, options.filters || {});
  body.append(...effectBlock(lines, "simrec-eff"));
  if (!lines.length) body.append(el("div", { class: "muted" }, "本条没有结算"));
  const snaps = snapshotLines(rec, names, nameOf);
  if (snaps.length) {
    body.append(el("div", { class: "simrec-phase-title" }, "结算后快照"));
    body.append(el("div", { class: "simrec-snapshot" }, ...snaps.map((line) => el("div", { class: "diag-line" }, line.text))));
  }
  for (const item of rec.unsupported || []) {
    body.append(el("div", { class: "simrec-unsupported" }, "不支持：" + text(item.message)));
  }
  const head = el("summary", { class: "simrec-head" }, el("span", { class: "simrec-title" },
    recordTitle(rec, names, nameOf, options.skillNames || {})));
  const node = el("details", { class: "simrec" }, head, body);
  head.addEventListener("click", () => {
    if (options.onSelect) options.onSelect({ seq: rec.seq_to, kind: "record", record: rec.index });
  });
  return node;
}

export function renderSimRecords(container, built, options) {
  const opt = options || {};
  currentTeamSides = opt.teamSides || null;
  const nameOf = opt.nameOf || ((uid) => (opt.names && opt.names[uid]) || uid);
  // filters 沿用调用方传进来的同一个对象（开关变更要能跨重绘保留）；漏给的开关用默认值补齐（计数默认隐藏）
  const defaults = defaultFilters();
  const filters = opt.filters || {};
  Object.keys(defaults).forEach((key) => {
    if (filters[key] === undefined) filters[key] = defaults[key];
  });
  if (filters.unit === undefined) filters.unit = readUnit();
  const opts = Object.assign({}, opt, { nameOf: nameOf, filters: filters, skillNames: opt.skillNames || {} });
  const notes = (built && built.notes) || [];
  const records = (built && built.records) || [];
  const lines = [];
  for (const note of notes) lines.push("说明：" + note);
  lines.push("全部 " + records.length + " 条记录（点记录或步骤可跳到九宫格对应位置）");
  const nodes = [el("div", { class: "muted simrec-note" }, ...lines.map((line) => el("div", {}, line)))];

  if (!records.length) {
    nodes.push(el("div", { class: "notice" }, "没有战斗记录"));
    return fill(container, nodes);
  }

  const filterRow = el("div", { class: "simrec-filter-bar" });
  const makeToggle = (key, label, onChange) => el("label", {},
    el("input", {
      type: "checkbox", checked: !!opts.filters[key],
      onchange: (ev) => {
        opts.filters[key] = ev.target.checked;
        saveFilters(opts.filters);
        if (onChange) onChange();
        draw();
      },
    }), " " + label);
  filterRow.append(makeToggle("hideCounts", "隐藏计数"), makeToggle("hideSystem", "隐藏系统效果"),
    makeToggle("onlyImmune", "只看有免疫"));
  // 单位筛选按「作用对象」算，不含给予者与主人（口径写进界面，见规格 3.4）
  const unitHint = el("span", { class: "muted" }, "（按作用对象筛选，不含给予者）");
  const unitSelect = el("select", {
    class: "simrec-unit-select",
    onchange: (ev) => {
      opts.filters.unit = ev.target.value;
      saveUnit(ev.target.value);
      draw();
    },
  });
  unitSelect.append(el("option", { value: "" }, "单位：全部"));
  for (const unit of opt.units || []) {
    unitSelect.append(el("option", { value: unit.uid }, unitLabel(unit.uid, {}, () => opt.nameOf ? opt.nameOf(unit.uid) : (unit.name || unit.uid))));
  }
  if (opts.filters.unit) unitSelect.value = opts.filters.unit;
  filterRow.append(unitSelect, unitHint);
  nodes.push(filterRow);

  const list = el("div", { class: "simrec-list" });
  nodes.push(list);

  function draw() {
    const unit = opts.filters.unit;
    let shown = unit ? records.filter((rec) => involvedUnits(rec).has(unit)) : records;
    if (opts.filters.onlyImmune) shown = shown.filter((rec) => (rec.immune_count || 0) > 0);
    const items = shown.map((rec) => (rec.kind === "turn" ? renderTurn(rec, opt.names, nameOf, opts) : renderOther(rec, opt.names, nameOf, opts)));
    if (!items.length) {
      items.push(el("div", { class: "muted" },
        opts.filters.onlyImmune ? "没有带免疫的记录" : "没有与 " + nameOf(unit) + " 相关的记录"));
    }
    fill(list, items);
  }

  draw();
  return fill(container, nodes);
}

// ---------- localStorage（键名见规格 3.4；任何异常都不影响渲染） ----------

// 规格 3.1：计数默认隐藏（前端开关），其余开关默认关
export function defaultFilters() {
  return { hideCounts: true, hideSystem: false, onlyImmune: false };
}

export function readView() {
  try {
    if (typeof localStorage !== "undefined" && localStorage) {
      return localStorage.getItem(VIEW_KEY) === "raw" ? "raw" : "records";
    }
  } catch (e) { /* localStorage 不可用时用默认视图 */ }
  return "records";
}

export function saveView(view) {
  try {
    if (typeof localStorage !== "undefined" && localStorage) localStorage.setItem(VIEW_KEY, view);
  } catch (e) { /* 忽略 */ }
}

export function readFilters() {
  const defaults = defaultFilters();
  try {
    if (typeof localStorage !== "undefined" && localStorage) {
      const raw = localStorage.getItem(FILTERS_KEY);
      if (raw) {
        const parsed = JSON.parse(raw);
        if (parsed && typeof parsed === "object") {
          return {
            hideCounts: parsed.hideCounts === undefined ? defaults.hideCounts : !!parsed.hideCounts,
            hideSystem: parsed.hideSystem === undefined ? defaults.hideSystem : !!parsed.hideSystem,
            onlyImmune: parsed.onlyImmune === undefined ? defaults.onlyImmune : !!parsed.onlyImmune,
          };
        }
      }
    }
  } catch (e) { /* 坏 JSON 或 localStorage 不可用：用默认 */ }
  return defaults;
}

export function saveFilters(filters) {
  try {
    if (typeof localStorage !== "undefined" && localStorage) {
      localStorage.setItem(FILTERS_KEY, JSON.stringify({
        hideCounts: !!filters.hideCounts,
        hideSystem: !!filters.hideSystem,
        onlyImmune: !!filters.onlyImmune,
      }));
    }
  } catch (e) { /* 忽略 */ }
}

export function readUnit() {
  try {
    if (typeof localStorage !== "undefined" && localStorage) return localStorage.getItem(UNIT_KEY) || "";
  } catch (e) { /* 忽略 */ }
  return "";
}

export function saveUnit(unit) {
  try {
    if (typeof localStorage !== "undefined" && localStorage) localStorage.setItem(UNIT_KEY, unit || "");
  } catch (e) { /* 忽略 */ }
}
