// 布阵格／缩略格的单位元信息：名称、属性、基础职业、**全部**特殊职业、身份（规格 §3）。
//
// 数据来源只有后端：`/api/catalog` 的 `element_name`／`base_job`／`special_jobs`（已按官方职业名
// 去重物魔两版，不会因为 `元素师`（19/20）与 `幻元师`（42/43）就虚构双职）／`dual_groups`。前端**不重写职业编号表**，
// 字段缺失或编号未知时如实显示「未知」，不猜、不用别的记录顶替。
//
// PVP 背包、皮肤、对手记录按**实际 race** 取资料（调用方传入对应 raceId）；查不到时才明确标注
// 「按本体兜底」或「未知」，名称保留当前实际单位名称（规格 §3.2）。

import { ELEMENTS, WHITEBOARD_RACE } from "./consts.js";

export const UNKNOWN = "未知";
export const NO_SPECIAL = "无";

function isPlain(v) {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

/** 图鉴一条记录 → 布阵格显示用元信息（缺字段一律 null / 未知，绝不猜）。 */
export function metaFromPet(pet) {
  if (!isPlain(pet)) return null;
  const special = Array.isArray(pet.special_jobs)
    ? pet.special_jobs.filter((x) => isPlain(x) && x.name)
      .map((x) => ({ code: x.code, name: String(x.name) }))
    : null;
  return {
    race: Number(pet.race_id),
    base_race_id: pet.base_race_id === undefined || pet.base_race_id === null ? null : Number(pet.base_race_id),
    name: pet.name ? String(pet.name) : null,
    // 形态（自由切换）：分组来自官方 FORM_CONF；`form` 是当前形态名，`forms` 是组内全部形态。
    // 不在形态组里的精灵两者为空，格子里不显示徽标。
    form: pet.form ? String(pet.form) : null,
    forms: Array.isArray(pet.forms)
      ? pet.forms.filter((item) => isPlain(item) && Number.isInteger(Number(item.race_id)))
        .map((item) => ({ race_id: Number(item.race_id), label: item.label ? String(item.label) : null }))
      : [],
    element: pet.element_name ? String(pet.element_name) : null,
    // 属性编号（1–28，图鉴 `attributes` 原值）：只给官方属性图标取图用，显示仍用 `element` 中文名
    element_id: Number.isInteger(Number(pet.element)) && pet.element !== null && pet.element !== "" ? Number(pet.element) : null,
    element_known: pet.element_known !== undefined ? !!pet.element_known : !!pet.element_name,
    // 官方职业编号（JobTypeConfigXML 原值，可多段）：职业图标按官方 `JobIcon` 页号表查，不拼文件名
    job_codes: Array.isArray(pet.job_codes) ? pet.job_codes.map(Number).filter(Number.isFinite) : null,
    base: pet.base_job ? String(pet.base_job) : null,
    base_known: pet.base_job_known !== undefined ? !!pet.base_job_known : !!pet.base_job,
    special,
    dual: Array.isArray(pet.dual_groups) ? pet.dual_groups.map(String) : [],
    job_known: pet.job_known !== undefined ? !!pet.job_known : pet.job !== undefined,
    source: "图鉴",
  };
}

export function buildIndex(pets) {
  const out = {};
  for (const pet of pets || []) {
    const meta = metaFromPet(pet);
    if (meta && Number.isFinite(meta.race)) out[String(meta.race)] = meta;
  }
  return out;
}

export function mergeIndex(index, pets) {
  const out = Object.assign({}, index || {});
  for (const [race, meta] of Object.entries(buildIndex(pets))) out[race] = meta;
  return out;
}

/** 还缺哪些 race 的元信息（用于一次性补齐，避免逐格异步请求）。 */
export function missingRaces(index, races) {
  const out = [];
  for (const race of races || []) {
    const key = String(race);
    if (!index || !index[key]) { if (!out.includes(race)) out.push(race); }
  }
  return out;
}

/**
 * 补齐 index 里缺的 race（皮肤、PVP 对手这类不在 [灵初] 列表里的单位）。
 * `fetchPets(missing)` 通常返回新加的 `{pets:[...]}`；失败时保持原样（界面显示「缺少图鉴资料」，不猜）。
 * 只补一次、同步渲染：调用方在 redraw 之前 await 它，拖拽过程中不会换掉格子 DOM（规格 §3.2）。
 */
export async function ensureMeta(index, races, fetchPets) {
  const missing = missingRaces(index, races);
  if (!missing.length) return index || {};
  let data = null;
  try { data = await fetchPets(missing); } catch (e) { return index || {}; }
  const pets = (data && data.pets) || [];
  return pets.length ? mergeIndex(index, pets) : index || {};
}

// 异步图鉴/携带资料返回后，等拖拽结束再替换格子；合并同一拖拽期间的重绘。
export function deferRefreshWhileDragging(isDragging, refresh, schedule = (fn) => setTimeout(fn, 50)) {
  let pending = false;
  const flush = () => {
    if (isDragging()) { schedule(flush); return; }
    pending = false;
    refresh();
  };
  return () => {
    if (pending) return;
    pending = true;
    flush();
  };
}

// 白板读取实际配置属性及引擎固定职业32，不继承图鉴本体的特殊职业。
export function metaForUnit(index, unit, side, opts) {
  const meta = metaOf(index, unit.race, opts);
  if (Number(unit.race) !== WHITEBOARD_RACE || unit.role !== "main") return meta;
  const key = unit.key || "p" + (unit.entry ? unit.entry.p : unit.slot);
  const extra = ((side && side.extras) || {})[key] || {};
  const value = extra.whiteboard && extra.whiteboard.element !== undefined
    ? extra.whiteboard.element : "27";
  return Object.assign({}, meta, { name: "白板精英", element: ELEMENTS[String(value)] || null,
    element_id: Number.isInteger(Number(value)) ? Number(value) : null,
    element_known: !!ELEMENTS[String(value)], base: "神攻", base_known: true,
    special: [], dual: [], job_known: true, source: "白板配置（固定职业 32）" });
}

/** 收集一方阵容里所有单位（主精灵、关联、神使）的 race，供编辑器一次性补资料。 */
export function racesOfSide(side) {
  const out = [];
  const push = (race) => { if (race !== null && race !== undefined && !out.includes(race)) out.push(race); };
  for (const entry of ((side && side.formation && side.formation.ps) || [])) {
    push(entry.r);
    if (entry.a) push(entry.a.r);
  }
  return out;
}

/**
 * 单个单位的显示元信息。
 * opts: { names: {race: 名称} 兜底名称, whiteboard: 是否白板精英, fallbackName, from: 说明 }
 */
export function metaOf(index, race, opts) {
  const o = opts || {};
  const key = String(race);
  const found = (index || {})[key] || null;
  const name = o.names && o.names[key] || o.names && o.names[Number(race)] || (found && found.name) || null;
  if (!found) {
    return { race: Number(race), name: name || (o.fallbackName || null), element: null, element_known: false,
      base: null, base_known: false, special: null, dual: [], job_known: false,
      source: o.from || "缺少图鉴资料", unknown: true };
  }
  return Object.assign({}, found, { name: name || found.name, unknown: false });
}

const text = (v) => (v === null || v === undefined || v === "" ? UNKNOWN : String(v));

/** 属性／基础职业一行文本。override: 可选 { name: "神暗", source: "幻元" }，当转换技生效时显示变换后属性与原属性。 */
export function elementLine(meta, override) {
  const m = meta || {};
  let eleStr = m.element ? text(m.element) : UNKNOWN;
  if (override && override.name) {
    if (m.element && override.name === m.element) {
      eleStr = override.name;
    } else {
      const src = override.source || "幻元";
      eleStr = override.name + "（" + src + "，原" + eleStr + "）";
    }
  }
  return "属性：" + eleStr
    + "　基础：" + (m.base ? text(m.base) : UNKNOWN);
}

/** 特殊职业一行文本：确认没有特殊职业写「无」，字段缺失/无法解析写「未知」。 */
export function specialText(meta) {
  const m = meta || {};
  if (Array.isArray(m.special)) {
    if (m.special.length) return m.special.map((x) => x.name).join(" · ");
    return m.job_known === false ? UNKNOWN : NO_SPECIAL;
  }
  return m.job_known === false ? UNKNOWN : UNKNOWN;
}

export function specialLabels(meta) {
  const m = meta || {};
  if (Array.isArray(m.special) && m.special.length) return m.special.map((x) => x.name);
  return [];
}

export function specialLine(meta) {
  return "特殊：" + specialText(meta);
}

/** 单位信息块的文本行（布阵格与缩略格共用同一份口径）。 */
export function metaLines(meta) {
  return [elementLine(meta), specialLine(meta)];
}

/** 一行完整说明（详情/提示用）。 */
export function metaSummary(meta) {
  const m = meta || {};
  return [text(m.name), elementLine(m), specialLine(m)].join("　");
}
