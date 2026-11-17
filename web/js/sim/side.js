// 一方阵容 Side 的纯函数：结构与后端 aoqi_sim/lineup.py 一致（formation = 阵型代码解码结构 + extras 等附加项）。
// 契约、召唤精灵占自己的格子；神使与主人同格。所有函数返回新对象，不修改入参。
// 移动/交换/替换等改结构的函数一次操作原子成功或全部不变：先把整份阵容克隆出来落地，校验失败直接抛中文原因，不留下半成品。
import { DROP_ZONE, ELEMENTS, LINK_KINDS, WHITEBOARD_RACE } from "./consts.js";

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

// ---------------------------------------------------------------- 身份（2026-10-11 规格第 3 节）
// 同一方最多九格；真实神使与它的同一本体可以一起上阵（神使与主人同格、不占额外名额）。
// 去重按**身份分组**：独立占格单位之间按本体去重，真实神使之间按本体去重，两组之间允许共存。
// 「独立占格单位」= 主精灵 + 独立占格的契约/召唤精灵（`ar` 不是 2）；「神使」= 与主人同格的
// 携带单位须由官方关系确认实际 kind 为神使；天觉召唤、书灵和未知关系不享受共存例外。
export const IDENTITY_INDEPENDENT = "独立";
export const IDENTITY_SERVANT = "神使";

// 这一方**独立占格**的全部座位（去掉与主人同格的神使）。
// 战斗开始后动态生成的克隆/异灵/天觉召唤不在阵容里，不参与编辑时的校验。
export function independentSeats(side) {
  return seatsOf(side).filter((s) => s.role === "main"
    || !(Number(s.entry.ar) === 2 && s.entry.a.p === s.entry.p));
}

export function carryKindOf(ownerRace, linkedRace, opts) {
  const resolve = (opts || {}).carryKindOf;
  return typeof resolve === "function" ? resolve(ownerRace, linkedRace) : null;
}

function seatsOf(side, opts) {
  const out = [];
  for (const e of (side.formation || {}).ps || []) {
    if (!e || !isSlot(e.p)) continue;
    out.push({ slot: e.p, race: e.r, identity: IDENTITY_INDEPENDENT, role: "main",
      ownerSlot: null, label: "主精灵", entry: e });
    if (e.a && isSlot(e.a.p)) {
      // 共存例外须同格 ar=2 且官方实际 kind 是神使；缺资料时保守保留混合去重。
      // 后端会按独立占格单位处理并报结构错误（`_validate_side_entries`），前端也跟着当独立单位，
      // 否则会出现「9 号格看着是空格、人数又算漏」的错配（规格第 3 节）。
      const sameCell = Number(e.ar) === 2 && e.a.p === e.p;
      const kind = sameCell && carryKindOf(e.r, e.a.r, opts) === "神使" ? IDENTITY_SERVANT : IDENTITY_INDEPENDENT;
      out.push({ slot: e.a.p, race: e.a.r, identity: kind, role: "link", ownerSlot: e.p,
        label: sameCell ? (carryKindOf(e.r, e.a.r, opts) || "携带关系未知") : (e.ar === 1 ? "召唤" : "契约"), entry: e });
    }
  }
  return out;
}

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
    out.push({ role: "main", entry: e, race: e.r, key: "p" + slot, kind: null,
      identity: IDENTITY_INDEPENDENT, ownerSlot: null });
    if (e.a && e.ar === 2) {
      // ar=2 且与主人同格才是神使；写了别的格的结构错误由 diagnoseSide 报出，这里按实占格列
      out.push({ role: "link", entry: e, race: e.a.r, key: "a" + e.a.p,
        kind: e.a.p === slot ? "神使" : "关联（神使记录写了别的格）",
        identity: e.a.p === slot ? IDENTITY_SERVANT : IDENTITY_INDEPENDENT, ownerSlot: slot });
    }
  }
  const li = linkOwnerIndex(side, slot);
  if (li >= 0) {
    const e = side.formation.ps[li];
    out.push({ role: "link", entry: e, race: e.a.r, key: "a" + slot,
      kind: e.ar === 1 ? "召唤" : "契约", identity: IDENTITY_INDEPENDENT, ownerSlot: e.p });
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

// 图鉴 → raceId 到**本体** raceId 的映射函数（皮肤、多实例都归到本体）。
// ⚠ 只按图鉴 `groupRaceId` 归一，**不归形态**：PVP 我方要按这个映射去背包里找实例，
// 而实例必须是同一形态的皮肤（例如 6581 的皮肤不能挂到 6576 的格子上，后端会拒绝）。
export function baseOfMap(pets) {
  const table = {};
  for (const p of pets || []) {
    if (!p || !Number.isInteger(p.race_id)) continue;
    const base = Number.isInteger(p.base_race_id) ? p.base_race_id : p.race_id;
    table[p.race_id] = base;
  }
  return (race) => (Number.isInteger(table[race]) ? table[race] : race);
}

// 「同一只」身份（**只用于去重**，不要拿它去找背包实例）：先沿 groupRaceId 归皮肤，再归官方形态组
// （catalog 行带 `form_identity`，来自 `MultipleFormPetConfig.FORM_CONF`）。同一形态组的两只不同形态
// 算同一本体，不能同时上阵；后端 `lineup._identity_of` 是同一口径且为权威。
// 调用方式：把返回值放进 opts.identityOf 传给 duplicatesIn / placeFromLibrary / setLink / lineupErrors。
export function dedupeMap(pets) {
  const baseTable = {};
  const formTable = {};
  for (const p of pets || []) {
    if (!p || !Number.isInteger(p.race_id)) continue;
    const base = Number.isInteger(p.base_race_id) ? p.base_race_id : p.race_id;
    baseTable[p.race_id] = base;
    if (Number.isInteger(p.form_identity)) formTable[p.race_id] = p.form_identity;
  }
  const baseOf = (race) => (Number.isInteger(baseTable[race]) ? baseTable[race] : race);
  return (race) => {
    const own = formTable[race];
    if (Number.isInteger(own)) return own;
    const inherited = formTable[baseOf(race)];      // 皮肤：按本体所在形态组归
    return Number.isInteger(inherited) ? inherited : baseOf(race);
  };
}

const asBase = (race, baseOf) => (baseOf ? baseOf(race) : race);
// 去重用的身份：优先 opts.identityOf（形态组），否则退回本体（旧调用行为不变）
const asIdentity = (race, baseOf, identityOf) => (identityOf ? identityOf(race) : asBase(race, baseOf));

// 某一身份组里，同本体已占位的座位（返回座位对象数组）。`identity` 缺省是独立单位。
export function sameBaseSeats(side, race, baseOf, identity, opts) {
  const id = identity || IDENTITY_INDEPENDENT;
  const o = opts || {};
  const target = asIdentity(race, baseOf, o.identityOf);
  return seatsOf(side, o).filter((s) => s.identity === id
    && asIdentity(s.race, baseOf, o.identityOf) === target);
}

// 同本体是否已在本方**同一身份组**占位；返回座位或 null。
// 神使与独立本体允许共存：只查目标身份那一组，另一组不算重复（规格第 3 节）。
export function duplicateOf(side, race, baseOf, identity, opts) {
  const hit = sameBaseSeats(side, race, baseOf, identity, opts);
  return hit.length ? hit[0] : null;
}

// 整份阵容的本体重复诊断（导入的旧存档、阵型代码可能已经带上重复）。
// 按身份分组，组内才判重复；神使与独立本体同本体不再报错。
export function duplicatesIn(side, baseOf, opts) {
  const o = opts || {};
  const groups = new Map();
  for (const s of seatsOf(side, o)) {
    const key = s.identity + "|" + asIdentity(s.race, baseOf, o.identityOf);
    if (!groups.has(key)) groups.set(key, []);
    groups.get(key).push(s);
  }
  const out = [];
  for (const [, list] of groups) {
    if (list.length < 2) continue;
    const base = asIdentity(list[0].race, baseOf, o.identityOf);
    const where = list.map((s) => (s.slot + 1) + "号格" + s.label).join("、");
    out.push((list[0].identity === IDENTITY_SERVANT ? "神使" : "已上阵单位") + "本体 " + base
      + " 重复上阵：" + where);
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

// 移动身份对应的 keys：旧键 → 新键（主精灵 p<旧> → p<新>，同格神使 a<旧> → a<新>）。
// 判断必须按**旧键自己的前缀**，不能拿旧键去比 "p"+toSlot：那样主精灵会被误判成神使、
// 写成 a<新>，养成方案与覆盖就跟着丢了（fix.selftest.mjs 的 F01「移动没有迁移 extras」）。
function movedKeys(keys, fromSlot, toSlot) {
  void fromSlot;
  return keys.map((k) => (k.charAt(0) === "p" ? "p" : "a") + toSlot);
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
// 去重只看**独立占格单位**这一身份组：本格已有同本体主精灵时是「替换自己」，不算重复（规格第 3 节）。
export function placeFromLibrary(side, slot, race, opts) {
  const o = opts || {};
  if (!isSlot(slot)) throw new Error("格号不合法：" + slot);
  if (!Number.isInteger(race)) throw new Error("精灵编号不合法");
  const baseOf = o.baseOf;
  const dup = duplicateOf(side, race, baseOf, IDENTITY_INDEPENDENT, o);
  const mi = mainIndex(side, slot);
  const sameUnit = dup && dup.role === "main" && dup.slot === slot;
  if (dup && !sameUnit) {
    throw new Error("本体 " + asIdentity(race, baseOf, o.identityOf) + " 已在 " + (dup.slot + 1) + " 号格（" + dup.label
      + "），同一方不能重复上阵（神使与独立单位可以各一只，但要分别上阵）");
  }
  if (mi < 0 && linkOwnerIndex(side, slot) >= 0) {
    const owner = linkOwnerIndex(side, slot);
    throw new Error((slot + 1) + " 号格是 " + (side.formation.ps[owner].p + 1) + " 号格精灵的契约/召唤精灵占的格，不能放主精灵");
  }
  if (mi >= 0 && o.replace === false) throw new Error((slot + 1) + " 号格已有主精灵，请用移动或交换");
  const s = clone(side);
  dropMain(s, slot);
  s.formation.ps.push({ p: slot, r: race });
  ensureCapacity(s, o);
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

// 拖拽落点有两种：阵格（`kind:"cell"` 的 payload 落点）与「拖到这里下阵」区域（DROP_ZONE）。
// 纯函数把「格号/下阵区 + 载荷」翻译成阵容变更，界面只负责显示结果与中文原因。
export { DROP_ZONE };

// payload:
//   {kind:"library", team, pet:{race_id, instance_id?}}            库/背包 → 阵格
//   {kind:"cell", team, slot, role:"main"}                         主精灵 → 空格（移动）/ 另一主精灵格（交换）/ 下阵区（下阵）
//   {kind:"cell", team, slot, role:"link", kind2:"契约"|"召唤"|"神使"}  独立契约/召唤 → 空格；神使拖到阵格拒绝、拖到下阵区只解除神使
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
  if (payload.kind === "cell") validateDragSource(side, payload);
  if (targetSlot === DROP_ZONE) return dropToZone(side, payload, o);
  if (!isSlot(targetSlot)) throw new Error("目标格号不合法：" + targetSlot);
  if (payload.kind === "library") {
    const pet = payload.pet || {};
    if (!Number.isInteger(pet.race_id)) throw new Error("这条精灵没有编号，不能上阵");
    const had = mainIndex(side, targetSlot) >= 0;
    let next = placeFromLibrary(side, targetSlot, pet.race_id, o);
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
    if (payload.kind2 === "神使") throw new Error("神使与主人同格，不能单独拖动；请拖动它的主人，或把神使拖到下阵区解除");
    return { side: moveLink(side, from, targetSlot),
      message: "已把契约/召唤精灵移到 " + (targetSlot + 1) + " 号格（主人与养成不变）" };
  }
  throw new Error("不认识的拖拽类型：" + payload.kind);
}

function validateDragSource(side, payload) {
  const slot = Number(payload.slot);
  if (!isSlot(slot)) throw new Error("拖动来源格号不合法：" + payload.slot);
  const source = occupantsAt(side, slot).find((u) => u.role === payload.role);
  if (!source || (payload.race !== undefined && source.race !== payload.race)
      || (payload.role === "link" && payload.kind2 !== source.kind)
      || (payload.ownerSlot !== undefined && source.ownerSlot !== payload.ownerSlot)
      || (payload.ownerRace !== undefined && source.entry.r !== payload.ownerRace)) {
    throw new Error("拖动来源已变化，请重新拖动当前单位");
  }
}

// 「拖到这里下阵」：只处理从阵格拖出来的单位；库/背包条目拖到这里什么都不做（不删已有单位）。
function dropToZone(side, payload, o) {
  if (payload.kind !== "cell") {
    throw new Error("这条内容来自精灵库，拖到下阵区不会改变阵容；请把它拖到阵格，或用「下阵」按钮移除已上阵的单位");
  }
  const slot = Number(payload.slot);
  if (!isSlot(slot)) throw new Error("拖动来源格号不合法：" + payload.slot);
  const label = (race, fallback) => (fallback ? String(fallback) : (o.nameOf || ((r) => String(r)))(race));
  const shown = label(payload.race, payload.label);
  const occ = occupantsAt(side, slot);
  if (payload.role === "main") {
    const e = mainIndex(side, slot);
    if (e < 0) throw new Error((slot + 1) + " 号格没有主精灵");
    const owner = side.formation.ps[e];
    const hasServant = !!(owner.a && owner.a.p === slot);
    const independent = (side.formation.ps || []).filter((x) => x.a && x.a.p !== x.p && x.p === slot);
    const also = [];
    if (hasServant) also.push("同格神使");
    if (independent.length) also.push("独立占格的契约/召唤精灵");
    return { side: removeFromField(side, slot),
      message: "已把 " + (slot + 1) + " 号格的主精灵 " + shown + " 下阵"
        + (also.length ? "（连同它的" + also.join("与") + "，相关养成与位置引用一并清理）" : "") };
  }
  // 独立契约/召唤精灵、同格神使：只解除这一只，主人保留
  if (payload.kind2 === "神使") {
    const owner = mainIndex(side, slot) >= 0 ? side.formation.ps[mainIndex(side, slot)] : null;
    if (!owner || !(owner.a && owner.a.p === slot)) throw new Error((slot + 1) + " 号格没有神使");
    return { side: clearLink(side, slot),
      message: "已解除 " + (slot + 1) + " 号格 " + shown + " 的神使（主人保留）" };
  }
  const li = linkOwnerIndex(side, slot);
  if (li < 0) throw new Error((slot + 1) + " 号格没有可下阵的契约/召唤精灵");
  const owner = side.formation.ps[li];
  const kind = owner.ar === 1 ? "召唤" : "契约";
  return { side: clearLink(side, owner.p),
    message: "已解除 " + (owner.p + 1) + " 号格 " + shown + " 的" + kind + "精灵（主人保留）" };
}

// 单位下阵：主精灵连带它的同格神使、独立占格的契约/召唤精灵与 extras，并清理位置引用。
// 同格神使单独下阵请用 clearLink（绝不能按格号调用 removeAt，那会连着主人一起删掉）。
function removeFromField(side, slot) {
  const s = clone(side);
  dropMain(s, slot);
  return s;
}

export function clearLink(side, ownerSlot) {
  const s = clone(side);
  const mi = mainIndex(s, ownerSlot);
  if (mi < 0 || !s.formation.ps[mi].a) return s;
  const at = s.formation.ps[mi].a.p;
  delete s.extras["a" + at];
  delete s.formation.ps[mi].a;
  delete s.formation.ps[mi].ar;
  if (at !== ownerSlot) clearPositionRefs(s, [at]);
  return s;
}

export function setLink(side, ownerSlot, race, kind, linkSlot, opts) {
  if (!(kind in LINK_KINDS)) throw new Error("关联种类只能是 契约、召唤、神使");
  // 2026-10-11 规格第 3 节：去重按**这次要写入的身份**分组——
  // 神使只和别人的神使比本体（同一只神使不能挂在两位主人身上），独立关联只和独立占格单位比本体
  // （主精灵与独立契约/召唤精灵同本体仍要拒绝）。两组之间允许共存。
  const baseOf = (opts || {}).baseOf;
  const mi0 = mainIndex(side, ownerSlot);
  if (mi0 < 0) throw new Error((ownerSlot + 1) + " 号格没有主精灵");
  const identity = kind === "神使" && carryKindOf(side.formation.ps[mi0].r, race, opts) === "神使"
    ? IDENTITY_SERVANT : IDENTITY_INDEPENDENT;
  const sameOwnerSlot = (s) => s.ownerSlot === ownerSlot && s.role === "link";
  const dup = duplicateOf(side, race, baseOf, identity, opts);
  // 替换主人自己原有的那只（不论原来是契约还是神使）都可以：它马上就要被换掉，不算重复
  if (dup && !sameOwnerSlot(dup)) {
    throw new Error("本体 " + asIdentity(race, baseOf, (opts || {}).identityOf) + " 已在 " + (dup.slot + 1) + " 号格（"
      + (identity === IDENTITY_SERVANT ? "神使" : dup.label) + "），同一方不能重复上阵");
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
  ensureCapacity(s, opts);
  return s;
}

// ---------------------------------------------------------------- 形态（自由切换）

// 切换这一格单位的形态：`key` 是 occupantsAt 给的 extras 键（主精灵 "p<格>"、关联/神使 "a<格>"）。
// 形态在官方数据里就是独立的 raceId，所以只改 raceId：技能/属性/天命/专属插件与面板模板都按 raceId
// 自动重装（同组形态的养成槽位与专属归属一致，官方数据核对过），该格 extras（养成方案/覆盖/插件）保留。
// 契约/召唤/神使的位置与身份不变；若新形态的携带关系不同，运行前的后端校验会给出中文原因。
export function setForm(side, slot, race, key) {
  const target = Number(race);
  if (!Number.isInteger(target) || target <= 0) throw new Error("形态 raceId 无效：" + race);
  const occKey = (o) => o.key || (o.role === "main" ? "p" + slot : "a" + slot);
  const occ = occupantsAt(side, slot).find((o) => occKey(o) === key);
  if (!occ) throw new Error((slot + 1) + " 号格没有这个单位，不能切换形态");
  const s = clone(side);
  if (occ.role === "main") {
    const mi = mainIndex(s, slot);
    if (mi < 0) throw new Error((slot + 1) + " 号格没有主精灵");
    s.formation.ps[mi].r = target;
    return s;
  }
  // 关联/神使写在主人的 a 里（`a.p` 是它自己的格）
  const owner = s.formation.ps.find((entry) => entry.a && Number(entry.a.p) === slot
    && Number(entry.a.r) === Number(occ.race));
  if (!owner) throw new Error((slot + 1) + " 号格的关联精灵找不到主人记录");
  owner.a.r = target;
  return s;
}

// ---------------------------------------------------------------- 英雄技/通灵技/元能技/幻元技

function setSc(side, key, value) {
  const s = clone(side);
  if (value === null || value === undefined || value === "") delete s.formation.sc[key];
  else s.formation.sc[key] = value;
  return s;
}

export const setHero = (side, id) => setSc(side, "h", id ? { i: Number(id) } : null);
export const setPsychic = (side, id) => setSc(side, "p", id ? { i: Number(id) } : null);

// `sc.ts.s` 的**两条**条目（规格 2026-10-12 第 4 节）：
//   第 1 条 = 元素技/赋能技（`s[0].p` 是目标格、`s[0].i` 是效果下标），第 2 条 = 幻元技
//   （`s[0].p` 是**施放者格**、`s[0].i` 是所选属性下标）。两者都是 `{i: 技能号, s: [{p, i}]}`，
//   所以只能按**后端给的幻元技技能号集合**区分类型，前端不写死编号、也不按段的位置猜。
function transformSegs(side) {
  const sc = (side.formation || {}).sc;
  const ts = sc && sc.ts;
  return ts && Array.isArray(ts.s) ? ts.s : [];
}

function selfIdsSet(selfSkillIds) {
  if (selfSkillIds instanceof Set) return selfSkillIds;
  return new Set((selfSkillIds || []).map(Number));
}

function isSelfElementSeg(seg, ids) {
  return isPlain(seg) && ids.has(Number(seg.i));
}

// 写回 `ts.s`：空数组时删掉 ts（与客户端「没有转换技就不写这一项」一致）
function writeTransformSegs(side, segs) {
  const s = clone(side);
  if (!isPlain(s.formation)) s.formation = {};
  if (!isPlain(s.formation.sc)) s.formation.sc = {};
  if (segs.length) s.formation.sc.ts = { s: segs };
  else delete s.formation.sc.ts;
  return s;
}

// 元素技/赋能技条目（只有一条；`setElementSkill` 只替换这一条，保留幻元技条目）
export function setElementSkill(side, skillId, targetSlot, selfSkillIds) {
  const ids = selfIdsSet(selfSkillIds);
  const rest = transformSegs(side).filter((seg) => isSelfElementSeg(seg, ids));
  const element = skillId
    ? [{ s: [{ p: Number(targetSlot), i: 0 }], i: Number(skillId) }]
    : [];
  return writeTransformSegs(side, element.concat(rest));
}

// 幻元技条目（整阵只保留一条：设置时删掉所有已有幻元技条目再写新的一条，元素技条目保留且排在前面；
// skillId 为空时只删 casterSlot 那一条，casterSlot 为 null 时删全部）
export function setSelfElementSkill(side, skillId, casterSlot, index, selfSkillIds) {
  const ids = selfIdsSet(selfSkillIds);
  const allSegs = transformSegs(side);
  const elementSegs = allSegs.filter((seg) => !isSelfElementSeg(seg, ids));
  if (skillId) {
    const cSlot = Number(casterSlot);
    const idx = Number(index);
    const newSelf = {
      s: [{ p: cSlot, i: Number.isInteger(idx) ? idx : 0 }],
      i: Number(skillId),
    };
    return writeTransformSegs(side, elementSegs.concat([newSelf]));
  }
  if (casterSlot == null) {
    return writeTransformSegs(side, elementSegs);
  }
  const cSlot = Number(casterSlot);
  const remainingSelf = allSegs.filter((seg) => {
    if (!isSelfElementSeg(seg, ids)) return false;
    const first = (seg.s || [])[0] || {};
    return Number(first.p) !== cSlot;
  });
  return writeTransformSegs(side, elementSegs.concat(remainingSelf));
}

export function setElementSkillTarget(side, targetSlot, selfSkillIds) {
  const cur = elementSkillOf(side, selfSkillIds);
  if (!cur || !cur.skillId) return clone(side);
  return setElementSkill(side, cur.skillId, targetSlot, selfSkillIds);
}

export function setSelfElementIndex(side, index, selfSkillIds, casterSlot) {
  let targetSlot = casterSlot;
  let targetSkillId = null;
  const list = selfElementSkillsOf(side, selfSkillIds);
  if (targetSlot == null) {
    if (!list.length) return clone(side);
    targetSlot = list[0].casterSlot;
    targetSkillId = list[0].skillId;
  } else {
    const cur = list.find((x) => Number(x.casterSlot) === Number(targetSlot));
    if (!cur || !cur.skillId) return clone(side);
    targetSkillId = cur.skillId;
  }
  return setSelfElementSkill(side, targetSkillId, targetSlot, index, selfSkillIds);
}

export const heroOf = (side) => ((side.formation.sc || {}).h || {}).i || null;
export const psychicOf = (side) => ((side.formation.sc || {}).p || {}).i || null;
export function elementSkillOf(side, selfSkillIds) {
  const ids = selfIdsSet(selfSkillIds);
  const seg = transformSegs(side).find((x) => !isSelfElementSeg(x, ids));
  if (!seg) return null;
  return { skillId: seg.i, targetSlot: ((seg.s || [])[0] || {}).p };
}

export function selfElementSkillsOf(side, selfSkillIds) {
  const ids = selfIdsSet(selfSkillIds);
  const out = [];
  for (const seg of transformSegs(side)) {
    if (!isSelfElementSeg(seg, ids)) continue;
    const first = (seg.s || [])[0] || {};
    out.push({ skillId: seg.i, casterSlot: first.p, index: first.i });
  }
  return out.sort((a, b) => (Number(a.casterSlot) || 0) - (Number(b.casterSlot) || 0));
}

export function selfElementSkillOf(side, selfSkillIds) {
  const list = selfElementSkillsOf(side, selfSkillIds);
  return list.length ? list[0] : null;
}

const ELEMENT_ID_BY_NAME = Object.fromEntries(
  Object.entries(ELEMENTS).map(([id, name]) => [name, Number(id)]),
);

// 由官方编号或神属性中文名解析数值属性编号；无法识别返回 null。
export function elementIdOf(rawElement, name) {
  if (rawElement !== null && rawElement !== undefined && rawElement !== "") {
    const n = Number(rawElement);
    if (Number.isInteger(n)) return n;
  }
  if (name && Object.prototype.hasOwnProperty.call(ELEMENT_ID_BY_NAME, String(name))) {
    return ELEMENT_ID_BY_NAME[String(name)];
  }
  return null;
}

// 转换属性覆盖（纯函数）：计算布阵格中因元素技/幻元技发生属性覆盖的映射
// 元素技：若当前技能有目标属性，则目标格得到 { element_id, name, source: "元素技" }（赋能技无目标属性，不产生覆盖）
// 幻元技：施放者格得到 { element_id, name: matched.name, source: "幻元" }
// 两者同格时以幻元技为准
export function elementOverridesOf(side, selfSkillIds, elementSkills, selfSkills) {
  const out = {};
  const ids = selfSkillIds != null ? selfSkillIds : new Set((selfSkills || []).map((s) => Number(s.id)));
  const ele = elementSkillOf(side, ids);
  if (ele && ele.skillId != null && ele.targetSlot != null) {
    const eleDef = (elementSkills || []).find((s) => Number(s.id) === Number(ele.skillId));
    const eleName = eleDef && (eleDef.element_name || (eleDef.element != null ? ELEMENTS[String(eleDef.element)] : null));
    if (eleDef && eleName) {
      out[Number(ele.targetSlot)] = {
        element_id: elementIdOf(eleDef.element, eleName),
        name: eleName,
        source: "元素技",
      };
    }
  }
  for (const seg of selfElementSkillsOf(side, ids)) {
    if (seg.casterSlot == null) continue;
    const sDef = (selfSkills || []).find((s) => Number(s.id) === Number(seg.skillId));
    const attrs = (sDef && sDef.attributes) || [];
    const matched = attrs.find((a) => Number(a.index) === Number(seg.index));
    const matchedName = matched && (matched.name || (matched.element != null ? ELEMENTS[String(matched.element)] : null));
    if (matched && matchedName) {
      out[Number(seg.casterSlot)] = {
        element_id: elementIdOf(matched.element, matchedName),
        name: matchedName,
        source: "幻元",
      };
    }
  }
  return out;
}

// 布阵格高亮目标（纯函数，升序去重）:
// summon: 被召唤的目标 = 格里有独立占格的契约/召唤精灵（occupantsAt 里 role === "link" 且 kind 为「契约」或「召唤」的单位所在格）
// effect: 元能技、幻元技的生效目标 = 元素技/赋能技条目的目标格（elementSkillOf.targetSlot）+ 幻元技条目的施放者格（selfElementSkillsOf 全部）
export function gridHighlights(side, selfSkillIds) {
  if (!side || !side.formation) return { summon: [], effect: [] };
  const summon = [];
  for (let slot = 0; slot < 9; slot++) {
    const occ = occupantsAt(side, slot);
    if (occ.some((u) => u.role === "link" && (u.kind === "契约" || u.kind === "召唤"))) {
      summon.push(slot);
    }
  }
  const effectSlots = [];
  const ele = elementSkillOf(side, selfSkillIds);
  if (ele && ele.skillId != null && ele.targetSlot != null && Number.isInteger(Number(ele.targetSlot))) {
    effectSlots.push(Number(ele.targetSlot));
  }
  for (const seg of selfElementSkillsOf(side, selfSkillIds)) {
    if (seg.casterSlot != null && Number.isInteger(Number(seg.casterSlot))) {
      effectSlots.push(Number(seg.casterSlot));
    }
  }
  const effect = [...new Set(effectSlots)].sort((a, b) => a - b);
  return { summon, effect };
}

// ---------------------------------------------------------------- 元能技资格纯函数
// 授予者池 = 主精灵 + **独立占格的契约/召唤精灵**（契约兽可以是元素师/赋能师/幻元师，
// 主人口径 2026-11-16：契约兽的元能技、幻元技、英雄技都可用）。神使与主人同格，不进池。
export function transformCasters(side) {
  const out = [];
  for (const u of unitList(side || emptySide())) {
    if (u.role === "link" && !(u.entry && Number(u.entry.ar) === 2 && u.kind === "神使")) {
      if (Number.isInteger(Number(u.slot))) {
        out.push({ slot: Number(u.slot), race: u.race, main: false });
      }
      continue;
    }
    if (u.role === "main" && Number.isInteger(Number(u.slot))) {
      out.push({ slot: Number(u.slot), race: u.race, main: true });
    }
  }
  return out;
}

export function elementSkillCandidates(side, byRace, elementSkills) {
  const casters = transformCasters(side).slice().sort((a, b) => a.slot - b.slot);
  const grantorsBySkill = {};
  for (const m of casters) {
    const meta = (byRace && byRace[m.race]) || {};
    const skillId = meta.element_skill;
    if (skillId != null) {
      const list = grantorsBySkill[skillId] || (grantorsBySkill[skillId] = []);
      list.push({ slot: m.slot, race: m.race, name: meta.name || "" });
    }
  }
  const out = [];
  for (const s of (elementSkills || [])) {
    const sid = Number(s.id);
    const granters = grantorsBySkill[sid] || grantorsBySkill[String(sid)];
    if (granters && granters.length) {
      out.push(Object.assign({}, s, { granters }));
    }
  }
  return out;
}

export function isElementSkillValid(side, skillId, byRace) {
  if (skillId == null || skillId === "") return false;
  const targetId = Number(skillId);
  return transformCasters(side).some((m) => {
    const meta = (byRace && byRace[m.race]) || {};
    return Number(meta.element_skill) === targetId;
  });
}

export function cleanInvalidElementSkill(nextSide, prevSide, byRace, selfSkillIds) {
  const prevEle = elementSkillOf(prevSide, selfSkillIds);
  if (!prevEle || !prevEle.skillId) return { side: nextSide, cleared: false, skillId: null, clearedSkillId: null };
  const prevValid = isElementSkillValid(prevSide, prevEle.skillId, byRace);
  if (!prevValid) return { side: nextSide, cleared: false, skillId: null, clearedSkillId: null };

  const curEle = elementSkillOf(nextSide, selfSkillIds);
  if (!curEle || !curEle.skillId || Number(curEle.skillId) !== Number(prevEle.skillId)) {
    return { side: nextSide, cleared: false, skillId: null, clearedSkillId: null };
  }

  const curValid = isElementSkillValid(nextSide, curEle.skillId, byRace);
  if (!curValid) {
    const clearedSide = setElementSkill(nextSide, null, null, selfSkillIds);
    return { side: clearedSide, cleared: true, skillId: curEle.skillId, clearedSkillId: curEle.skillId };
  }
  return { side: nextSide, cleared: false, skillId: null, clearedSkillId: null };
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

// 界面上阵统计：`occupied` 是独立占格单位数（主精灵 + 独立契约/召唤；同格神使不计），
// 用于显示和人数校验；我方上限七人，PVE 敌方上限九人。
export function counts(side) {
  const out = { mains: 0, links: 0, servants: 0, whiteboards: 0, occupied: 0 };
  for (const e of side.formation.ps || []) {
    out.mains += 1;
    out.occupied += 1;
    if (e.r === WHITEBOARD_RACE) out.whiteboards += 1;
    if (e.a) {
      if (e.ar === 2 && e.a.p === e.p) out.servants += 1; else { out.links += 1; out.occupied += 1; }
      if (e.a.r === WHITEBOARD_RACE) out.whiteboards += 1;
    }
  }
  return out;
}

// opts.baseOf 给出时连本体重复一起校验（前端提示用；后端仍独立校验）。
// 我方最多七个独立占格单位；PVE 敌方允许九个，PVP 双方仍遵守场景限制。
export function occupancyLimit(opts) {
  const o = opts || {};
  return Number(o.team) === 1 && !o.pvp ? 9 : 7;
}

function ensureCapacity(side, opts) {
  const limit = occupancyLimit(opts);
  const occupied = counts(side).occupied;
  if (occupied > limit) throw new Error("最多上阵 " + limit + " 人（主精灵与契约/召唤精灵合计；现有 " + occupied + " 人）");
}

export function lineupErrors(side, lineup, opts) {
  const c = counts(side);
  const [maxMain, maxLink] = lineup ? lineup.split("+").map(Number) : [9, 9];
  const errors = [];
  const limit = occupancyLimit(Object.assign({ pvp: !!lineup }, opts));
  if (c.occupied > limit) errors.push("最多上阵 " + limit + " 人（主精灵与契约/召唤精灵合计；现有 " + c.occupied + " 人）");
  if (c.mains > maxMain) errors.push("主精灵最多 " + maxMain + " 只（现有 " + c.mains + " 只）");
  if (c.links > maxLink) errors.push("契约/召唤精灵最多 " + maxLink + " 只（现有 " + c.links + " 只）");
  if (c.whiteboards > 1) errors.push("白板精英每方最多 1 只");
  duplicatesIn(side, (opts || {}).baseOf, opts).forEach((e) => errors.push(e));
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
