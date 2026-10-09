// 一方阵容 Side 的纯函数：结构与后端 aoqi_sim/lineup.py 一致（formation = 阵型代码解码结构 + extras 等附加项）。
// 契约、召唤精灵占自己的格子；神使与主人同格。所有函数返回新对象，不修改入参。
import { LINK_KINDS, WHITEBOARD_RACE } from "./consts.js";

const clone = (x) => JSON.parse(JSON.stringify(x));

export function emptySide() {
  return { formation: { ps: [], sc: {} }, extras: {}, affix: 0, scene_plugins_off: [], scene_plugins_add: [], pvp: null };
}

const isSlot = (v) => Number.isInteger(v) && v >= 0 && v <= 8;

export function normalizeSide(x) {
  const out = emptySide();
  if (!x || typeof x !== "object") return out;
  const f = x.formation && typeof x.formation === "object" ? x.formation : {};
  if (Array.isArray(f.ps)) {
    out.formation.ps = f.ps.filter((e) => e && isSlot(e.p) && Number.isInteger(e.r)).map((e) => {
      const item = { p: e.p, r: e.r };
      if (e.a && isSlot(e.a.p) && Number.isInteger(e.a.r)) {
        item.a = { p: e.a.p, r: e.a.r };
        if (e.ar === 1 || e.ar === 2) item.ar = e.ar;
      }
      return item;
    });
  }
  if (f.sc && typeof f.sc === "object" && !Array.isArray(f.sc)) out.formation.sc = clone(f.sc);
  if (x.extras && typeof x.extras === "object" && !Array.isArray(x.extras)) out.extras = clone(x.extras);
  if (Number.isInteger(x.affix) && x.affix >= 0 && x.affix <= 9) out.affix = x.affix;
  for (const k of ["scene_plugins_off", "scene_plugins_add"]) {
    if (Array.isArray(x[k])) out[k] = x[k].filter((v) => typeof v === "string");
  }
  if (x.pvp && typeof x.pvp === "object") out.pvp = clone(x.pvp);
  return out;
}

function mainIndex(side, slot) {
  return side.formation.ps.findIndex((e) => e.p === slot);
}

function linkOwnerIndex(side, slot) {
  // 位于 slot 的契约/召唤关联精灵（不含神使：神使与主人同格，由主精灵代表这一格）
  return side.formation.ps.findIndex((e) => e.a && e.a.p === slot && e.ar !== 2);
}

export function occupantsAt(side, slot) {
  const out = [];
  const mi = mainIndex(side, slot);
  if (mi >= 0) {
    const e = side.formation.ps[mi];
    out.push({ role: "main", entry: e, race: e.r, key: "p" + slot });
    if (e.a && e.ar === 2) out.push({ role: "link", entry: e, race: e.a.r, key: "a" + slot, kind: "神使" });
  }
  const li = linkOwnerIndex(side, slot);
  if (li >= 0) {
    const e = side.formation.ps[li];
    out.push({ role: "link", entry: e, race: e.a.r, key: "a" + slot, kind: e.ar === 1 ? "召唤" : "契约", ownerSlot: e.p });
  }
  return out;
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

export function removeAt(side, slot) {
  const s = clone(side);
  const mi = mainIndex(s, slot);
  if (mi >= 0) {
    const e = s.formation.ps[mi];
    if (e.a) delete s.extras["a" + e.a.p];
    delete s.extras["p" + slot];
    s.formation.ps.splice(mi, 1);
    return s;
  }
  const li = linkOwnerIndex(s, slot);
  if (li >= 0) {
    delete s.formation.ps[li].a;
    delete s.formation.ps[li].ar;
    delete s.extras["a" + slot];
  }
  return s;
}

export function clearLink(side, ownerSlot) {
  const s = clone(side);
  const mi = mainIndex(s, ownerSlot);
  if (mi < 0 || !s.formation.ps[mi].a) return s;
  delete s.extras["a" + s.formation.ps[mi].a.p];
  delete s.formation.ps[mi].a;
  delete s.formation.ps[mi].ar;
  return s;
}

export function setLink(side, ownerSlot, race, kind, linkSlot) {
  if (!(kind in LINK_KINDS)) throw new Error("关联种类只能是 契约、召唤、神使");
  let s = clearLink(side, ownerSlot);
  const mi = mainIndex(s, ownerSlot);
  if (mi < 0) throw new Error((ownerSlot + 1) + " 号格没有主精灵");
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

export const heroOf = (side) => ((side.formation.sc || {}).h || {}).i || null;
export const psychicOf = (side) => ((side.formation.sc || {}).p || {}).i || null;
export function elementSkillOf(side) {
  const first = (((side.formation.sc || {}).ts || {}).s || [])[0];
  if (!first) return null;
  return { skillId: first.i, targetSlot: ((first.s || [])[0] || {}).p };
}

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

export function counts(side) {
  const out = { mains: 0, links: 0, servants: 0, whiteboards: 0 };
  for (const e of side.formation.ps) {
    out.mains += 1;
    if (e.r === WHITEBOARD_RACE) out.whiteboards += 1;
    if (e.a) {
      if (e.ar === 2) out.servants += 1; else out.links += 1;
      if (e.a.r === WHITEBOARD_RACE) out.whiteboards += 1;
    }
  }
  return out;
}

export function lineupErrors(side, lineup) {
  const c = counts(side);
  const [maxMain, maxLink] = lineup ? lineup.split("+").map(Number) : [9, 9];
  const errors = [];
  if (c.mains > maxMain) errors.push("主精灵最多 " + maxMain + " 只（现有 " + c.mains + " 只）");
  if (c.links > maxLink) errors.push("契约/召唤精灵最多 " + maxLink + " 只（现有 " + c.links + " 只）");
  if (c.whiteboards > 1) errors.push("白板精英每方最多 1 只");
  return errors;
}

export function gridSlot(team, row, col) {
  return team === 0 ? (2 - col) * 3 + row : col * 3 + row;
}
