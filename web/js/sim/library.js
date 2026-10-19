// 精灵库：灵初图鉴（含白板）或 PVP 背包；三组职业多选、属性、搜索、翻页、拖拽上阵。
// P04：基础/特殊/双职三组多选，同组取「或」、非空组之间取「且」，属性与搜索也取「且」，空组不限制。
// 分组与职业名称一律用 /api/catalog 的 groups/job_groups，前端不维护职业编号表。
import { api } from "../api.js";
import { el, fill, shortName } from "../util.js";
import { ELEMENTS, jobLabel } from "./consts.js";
import { makeDraggable } from "./grid.js";

const PAGE = 20;
const KINDS = ["基础", "特殊", "双职"];
const FIELD_OF = { 基础: "base", 特殊: "special", 双职: "dual" };
let catalogCache = null;
let catalogData = null;

export async function loadCatalogData() {
  if (!catalogData) catalogData = await api.catalog();
  return catalogData;
}

export async function loadCatalog() {
  if (!catalogCache) catalogCache = (await loadCatalogData()).pets || [];
  return catalogCache;
}

// ---------------------------------------------------------------- 纯函数（自检页直接调用，不碰 DOM）

const isPlain = (v) => !!v && typeof v === "object" && !Array.isArray(v);
const asList = (v) => (Array.isArray(v) ? v : (v === undefined || v === null ? [] : [v]));

// 后端 groups → {基础:[{key,codes,names}],特殊:[...],双职:[...]}；也接受 [{kind,key,codes,names}] 数组
export function normalizeGroups(raw) {
  const out = { 基础: [], 特殊: [], 双职: [] };
  const push = (kind, item) => {
    if (!item || !out[kind]) return;
    const key = item.key || item.name || item.label;
    if (!key || out[kind].some((d) => d.key === String(key))) return;
    const entry = { key: String(key), codes: asList(item.codes).map(Number).filter(Number.isFinite), names: asList(item.names) };
    if (Array.isArray(item.parts)) entry.parts = item.parts;
    out[kind].push(entry);
  };
  if (Array.isArray(raw)) raw.forEach((item) => push(item && item.kind, item));
  else if (isPlain(raw)) for (const kind of KINDS) asList(raw[kind]).forEach((item) => push(kind, item));
  return out;
}

// 后端没给 groups 时，从图鉴记录的 job_groups 反推选项（仍然不硬编码编号）
export function groupsFromPets(pets) {
  const out = { 基础: [], 特殊: [], 双职: [] };
  for (const p of pets || []) {
    const g = isPlain(p && p.job_groups) ? p.job_groups : {};
    for (const kind of KINDS) for (const key of asList(g[kind])) {
      if (!out[kind].some((d) => d.key === String(key))) out[kind].push({ key: String(key), codes: [], names: [] });
    }
  }
  return out;
}

export function hasGroups(defs) {
  return KINDS.some((k) => ((defs || {})[k] || []).length > 0);
}

const legacyCodes = (job) => String(job == null ? "" : job).split(/[-,]/).map((x) => Number(x.trim())).filter(Number.isFinite);

// 单位命中的分组名：优先用后端算好的 job_groups；缺字段时用 groups 里的编号近似
// （双职需要分组给出 parts 才能判两种成分同时具备，否则不参与近似匹配）
export function petGroups(pet, defs) {
  const p = pet || {};
  if (isPlain(p.job_groups)) {
    const pick = (cn, en) => asList(p.job_groups[cn] !== undefined ? p.job_groups[cn] : p.job_groups[en]).map(String);
    return { 基础: pick("基础", "base"), 特殊: pick("特殊", "special"), 双职: pick("双职", "dual") };
  }
  const codes = Array.isArray(p.job_codes) && p.job_codes.length ? p.job_codes.map(Number) : legacyCodes(p.job);
  const out = { 基础: [], 特殊: [], 双职: [] };
  for (const kind of ["基础", "特殊"]) {
    for (const d of ((defs || {})[kind] || [])) if ((d.codes || []).some((c) => codes.includes(c))) out[kind].push(d.key);
  }
  for (const d of ((defs || {})["双职"] || [])) {
    const parts = Array.isArray(d.parts) ? d.parts : null;
    if (parts && parts.length && parts.every((part) => asList(part).some((c) => codes.includes(Number(c))))) out["双职"].push(d.key);
  }
  return out;
}

export function emptyFilter() {
  return { base: [], special: [], dual: [], element: "", text: "" };
}

// 单只是否命中（同组或、跨组且、属性且、搜索且）
export function matchPet(pet, sel, defs) {
  const s = sel || emptyFilter();
  const groups = petGroups(pet, defs);
  for (const kind of KINDS) {
    const picked = s[FIELD_OF[kind]] || [];
    if (picked.length && !picked.some((k) => groups[kind].includes(k))) return false;
  }
  if (s.element && String((pet || {}).element) !== String(s.element)) return false;
  const text = String(s.text || "").trim();
  if (text && !String((pet || {}).name || "").includes(text)) return false;
  return true;
}

export function filterPets(pets, sel, defs) {
  return (pets || []).filter((p) => matchPet(p, sel, defs));
}

// 当前条件概览：例如「（神速 或 神攻）且 通灵师」
export function conditionText(sel, defs) {
  const s = sel || emptyFilter();
  const parts = [];
  for (const kind of KINDS) {
    const picked = s[FIELD_OF[kind]] || [];
    if (!picked.length) continue;
    parts.push(picked.length === 1 ? picked[0] : "（" + picked.join(" 或 ") + "）");
  }
  if (s.element) parts.push("属性 " + (ELEMENTS[s.element] || s.element));
  const text = String(s.text || "").trim();
  if (text) parts.push("搜索「" + text + "」");
  return parts.length ? parts.join(" 且 ") : "不限";
}

export function filterCount(sel) {
  const s = Object.assign(emptyFilter(), sel || {});
  return s.base.length + s.special.length + s.dual.length + (s.element ? 1 : 0) + (String(s.text || "").trim() ? 1 : 0);
}

// UI 职业名去掉物理/魔法前缀（内部仍保留 job 原值与攻击类型）。
// 后端给了 `job_display_names`（游戏界面显示名，如 19/20 → 元素师）就优先用它；
// 旧接口只有官方原名 `job_names` 时，去掉物魔前缀后再把「五行师」换成「元素师」（规格 §3）。
export const uiJobLabel = (job) => jobLabel(job).replace(/物理|魔法/g, "");
export function jobDisplayText(pet) {
  const display = pet && Array.isArray(pet.job_display_names)
    ? pet.job_display_names.filter((x) => x) : [];
  if (display.length) return display.join("、");
  const official = pet && Array.isArray(pet.job_names) ? pet.job_names.filter((x) => x) : [];
  if (official.length) return official.join("、").replace(/物理|魔法/g, "").replace(/五行师/g, "元素师");
  return uiJobLabel(pet && pet.job);
}

// ---------------------------------------------------------------- 界面

function chip(label, checked, onchange) {
  return el("label", { class: "sim-chip" + (checked ? " on" : "") }, el("input", { type: "checkbox", checked, onchange }), label);
}

export async function createLibrary(container, opts) {
  const o = opts || {};
  const pets = o.roster ? null : await loadCatalog();
  let defs = o.groups ? normalizeGroups(o.groups) : { 基础: [], 特殊: [], 双职: [] };
  if (pets && !hasGroups(defs)) defs = groupsFromPets(pets);
  const legacyJobs = pets ? [...new Set(pets.map((p) => p.job).filter((j) => j !== undefined && j !== null))].sort() : [];
  const st = Object.assign(emptyFilter(), { job: "", whiteboardOnly: false, hideNoTemplate: true, page: 0 });
  const listBox = el("div", { class: "sim-lib-list" });
  const pager = el("div", { class: "controls" });
  const summary = el("div", { class: "muted" });
  const warn = el("div", {});
  const filterSlot = el("div", { class: "sim-filters" });

  const reset = () => { st.page = 0; draw(); };            // 条件变更回到第 1 页
  const search = el("input", { type: "search", class: "wide", placeholder: "输入汉字搜索精灵",
    oninput: (e) => { st.text = e.target.value.trim(); reset(); } });

  function groupBox(kind) {
    const options = defs[kind] || [];
    if (!options.length) return null;
    const field = FIELD_OF[kind];
    return el("div", { class: "sim-group" }, el("b", {}, kind),
      el("div", { class: "sim-chips" }, options.map((d) => chip(d.key, st[field].includes(d.key), (e) => {
        if (e.target.checked) st[field].push(d.key); else st[field] = st[field].filter((k) => k !== d.key);
        reset();
      }))));
  }

  function renderFilters() {
    if (!pets) { fill(filterSlot); return; }
    fill(filterSlot,
      groupBox("基础"), groupBox("特殊"), groupBox("双职"),
      el("div", { class: "controls" },
        el("label", {}, "属性 ", el("select", { onchange: (e) => { st.element = e.target.value; reset(); } },
          el("option", { value: "" }, "全部属性"), Object.entries(ELEMENTS).map(([k, v]) => el("option", { value: k, selected: st.element === k }, v)))),
        legacyJobs.length ? el("label", {}, "职业原值 ", el("select", { onchange: (e) => { st.job = e.target.value; reset(); } },
          el("option", { value: "" }, "全部"), legacyJobs.map((j) => el("option", { value: j, selected: String(st.job) === String(j) }, uiJobLabel(j))))) : null,
        el("button", { onclick: clearAll }, "清空条件")),
      el("div", { class: "controls" },
        el("label", {}, el("input", { type: "checkbox", checked: st.whiteboardOnly,
          onchange: (e) => { st.whiteboardOnly = e.target.checked; reset(); } }), "只看白板"),
        el("label", {}, el("input", { type: "checkbox", checked: st.hideNoTemplate,
          onchange: (e) => { st.hideNoTemplate = e.target.checked; reset(); } }), "隐藏无模板")),
      summary, warn);
  }

  function clearAll() {
    Object.assign(st, emptyFilter(), { job: "", page: 0 });
    renderFilters();
    draw();
  }

  function items() {
    if (o.roster) {
      return o.roster.filter((p) => !st.text || String(p.name || "").includes(st.text))
        .map((p) => ({ key: p.instance_id, label: shortName(p.name), sub: "战斗力 " + (p.power_max || "—"),
          pick: { race_id: p.race_id, instance_id: p.instance_id, name: p.name } }));
    }
    return pets.filter((p) => matchPet(p, st, defs)
        && (!st.job || String(p.job) === String(st.job))
        && (!st.whiteboardOnly || p.is_whiteboard) && (!st.hideNoTemplate || p.has_template5 || p.is_whiteboard))
      .map((p) => ({ key: p.race_id, label: p.is_whiteboard ? "白板精英" : shortName(p.name),
        // 多形态精灵（官方 FORM_CONF 同组 ≥2）在库里也标出形态名，否则同名卡片分不清
        form: (Array.isArray(p.forms) && p.forms.length > 1 && p.form) ? p.form : null,
        sub: (ELEMENTS[p.element] || "") + " " + jobDisplayText(p),
        noTemplate: !p.has_template5 && !p.is_whiteboard, pick: p }));
  }

  function draw() {
    const all = items();
    const pages = Math.max(1, Math.ceil(all.length / PAGE));
    st.page = Math.min(st.page, pages - 1);
    listBox.replaceChildren(...all.slice(st.page * PAGE, st.page * PAGE + PAGE).map((it) => {
      const row = el("div", { class: "sim-lib-item", title: String(it.key), onclick: () => o.onPick && o.onPick(it.pick) },
        el("div", { class: "item-name" },
          el("span", { class: "sim-drag-handle", title: "按住这里拖到阵格" }, "⣿"), it.label,
          it.form ? el("span", { class: "badge form", title: "形态：" + it.form + "（拖进阵后可在精灵设置里切换）" }, it.form) : null,
          it.noTemplate ? el("span", { class: "badge" }, "无模板") : null),
        el("div", { class: "muted" }, it.sub));
      if (!o.roster) makeDraggable(row, { kind: "library", team: o.team, pet: it.pick, label: it.label },
        { onDropTarget: o.onDropTarget, touchHandle: ".sim-drag-handle" });
      return row;
    }));
    if (!all.length) listBox.append(el("div", { class: "muted" }, "没有符合条件的精灵"));
    pager.replaceChildren(
      el("button", { onclick: () => { if (st.page > 0) { st.page -= 1; draw(); } } }, "◀"),
      el("span", {}, (st.page + 1) + " / " + pages + "（共 " + all.length + " 只）"),
      el("button", { onclick: () => { if (st.page < pages - 1) { st.page += 1; draw(); } } }, "▶"));
    drawSummary();
  }

  function drawSummary() {
    const total = pets ? pets.length : (o.roster || []).length;
    summary.replaceChildren("当前条件：" + conditionText(st, defs) + "　（图鉴共 " + total + " 只）");
    // 原生 replaceChildren 会把 null 插成文字「null」：分组可用时必须传空列表，不能传 null
    warn.replaceChildren(...(hasGroups(defs) ? [] : [el("div", { class: "sim-warn" },
      "后端 /api/catalog 未提供职业分组（groups/job_groups），三组多选暂不可用；请确认后端版本。")]));
  }

  renderFilters();
  container.replaceChildren(el("div", { class: "sim-library" }, search, filterSlot, listBox, pager));
  draw();
  return { refresh: draw, filter: st, defs };
}
