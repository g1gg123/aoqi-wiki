// 一方阵容 Side 的纯函数：结构与后端 aoqi_sim/lineup.py 一致（formation = 阵型代码解码结构 + extras 等附加项）。
// 契约、召唤精灵占自己的格子；神使与主人同格。所有函数返回新对象，不修改入参。
// 移动/交换/替换等改结构的函数一次操作原子成功或全部不变：先把整份阵容克隆出来落地，校验失败直接抛中文原因，不留下半成品。
import { LINK_KINDS, WHITEBOARD_RACE } from "./consts.js";

const clone = (x) => JSON.parse(JSON.stringify(x));
export const SCHEME_COUNT = 6;                 // P08：每个上阵单位 6 套养成方案
const SCHEME_DEFAULT_NAME = (i) => "方案" + (i + 1);

export function emptySide() {
  return { formation: { ps: [], sc: {} }, extras: {}, affix: 0, scene_plugins_off: [], scene_plugins_add: [], pvp: null };
}

// ---- 阵型代码与 formation 的同源（Codex 验收 F01）-----------------------------------------
// 运行时的权威阵型由后端**解码 `side.pvp.code`** 得到，而编辑页改的是 `side.formation`。
// 两者必须始终一致：只改 formation 会让运行仍按旧代码布阵（移动/交换后 uid 与格位对不上）。
// 本函数必须与后端 `aoqi_client/formation_code._compact` **逐字等价**，否则镜像出来的代码后端解不开：
//   - **保持键的插入顺序**（后端遍历 Python dict 的插入顺序；`formation` 是从阵型代码解出来后原样保存的，
//     所以两边顺序天然一致。不要排序——排序会打乱 `{v, sc, ps, a, i}` 的顺序）；
//   - 数组元素只能是对象，收尾只补一个 `]`（曾多写一个 `}`，导致整串代码错位、后端 400）；
//   - 出错（键名非法/数组含非对象/非 ASCII）返回 null，调用方保留原代码并给中文提示。
const COMPACT_KEY = /^[a-z]+$/;
const compactOf = (value) => {
  if (typeof value === "number" && Number.isInteger(value)) return String(value);
  if (isPlain(value)) {
    let out = "{";
    for (const k of Object.keys(value)) {
      if (!COMPACT_KEY.test(k)) return null;
      const inner = compactOf(value[k]);
      if (inner === null) return null;
      out += k + inner;
    }
    return out + "}";
  }
  if (Array.isArray(value)) {
    let out = "[";
    for (const item of value) {
      if (!isPlain(item)) return null;           // 相邻整数会粘连，解不回来
      const inner = compactOf(item);
      if (inner === null) return null;
      out += inner;
    }
    return out + "]";
  }
  return null;
};

export function formationText(formation) {
  return compactOf(formation === undefined || formation === null ? {} : formation);
}

export function encodeFormation(formation) {
  const text = compactOf(formation === undefined || formation === null ? {} : formation);
  if (text === null) return null;
  let binary = "";
  for (let i = 0; i < text.length; i++) {
    const code = text.charCodeAt(i);
    if (code > 127) return null;                 // 阵型代码只允许 ASCII
    binary += String.fromCharCode(code);
  }
  const b64 = typeof btoa === "function" ? btoa(binary)
    : Buffer.from(binary, "binary").toString("base64");     // Node（自检）环境
  return "AQ" + b64 + "LEGEND";
}

/** 让 `side.pvp.code` 镜像当前 `formation`（PVP 阵容用；非 PVP 或没有 pvp 字段时原样返回）。

 *  编辑页每次改阵容都会走 `store.setSide`，所以在这里统一同步一次，任何入口（拖拽、下阵、
 *  交换、导入、载入存档）都不会漏。编码失败时保留原代码并给出中文原因，不静默改成空。 */
export function syncPvpCode(side) {
  // 只在「这一方本来就有阵型代码」时镜像（右阵是从抓包导入的对手，没有 code，不要凭空加）
  if (!side || !isPlain(side.pvp) || typeof side.pvp.code !== "string") return side;
  const code = encodeFormation(side.formation);
  if (!code) return side;
  if (side.pvp.code === code) return side;
  const out = clone(side);
  out.pvp.code = code;
  return out;
}

const isSlot = (v) => Number.isInteger(v) && v >= 0 && v <= 8;
const isPlain = (v) => !!v && typeof v === "object" && !Array.isArray(v);

export function normalizeSide(x) {
  const out = emptySide();
  if (!isPlain(x)) return out;
  // 未知顶层字段原样保留（P08/V23：存档里不认识的新字段不能悄悄丢掉）
  for (const [k, v] of Object.entries(x)) if (!(k in out)) out[k] = clone(v);
  const f = isPlain(x.formation) ? x.formation : {};
  if (Array.isArray(f.ps)) {
    out.formation.ps = f.ps.filter((e) => isPlain(e) && isSlot(e.p) && Number.isInteger(e.r)).map((e) => {
      const item = { p: e.p, r: e.r };
      if (isPlain(e.a) && isSlot(e.a.p) && Number.isInteger(e.a.r)) {
        item.a = { p: e.a.p, r: e.a.r };
        if (e.ar === 1 || e.ar === 2) item.ar = e.ar;
      }
      return item;
    });
  }
  if (isPlain(f.sc)) out.formation.sc = clone(f.sc);
  // 阵型代码里除 ps/sc 还有阵型加成 `a`（阵型加成档位）与 `i`（忘了含义的保留字段）。
  // 以前只留 ps/sc，导入真实代码后加成被丢掉：首页显示「无加成」、运行 left_spec.affix=0（浏览器验收第 5 条）。
  if (Number.isInteger(f.a)) out.formation.a = f.a;
  if (Number.isInteger(f.i)) out.formation.i = f.i;
  if (isPlain(x.extras)) out.extras = clone(x.extras);
  // 有效加成档位（R09）：`affix` 字段**存在**（0–9 整数，含 0「无加成」）就是用户的权威选择，
  // 同时把 `formation.a` 改成同一值，阵型代码导出与 PVP 代码镜像都跟着走；
  // 只有缺 `affix` 字段的旧存档才退回阵型代码里的 `a`。导入代码的入口会同时写 `affix` 与 `formation.a`，
  // 所以不会再出现「默认 0 挡住代码 a6」；选了「无加成」后也不会被旧的 `formation.a=6` 改回来。
  const affixGiven = Number.isInteger(x.affix) && x.affix >= 0 && x.affix <= 9;
  const codeAffix = Number.isInteger(f.a) && f.a >= 0 && f.a <= 9 ? f.a : null;
  if (affixGiven) {
    out.affix = x.affix;
    if (codeAffix !== null || x.affix > 0) out.formation.a = x.affix;
  } else if (codeAffix !== null) out.affix = codeAffix;
  for (const k of ["scene_plugins_off", "scene_plugins_add"]) {
    if (Array.isArray(x[k])) out[k] = x[k].filter((v) => typeof v === "string");
  }
  if (isPlain(x.pvp)) out.pvp = clone(x.pvp);
  return out;
}

// ---------------------------------------------------------------- 定位

function mainIndex(side, slot) {
  return (side.formation.ps || []).findIndex((e) => e.p === slot);
}

function linkOwnerIndex(side, slot) {
  // 位于 slot 的契约/召唤关联精灵（不含神使：神使与主人同格，由主精灵代表这一格）
  return (side.formation.ps || []).findIndex((e) => e.a && e.a.p === slot && e.ar !== 2);
}

export function mainAt(side, slot) {
  const i = mainIndex(side, slot);
  return i < 0 ? null : side.formation.ps[i];
}

export function linkOwnerOf(side, linkSlot) {
  const i = linkOwnerIndex(side, linkSlot);
  return i < 0 ? null : side.formation.ps[i];
}

export function occupantsAt(side, slot) {
  const out = [];
  const mi = mainIndex(side, slot);
  if (mi >= 0) {
    const e = side.formation.ps[mi];
    out.push({ role: "main", entry: e, race: e.r, key: "p" + slot, kind: null });
    if (e.a && e.ar === 2) out.push({ role: "link", entry: e, race: e.a.r, key: "a" + slot, kind: "神使", ownerSlot: slot });
  }
  const li = linkOwnerIndex(side, slot);
  if (li >= 0) {
    const e = side.formation.ps[li];
    out.push({ role: "link", entry: e, race: e.a.r, key: "a" + slot, kind: e.ar === 1 ? "召唤" : "契约", ownerSlot: e.p });
  }
  return out;
}

// 按格号升序列出这一方手动编入的全部单位（主精灵 + 契约/召唤兽 + 神使）
export function unitList(side) {
  const out = [];
  for (let slot = 0; slot < 9; slot++) occupantsAt(side, slot).forEach((o) => out.push(Object.assign({ slot }, o)));
  return out;
}

// 某个格子的身份对应的 extras 键：主精灵是 p<格>；同格神使另占 a<格>；独立占格的契约/召唤兽是 a<自己的格>
export function extraKeysOf(side, slot) {
  const out = [];
  const mi = mainIndex(side, slot);
  if (mi >= 0) {
    out.push("p" + slot);
    const a = side.formation.ps[mi].a;
    if (a && a.p === slot) out.push("a" + slot);
    return out;
  }
  if (linkOwnerIndex(side, slot) >= 0) out.push("a" + slot);
  return out;
}

// ---------------------------------------------------------------- 本体归一去重（P02）

// 图鉴 → raceId 到本体 raceId 的映射函数（皮肤、多实例都归到本体）
export function baseOfMap(pets) {
  const table = {};
  for (const p of pets || []) {
    if (!p || !Number.isInteger(p.race_id)) continue;
    const base = Number.isInteger(p.base_race_id) ? p.base_race_id : p.race_id;
    table[p.race_id] = base;
  }
  return (race) => (Number.isInteger(table[race]) ? table[race] : race);
}

const asBase = (race, baseOf) => (baseOf ? baseOf(race) : race);
const roleLabel = (u) => (u.role === "main" ? "主精灵" : u.kind || "关联精灵");

// 同本体是否已在本方占位；返回 {slot, role, kind, race, key} 或 null。战斗运行时生成的克隆/异灵不在阵容里，不参与去重。
export function duplicateOf(side, race, baseOf) {
  const target = asBase(race, baseOf);
  for (const u of unitList(side)) {
    if (asBase(u.race, baseOf) === target) return u;
  }
  return null;
}

// 整份阵容的本体重复诊断（导入的旧存档、阵型代码可能已经带上重复）
export function duplicatesIn(side, baseOf) {
  const groups = new Map();
  for (const u of unitList(side)) {
    const base = asBase(u.race, baseOf);
    if (!groups.has(base)) groups.set(base, []);
    groups.get(base).push(u);
  }
  const out = [];
  for (const [base, list] of groups) {
    if (list.length < 2) continue;
    const where = list.map((u) => (u.slot + 1) + "号格" + roleLabel(u)).join("、");
    out.push("本体 " + base + " 重复上阵：" + where);
  }
  return out;
}

// ---------------------------------------------------------------- 位置引用（元能技目标格等）

function eachElementSkillPosition(sc, fn) {
  const segs = ((sc || {}).ts || {}).s;
  if (!Array.isArray(segs)) return;
  for (const seg of segs) {
    if (!seg || !Array.isArray(seg.s)) continue;
    seg.s = seg.s.filter((pos) => pos && isSlot(pos.p) && fn(pos.p));
  }
  const keep = segs.filter((seg) => seg && Array.isArray(seg.s) && seg.s.length);
  if (keep.length) sc.ts.s = keep; else delete sc.ts;
}

// 移动/交换后把位置引用一起搬过去（slotMap: 旧格号 → 新格号；不映射的格号保持原值）
function remapPositionRefs(s, slotMap) {
  if (!isPlain(s.formation.sc) || !isPlain(s.formation.sc.ts)) return;
  const map = (slot) => (slot in slotMap ? slotMap[slot] : slot);
  eachElementSkillPosition(s.formation.sc, () => true);
  const segs = s.formation.sc.ts && s.formation.sc.ts.s;
  if (!Array.isArray(segs)) return;
  for (const seg of segs) for (const pos of seg.s || []) pos.p = map(pos.p);
}

// 单位下阵后清掉指向它的位置引用（留着会让请求指向不存在的单位）
function clearPositionRefs(s, slots) {
  if (!isPlain(s.formation.sc) || !isPlain(s.formation.sc.ts)) return;
  const drop = new Set(slots);
  eachElementSkillPosition(s.formation.sc, (slot) => !drop.has(slot));
}

export function elementSkillTargets(side) {
  const segs = (((side.formation || {}).sc || {}).ts || {}).s;
  const out = [];
  if (!Array.isArray(segs)) return out;
  for (const seg of segs) for (const pos of (seg && seg.s) || []) if (pos && isSlot(pos.p)) out.push(pos.p);
  return out;
}

// ---------------------------------------------------------------- extras 搬运

// 取走/放回 extras：value 数组与 keys 数组按下标一一对应（键会随格号改名，不能按旧键回查）
function takeExtras(s, keys) {
  const vals = keys.map((k) => (k in s.extras ? s.extras[k] : undefined));
  keys.forEach((k) => { delete s.extras[k]; });
  return vals;
}

function putExtras(s, keys, vals) {
  keys.forEach((k, i) => { if (vals[i] === undefined) delete s.extras[k]; else s.extras[k] = vals[i]; });
}

// 主精灵身份占的 extras 键（含同格神使）
function mainExtraKeys(side, slot) {
  const keys = ["p" + slot];
  const e = mainAt(side, slot);
  if (e && e.a && e.a.p === slot) keys.push("a" + slot);
  return keys;
}

// 移动身份对应的 keys：旧键 → 新键（同格神使跟着换到新格号）
function movedKeys(keys, fromSlot, toSlot) {
  return keys.map((k) => (k === "p" + fromSlot ? "p" + toSlot : "a" + toSlot));
}

// ---------------------------------------------------------------- 放/删

// 移除某个主精灵格：连带同格神使、独立占格的契约/召唤兽与 extras，并清理指向它们的位置引用
function dropMain(s, slot) {
  const mi = mainIndex(s, slot);
  if (mi < 0) return [];
  const e = s.formation.ps[mi];
  const removed = [slot];
  if (e.a) removed.push(e.a.p);
  s.formation.ps.splice(mi, 1);
  delete s.extras["p" + slot];
  for (const r of removed) delete s.extras["a" + r];
  clearPositionRefs(s, removed);
  return removed;
}

function dropLink(s, slot) {
  const li = linkOwnerIndex(s, slot);
  if (li < 0) return false;
  const e = s.formation.ps[li];
  delete e.a;
  delete e.ar;
  delete s.extras["a" + slot];
  clearPositionRefs(s, [slot]);
  return true;
}

export function placeMain(side, slot, race) {
  const s = clone(side);
  if (linkOwnerIndex(s, slot) >= 0) {
    throw new Error("该格已有 " + (s.formation.ps[linkOwnerIndex(s, slot)].p + 1) + " 号格精灵的契约/召唤精灵");
  }
  const mi = mainIndex(s, slot);
  if (mi >= 0) {
    s.formation.ps[mi] = { p: slot, r: race };
    const old = side.formation.ps[mi];
    delete s.extras["p" + slot];
    if (old.a) delete s.extras["a" + old.a.p];
  } else {
    s.formation.ps.push({ p: slot, r: race });
  }
  return s;
}

// 库/图鉴里选一只放到阵格（P02）：空格直接放；已有主精灵是明确的「替换」；已有独立契约/召唤兽的格非法。
// opts.baseOf：raceId → 本体 raceId 的映射函数，用于同本体去重；opts.replace 为 false 时同一格已有主精灵报错。
export function placeFromLibrary(side, slot, race, opts) {
  const o = opts || {};
  if (!isSlot(slot)) throw new Error("格号不合法：" + slot);
  if (!Number.isInteger(race)) throw new Error("精灵编号不合法");
  const baseOf = o.baseOf;
  const dup = duplicateOf(side, race, baseOf);
  const mi = mainIndex(side, slot);
  const sameUnit = dup && dup.role === "main" && dup.slot === slot;
  if (dup && !sameUnit) {
    throw new Error("本体 " + asBase(race, baseOf) + " 已在 " + (dup.slot + 1) + " 号格（" + roleLabel(dup) + "），同一方不能重复上阵");
  }
  if (mi < 0 && linkOwnerIndex(side, slot) >= 0) {
    const owner = linkOwnerIndex(side, slot);
    throw new Error((slot + 1) + " 号格是 " + (side.formation.ps[owner].p + 1) + " 号格精灵的契约/召唤精灵占的格，不能放主精灵");
  }
  if (mi >= 0 && o.replace === false) throw new Error((slot + 1) + " 号格已有主精灵，请用移动或交换");
  const s = clone(side);
  dropMain(s, slot);
  s.formation.ps.push({ p: slot, r: race });
  return s;
}

export function removeAt(side, slot) {
  const s = clone(side);
  if (mainIndex(s, slot) >= 0) { dropMain(s, slot); return s; }
  dropLink(s, slot);
  return s;
}

// ---------------------------------------------------------------- 移动/交换

// 拖动主精灵到空格：移动本体（extras、同格神使及其 aN extras 一起走），
// 独立占格的契约/召唤兽保持自己的格，只把主人引用改成新格；元能技目标格等位置引用一并跟着改。
export function moveMain(side, from, to) {
  if (!isSlot(from) || !isSlot(to)) throw new Error("格号不合法");
  if (from === to) return clone(side);                      // 拖到原格：无变化
  if (mainIndex(side, from) < 0) throw new Error((from + 1) + " 号格没有主精灵");
  const occupied = mainIndex(side, to);
  if (occupied >= 0) throw new Error((to + 1) + " 号格已有主精灵，只能交换或替换");
  const li = linkOwnerIndex(side, to);
  if (li >= 0) {
    const owner = side.formation.ps[li];
    throw new Error((to + 1) + " 号格是 " + (owner.p + 1) + " 号格精灵的" + (owner.ar === 1 ? "召唤" : "契约") + "精灵占的格，不能放主精灵");
  }
  const s = clone(side);
  const i = mainIndex(s, from);
  const e = s.formation.ps[i];
  const hasServant = !!(e.a && e.a.p === from);
  const keys = ["p" + from].concat(hasServant ? ["a" + from] : []);
  const vals = takeExtras(s, keys);
  e.p = to;
  if (hasServant) e.a.p = to;
  putExtras(s, movedKeys(keys, from, to), vals);
  remapPositionRefs(s, { [from]: to });
  return s;
}

// 拖动主精灵到另一主精灵格：交换两个本体（各自的本体 extras、同格神使及其 extras 一起换）。
export function swapMain(side, a, b) {
  if (!isSlot(a) || !isSlot(b)) throw new Error("格号不合法");
  if (a === b) return clone(side);
  const ia = mainIndex(side, a), ib = mainIndex(side, b);
  if (ia < 0 || ib < 0) throw new Error("交换需要两个格子都有主精灵");
  const s = clone(side);
  const keysA = mainExtraKeys(s, a), keysB = mainExtraKeys(s, b);
  const ea = s.formation.ps[ia], eb = s.formation.ps[ib];
  const aHasServant = !!(ea.a && ea.a.p === a);
  const bHasServant = !!(eb.a && eb.a.p === b);
  const valsA = takeExtras(s, keysA), valsB = takeExtras(s, keysB);
  ea.p = b; eb.p = a;
  if (aHasServant) ea.a.p = b;
  if (bHasServant) eb.a.p = a;
  putExtras(s, movedKeys(keysA, a, b), valsA);
  putExtras(s, movedKeys(keysB, b, a), valsB);
  remapPositionRefs(s, { [a]: b, [b]: a });
  return s;
}

// 拖动独立占格的契约/召唤精灵到空格：保持主人与养成，只换自己的格号。
export function moveLink(side, from, to) {
  if (!isSlot(from) || !isSlot(to)) throw new Error("格号不合法");
  if (from === to) return clone(side);
  const li = linkOwnerIndex(side, from);
  if (li < 0) {
    if (mainIndex(side, from) >= 0) throw new Error("神使与主人同格，不能单独拖动，请拖动它的主人");
    throw new Error((from + 1) + " 号格没有可拖动的契约/召唤精灵");
  }
  if (mainIndex(side, to) >= 0) throw new Error((to + 1) + " 号格已有主精灵，契约/召唤精灵只能放到空格");
  if (linkOwnerIndex(side, to) >= 0) throw new Error((to + 1) + " 号格已有契约/召唤精灵；与其他关联精灵交换暂不支持，请先解除");
  const s = clone(side);
  const e = s.formation.ps[li];
  const vals = takeExtras(s, ["a" + from]);
  e.a.p = to;
  putExtras(s, ["a" + to], vals);
  remapPositionRefs(s, { [from]: to });
  return s;
}

// 关联精灵（契约/召唤/神使）与另一个独立关联精灵交换：明确拒绝，避免部分迁移
export function swapLink() {
  throw new Error("契约/召唤精灵之间暂不支持交换，请先拖到空格再调整，或解除后重新指定");
}

// ---------------------------------------------------------------- 拖拽落点解析（P02，纯函数，浏览器与自检页共用）

// payload:
//   {kind:"library", team, pet:{race_id, instance_id?}}            库/背包 → 阵格
//   {kind:"cell", team, slot, role:"main"}                         主精灵 → 空格（移动）/ 另一主精灵格（交换）
//   {kind:"cell", team, slot, role:"link", kind2:"契约"|"召唤"|"神使"}  独立契约/召唤 → 空格；神使拒绝
// opts: {team, baseOf, nameOf}
// 返回 {side, message}：一次操作原子成功；任何非法目标抛中文原因，入参不变。
export function applyDrop(side, targetSlot, payload, opts) {
  const o = opts || {};
  const nameOf = o.nameOf || ((race) => String(race));
  const label = (race, fallback) => (fallback ? String(fallback) : nameOf(race));
  if (!payload || typeof payload !== "object" || !payload.kind) throw new Error("拖拽数据不合法，已忽略");
  if (payload.team !== undefined && o.team !== undefined && Number(payload.team) !== Number(o.team)) {
    throw new Error("不能跨左右阵拖拽：拖动的是" + (Number(payload.team) === 0 ? "左阵（我方）" : "右阵（敌方）") + "的单位");
  }
  if (!isSlot(targetSlot)) throw new Error("目标格号不合法：" + targetSlot);
  if (payload.kind === "library") {
    const pet = payload.pet || {};
    if (!Number.isInteger(pet.race_id)) throw new Error("这条精灵没有编号，不能上阵");
    const had = mainIndex(side, targetSlot) >= 0;
    let next = placeFromLibrary(side, targetSlot, pet.race_id, { baseOf: o.baseOf });
    if (pet.instance_id !== undefined && pet.instance_id !== null) {
      next = setInstanceChoice(next, pet.race_id, pet.instance_id, o.baseOf);
    }
    const text = label(pet.race_id, payload.label || pet.name);
    return { side: next, message: had ? "已用 " + text + " 替换 " + (targetSlot + 1) + " 号格"
      : "已把 " + text + " 放到 " + (targetSlot + 1) + " 号格" };
  }
  if (payload.kind === "cell") {
    const from = Number(payload.slot);
    if (!isSlot(from)) throw new Error("拖动来源格号不合法：" + payload.slot);
    if (from === targetSlot) return { side: clone(side), message: "拖到原来的格子，阵容没有变化" };
    if (payload.role === "main") {
      if (mainIndex(side, targetSlot) >= 0) {
        return { side: swapMain(side, from, targetSlot), message: "已交换 " + (from + 1) + " 号格与 " + (targetSlot + 1) + " 号格" };
      }
      return { side: moveMain(side, from, targetSlot), message: "已把 " + (from + 1) + " 号格的主精灵移动到 " + (targetSlot + 1) + " 号格" };
    }
    if (payload.kind2 === "神使") throw new Error("神使与主人同格，不能单独拖动；请拖动它的主人，或在下拉里改主人");
    return { side: moveLink(side, from, targetSlot),
      message: "已把契约/召唤精灵移到 " + (targetSlot + 1) + " 号格（主人与养成不变）" };
  }
  throw new Error("不认识的拖拽类型：" + payload.kind);
}

export function clearLink(side, ownerSlot) {
  const s = clone(side);
  const mi = mainIndex(s, ownerSlot);
  if (mi < 0 || !s.formation.ps[mi].a) return s;
  const at = s.formation.ps[mi].a.p;
  delete s.extras["a" + at];
  delete s.formation.ps[mi].a;
  delete s.formation.ps[mi].ar;
  clearPositionRefs(s, [at]);
  return s;
}

export function setLink(side, ownerSlot, race, kind, linkSlot, opts) {
  if (!(kind in LINK_KINDS)) throw new Error("关联种类只能是 契约、召唤、神使");
  // P02：契约/召唤/神使也按本体参与去重；替换掉主人自己原有的那只是允许的（替换自身不算重复）
  const mi0 = mainIndex(side, ownerSlot);
  if (mi0 < 0) throw new Error((ownerSlot + 1) + " 号格没有主精灵");
  const prev = side.formation.ps[mi0].a;
  const dup = duplicateOf(side, race, (opts || {}).baseOf);
  if (dup && !(prev && prev.r === race)) {
    throw new Error("本体 " + asBase(race, (opts || {}).baseOf) + " 已在 " + (dup.slot + 1) + " 号格（" + roleLabel(dup) + "），同一方不能重复上阵");
  }
  let s = clearLink(side, ownerSlot);
  const mi = mainIndex(s, ownerSlot);
  const target = kind === "神使" ? ownerSlot : linkSlot;
  if (!isSlot(target)) throw new Error("契约/召唤精灵需要选一个空格");
  if (kind !== "神使" && (mainIndex(s, target) >= 0 || linkOwnerIndex(s, target) >= 0)) {
    throw new Error((target + 1) + " 号格不是空格");
  }
  const e = s.formation.ps[mi];
  e.a = { p: target, r: race };
  if (LINK_KINDS[kind] === undefined) delete e.ar; else e.ar = LINK_KINDS[kind];
  return s;
}

// ---------------------------------------------------------------- 英雄技/通灵技/元能技

function setSc(side, key, value) {
  const s = clone(side);
  if (value === null || value === undefined || value === "") delete s.formation.sc[key];
  else s.formation.sc[key] = value;
  return s;
}

export const setHero = (side, id) => setSc(side, "h", id ? { i: Number(id) } : null);
export const setPsychic = (side, id) => setSc(side, "p", id ? { i: Number(id) } : null);
export function setElementSkill(side, skillId, targetSlot) {
  if (!skillId) return setSc(side, "ts", null);
  return setSc(side, "ts", { s: [{ s: [{ p: Number(targetSlot), i: 0 }], i: Number(skillId) }] });
}
export function setElementSkillTarget(side, targetSlot) {
  const cur = elementSkillOf(side);
  if (!cur || !cur.skillId) return clone(side);
  return setElementSkill(side, cur.skillId, targetSlot);
}

export const heroOf = (side) => ((side.formation.sc || {}).h || {}).i || null;
export const psychicOf = (side) => ((side.formation.sc || {}).p || {}).i || null;
export function elementSkillOf(side) {
  const first = (((side.formation.sc || {}).ts || {}).s || [])[0];
  if (!first) return null;
  return { skillId: first.i, targetSlot: ((first.s || [])[0] || {}).p };
}

// ---------------------------------------------------------------- extras 与插件

export function setExtra(side, key, patch) {
  const s = clone(side);
  const cur = Object.assign({}, s.extras[key] || {});
  for (const [k, v] of Object.entries(patch)) {
    if (v === undefined) delete cur[k]; else cur[k] = v;
  }
  if (Object.keys(cur).length) s.extras[key] = cur; else delete s.extras[key];
  return s;
}

export function togglePlugin(side, key, pluginId, mode) {
  const cur = (side.extras[key] || {});
  const add = new Set(cur.plugins_add || []);
  const remove = new Set(cur.plugins_remove || []);
  const [mine, other] = mode === "add" ? [add, remove] : [remove, add];
  if (mine.has(pluginId)) mine.delete(pluginId); else { mine.add(pluginId); other.delete(pluginId); }
  return setExtra(side, key, {
    plugins_add: add.size ? [...add] : undefined,
    plugins_remove: remove.size ? [...remove] : undefined,
  });
}

// 未知/失效的插件 ID（切换场景或改版本后预设项可能已不存在）：保留原值并给出中文诊断
export function unknownPlugins(ids, known) {
  const table = new Set((known || []).map((p) => (typeof p === "string" ? p : p && p.id)));
  return (ids || []).filter((id) => !table.has(id));
}

// ---------------------------------------------------------------- P08 六套养成方案

// 方案状态（缺字段按旧版本默认：没有自定义方案、序号 0、名称「方案1…6」）
export function schemeState(side, key) {
  const extra = side.extras[key] || {};
  const raw = Array.isArray(extra.schemes) ? extra.schemes : [];
  const schemes = [];
  for (let i = 0; i < SCHEME_COUNT; i++) {
    const s = raw[i];
    schemes.push(isPlain(s) ? clone(s) : null);
  }
  const names = [];
  const rawNames = Array.isArray(extra.scheme_names) ? extra.scheme_names : [];
  for (let i = 0; i < SCHEME_COUNT; i++) {
    const n = rawNames[i];
    names.push(typeof n === "string" && n.trim() ? n : SCHEME_DEFAULT_NAME(i));
  }
  let index = Number.isInteger(extra.scheme) ? extra.scheme : 0;
  if (index < 0 || index >= SCHEME_COUNT) index = 0;
  return { schemes, names, index };
}

export function activeScheme(side, key) {
  const st = schemeState(side, key);
  return st.schemes[st.index];
}

function checkSchemeIndex(i) {
  if (!Number.isInteger(i) || i < 0 || i >= SCHEME_COUNT) throw new Error("方案序号只能是 1–" + SCHEME_COUNT);
}

// 切换当前方案：立即用于预览与运行（后端按 extras[key].scheme 取值）
export function setSchemeIndex(side, key, index) {
  checkSchemeIndex(index);
  return setExtra(side, key, { scheme: index });
}

// 保存/覆盖某一套方案（深拷贝，方案之间互相隔离）
export function writeScheme(side, key, index, scheme) {
  checkSchemeIndex(index);
  const st = schemeState(side, key);
  st.schemes[index] = isPlain(scheme) ? clone(scheme) : null;
  return setExtra(side, key, { schemes: st.schemes, scheme_names: st.names, scheme: st.index });
}

// 复制方案：from → to（覆盖 to，其他方案不动）
export function copyScheme(side, key, from, to) {
  checkSchemeIndex(from); checkSchemeIndex(to);
  if (from === to) throw new Error("复制的来源和目标不能是同一套方案");
  const st = schemeState(side, key);
  if (!st.schemes[from]) throw new Error("第 " + (from + 1) + " 套方案还是空的，先保存再复制");
  st.schemes[to] = clone(st.schemes[from]);
  return setExtra(side, key, { schemes: st.schemes, scheme_names: st.names, scheme: to });
}

export function renameScheme(side, key, index, name) {
  checkSchemeIndex(index);
  const st = schemeState(side, key);
  const text = String(name == null ? "" : name).trim();
  st.names[index] = text || SCHEME_DEFAULT_NAME(index);
  return setExtra(side, key, { schemes: st.schemes, scheme_names: st.names, scheme: st.index });
}

export function clearScheme(side, key, index) {
  checkSchemeIndex(index);
  const st = schemeState(side, key);
  st.schemes[index] = null;
  return setExtra(side, key, { schemes: st.schemes, scheme_names: st.names, scheme: st.index });
}

// ---------------------------------------------------------------- PVP 实例选择

// 键是本体 raceId（P02：PVP 实例选择随单位保持，不跟着换格号）
export const instanceChoiceOf = (side, race, baseOf) => {
  const pvp = side.pvp || {};
  const table = isPlain(pvp.instance_choice) ? pvp.instance_choice : {};
  const key = asBase(race, baseOf);
  return table[key] === undefined && table[String(key)] === undefined ? null : (table[key] !== undefined ? table[key] : table[String(key)]);
};

export function setInstanceChoice(side, race, instanceId, baseOf) {
  const s = clone(side);
  const pvp = isPlain(s.pvp) ? s.pvp : {};
  const table = isPlain(pvp.instance_choice) ? Object.assign({}, pvp.instance_choice) : {};
  const key = String(asBase(race, baseOf));
  if (instanceId === null || instanceId === undefined || instanceId === "") delete table[key];
  else table[key] = instanceId;
  s.pvp = Object.assign({}, pvp, { instance_choice: table });
  return s;
}

// ---------------------------------------------------------------- 统计与校验

export function counts(side) {
  const out = { mains: 0, links: 0, servants: 0, whiteboards: 0 };
  for (const e of side.formation.ps || []) {
    out.mains += 1;
    if (e.r === WHITEBOARD_RACE) out.whiteboards += 1;
    if (e.a) {
      if (e.ar === 2) out.servants += 1; else out.links += 1;
      if (e.a.r === WHITEBOARD_RACE) out.whiteboards += 1;
    }
  }
  return out;
}

// opts.baseOf 给出时连本体重复一起校验（前端提示用；后端仍独立校验）
export function lineupErrors(side, lineup, opts) {
  const c = counts(side);
  const [maxMain, maxLink] = lineup ? lineup.split("+").map(Number) : [9, 9];
  const errors = [];
  if (c.mains > maxMain) errors.push("主精灵最多 " + maxMain + " 只（现有 " + c.mains + " 只）");
  if (c.links > maxLink) errors.push("契约/召唤精灵最多 " + maxLink + " 只（现有 " + c.links + " 只）");
  if (c.whiteboards > 1) errors.push("白板精英每方最多 1 只");
  duplicatesIn(side, (opts || {}).baseOf).forEach((e) => errors.push(e));
  return errors;
}

// 坏数据可见诊断（不静默删除精灵、不丢字段）
export function diagnoseSide(side) {
  const out = [];
  if (!isPlain(side)) return ["阵容数据不是对象，已按空阵容处理"];
  const ps = (side.formation || {}).ps;
  if (!Array.isArray(ps)) { out.push("formation.ps 不是数组"); return out; }
  const seen = new Set();
  for (const e of ps) {
    if (!isPlain(e) || !isSlot(e.p)) { out.push("有一条上阵记录的格号不合法，已忽略"); continue; }
    if (seen.has(e.p)) out.push((e.p + 1) + " 号格有多条上阵记录");
    seen.add(e.p);
    if (e.a && !isSlot(e.a.p)) out.push((e.p + 1) + " 号格的关联精灵格号不合法");
  }
  for (const e of ps) {
    if (e && e.a && e.ar !== 2 && isSlot(e.a.p) && !seen.has(e.a.p)) {
      out.push((e.p + 1) + " 号格的" + (e.ar === 1 ? "召唤" : "契约") + "精灵占的 " + (e.a.p + 1) + " 号格没有记录");
    }
    if (e && e.a && e.ar === 2 && isSlot(e.a.p) && e.a.p !== e.p) {
      out.push((e.p + 1) + " 号格的神使应同格，记录写的是 " + (e.a.p + 1) + " 号格");
    }
  }
  for (const key of Object.keys(side.extras || {})) {
    const m = /^([pa])(\d)$/.exec(key);
    if (!m) { out.push("未知的 extras 键：" + key); continue; }
    const slot = Number(m[2]);
    if (!seen.has(slot)) out.push("extras." + key + " 没有对应的上阵单位（残留数据）");
  }
  return out;
}

export function gridSlot(team, row, col) {
  return team === 0 ? (2 - col) * 3 + row : col * 3 + row;
}
