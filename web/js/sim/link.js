// 关联选择器（「契约 / 召唤」合并入口 + 携带入口「神使」）的纯逻辑与异步状态机。
// editor.js 的 mountLinkBox 只调用这里的 buildLinkView，再把视图模型画成 DOM；本模块不碰 DOM，
// Node 自检 link.selftest.mjs 直接驱动同一份逻辑（不复制实现、也不匹配源码字符串）。
//
// 用户 2026-10-11 口径：界面上的「神使」是**携带入口的统称**，包含官方 CarryConfigXML 的三类候选——
// 神使（type 4）、天觉召唤（type 8）、书灵（type 16）。主人资格 = 三类里有任一类官方候选；
// 只有三类都没有的主人（完全不在携带表里）才排除。三类候选都要照常显示真实精灵名与具体种类；
// 可设定资格读后端精确 modeled_races；缺模板/未支持的配对标「不可用」，保持候选可见。
import { LINK_KINDS } from "./consts.js";
import { shortName } from "../util.js";
import { occupantsAt } from "./side.js";

export const ENTRY_CONTRACT = "契约 / 召唤";
export const ENTRY_SERVANT = "神使";
export const ENTRIES = [ENTRY_CONTRACT, ENTRY_SERVANT];
// 携带入口涵盖的三类（官方 type 字段口径）
export const CARRY_KINDS = ["神使", "天觉召唤", "书灵"];
// 后端 `/api/carry` 没给 modeled_kinds 时的保守回退（与 aoqi_sim/carry.MODELED_KINDS 一致）
export const DEFAULT_MODELED_KINDS = ["神使"];
export const UNMODELED_REASON = "当前尚不支持此携带效果";
export const NO_CARRY_OWNER_NOTE = "本方没有可携带神使、天觉召唤或书灵的主人";
export const NO_SUMMON_OWNER_NOTE = "本方没有具备官方召唤关系的主人；请先上阵召唤师或与契约精灵有官方关系的主体";
const UNKNOWN_KIND = "未登记携带类型";

// Only an exact, authoritative relation may enable the servant coexistence exception.
// Older merged responses with several kinds cannot identify a particular skin safely.
export function carryKindFromInfo(info, race) {
  if (!info || info.available === false) return null;
  const row = (info.candidates || []).find((c) => (c.races || []).includes(race));
  if (!row) return null;
  if (row.race_kinds && row.race_kinds[String(race)]) return row.race_kinds[String(race)];
  const kinds = row.kinds && row.kinds.length ? row.kinds : [row.kind];
  return kinds.length === 1 && CARRY_KINDS.includes(kinds[0]) ? kinds[0] : null;
}

export function carryResolver(infos) {
  return (owner, race) => carryKindFromInfo(infos.get(owner), race);
}

export function carryWarnings(side, resolve) {
  return (((side || {}).formation || {}).ps || []).filter((e) => e.a && Number(e.ar) === 2
    && !resolve(e.r, e.a.r)).map((e) => (e.p + 1) + " 号格携带关系尚未确认，暂不放行同本体共存");
}

export function createLinkState() {
  return { entry: ENTRY_CONTRACT, owner: null, ownerTouched: false, race: null, target: null, token: 0 };
}

// 阵型代码里的 ar → 界面种类（无 ar 是契约、1 是召唤、2 是神使）
export function kindTextOf(ar) {
  const n = Number(ar);
  if (n === LINK_KINDS["召唤"]) return "召唤";
  if (n === LINK_KINDS["神使"]) return "神使";
  return "契约";
}

/** 写盘用的关联种类：合并入口新建默认「契约」（省略 ar）；已有 ar=1 的召唤在改候选时保持召唤。
 *
 *  切换入口、选主人或重绘都不经过这里，所以不会把旧代码/旧存档里的 1 改成空值。 */
export function kindToWrite(entry, current) {
  if (entry === ENTRY_SERVANT) return "神使";
  return Number(current && current.ar) === LINK_KINDS["召唤"] ? "召唤" : "契约";
}

// 已建模的携带种类：优先后端声明（buildable 只表示养成模板可构建，不等于可设定）
export function modeledKinds(info) {
  const list = info && info.modeled_kinds;
  return Array.isArray(list) ? list : DEFAULT_MODELED_KINDS;
}

/** 候选名称回退链：接口 name → 图鉴对应本体名称 → 对应允许 race 的图鉴名称 → 未知精灵（raceId N）。
 *
 *  `label`（携同 / 唤梦之湮 / 不朽书灵）是玩法标签，只进提示，不参与身份命名。 */
export function candidateName(item, names) {
  const table = names || {};
  const api = String((item && item.name) || "").trim();
  if (api) return api;
  const base = item && item.base_race_id;
  if (Number.isInteger(base) && table[base]) return table[base];
  for (const race of ((item && item.races) || [])) if (table[race]) return table[race];
  const race = item && item.race_id;
  if (Number.isInteger(race) && table[race]) return table[race];
  const shown = Number.isInteger(base) ? base : race;
  return "未知精灵（raceId " + shown + "）";
}

// 短名碰撞时补本体 raceId：同名候选（不同本体）在同一个下拉里必须能分清
function finishOptions(list) {
  const groups = new Map();
  for (const item of list) {
    const set = groups.get(item.short) || new Set();
    set.add(item.identity);
    groups.set(item.short, set);
  }
  return list.map((item) => {
    const collide = (groups.get(item.short) || new Set()).size > 1;
    const tail = [item.tail, collide ? "本体 " + item.identity : ""].filter(Boolean).join("，");
    return Object.assign({}, item, {
      label: item.short + (tail ? "（" + tail + "）" : "") + (item.usable ? "" : "（不可用：" + item.reason + "）"),
    });
  });
}

/** 携带入口的候选：三类全保留，真实精灵名开头 + 具体种类后缀 + 可用性/原因。
 *
 *  同一本体多类时按 `kinds` 全部标出，可提交 race 必须由后端 modeled_races 精确确认。
 *  旧接口只有单一已建模种类时保持兼容；多类信息不足时保守禁用。
 *  `already`（{本体raceId: "3 号格"}）是**别人的神使**已占的本体：同一只神使不能挂两位主人
 *  （规格第 3 节），这里同样禁用并写明位置，与后端 `_seat_duplicate_errors` 同一口径。 */
export function carryOptions(info, names, already) {
  const rows = (info && Array.isArray(info.candidates)) ? info.candidates : [];
  const modeled = modeledKinds(info);
  const taken = already || {};
  const out = rows.map((c) => {
    const kind = String((c && c.kind) || "").trim() || UNKNOWN_KIND;
    const kinds = (c && Array.isArray(c.kinds) && c.kinds.length) ? c.kinds.slice() : [kind];
    const races = (c && Array.isArray(c.races)) ? c.races : [];
    const identity = Number.isInteger(c && c.base_race_id) ? c.base_race_id
      : (races.length ? races[0] : (c && c.race_id));
    const name = candidateName(c, names);
    const exact = c && Array.isArray(c.modeled_races) ? c.modeled_races.filter((r) => races.includes(r))
      : (kinds.length === 1 && modeled.includes(kind) ? races : []);
    const race = exact.length ? exact[0] : (races.length ? races[0] : identity);
    const occupied = carryKindFromInfo(info, race) === "神使" ? (taken[identity] || taken[race]) : null;
    const reasons = [];
    if (c && c.buildable === false) reasons.push("缺少养成模板 5");
    if (!exact.length) reasons.push(UNMODELED_REASON);
    if (info && info.available === false) reasons.push("携带关系暂不可用");
    if (occupied) reasons.push("已是 " + occupied + "的神使（同一只神使不能挂两位主人）");
    return {
      race,
      name, short: shortName(name), kind, kinds, identity, tail: kinds.join("、"),
      usable: reasons.length === 0, reason: reasons.join("；"),
      title: [c && c.label ? "玩法标签：" + c.label : "", (c && c.desc) || "", c && c.reason, c && c.support_reason].filter(Boolean).join("　"),
    };
  });
  return finishOptions(out);
}

/** 本方**别的格子**已经占用的神使本体 → 位置说明（同一只神使不能挂两位主人，规格第 3 节）。
 *
 *  只看 `ar=2` 的同格携带关系；主人自己原有的那只不算（替换自己是允许的）。 */
export function servantsOnOtherOwners(side, ownerSlot, names, baseOf, carryKindOf) {
  const table = {};
  const asBase = (race) => (baseOf ? baseOf(race) : race);
  for (const e of ((side || {}).formation || {}).ps || []) {
    if (!e || !e.a || Number(e.ar) !== 2 || e.p === ownerSlot) continue;
    if (e.a.p !== e.p || !carryKindOf || carryKindOf(e.r, e.a.r) !== "神使") continue;
    const key = asBase(e.a.r);
    if (table[key] === undefined) {
      const name = (names || {})[e.a.r] || e.a.r;
      table[key] = (e.p + 1) + " 号格 " + shortName(name);
    }
  }
  return table;
}

/** 「契约 / 召唤」入口的候选（召唤表 SummonConfig，正系数）。 */
export function summonOptions(info, names) {
  const rows = (info && Array.isArray(info.contracts)) ? info.contracts : [];
  const out = rows.map((c) => {
    const race = c && c.race_id;
    const ok = Number.isInteger(race);
    const name = candidateName({ name: c && c.name, race_id: race }, names);
    return {
      race, name, short: shortName(name), kind: "", kinds: [], identity: ok ? race : 0,
      tail: c && c.coeff ? "系数 " + c.coeff : "", usable: ok,
      reason: ok ? "" : "召唤表这一项没有 raceId，无法设定", title: "",
    };
  });
  return finishOptions(out);
}

/** 携带入口的主人资格：三类里任一类有官方候选即可（available=false 不具备可确认资格）。 */
export function carryOwnerRank(info) {
  const candidates = (info && Array.isArray(info.candidates)) ? info.candidates : [];
  const available = !(info && info.available === false);
  const kinds = CARRY_KINDS.filter((k) => candidates.some((c) => c && c.kind === k));
  const hasRelation = available && candidates.length > 0;
  return {
    rank: hasRelation ? (kinds.indexOf(CARRY_KINDS[0]) >= 0 ? 0 : 1) : 2,
    kinds, available, hasRelation,
    reason: available
      ? (candidates.length ? "" : (info && info.reason) || "官方携带表里没有这位主人的可携带精灵")
      : ((info && info.reason) || "官方携带关系表 CarryConfigXML 不可用"),
  };
}

/** 契约/召唤入口的主人资格（P10）：后端 summoner_rank 优先，缺字段时按职业 + 召唤关系回退。 */
export function summonOwnerRank(info, pet) {
  const contracts = (info && Array.isArray(info.contracts)) ? info.contracts : [];
  const hasRelation = contracts.length > 0;
  const isSummoner = ((((pet || {}).job_groups || {})["特殊"]) || []).includes("神召唤师");
  const raw = info ? info.summoner_rank : null;
  const rank = typeof raw === "number" ? raw : (isSummoner && hasRelation ? 0 : (hasRelation ? 1 : 2));
  return {
    rank, hasRelation, isSummoner,
    reason: hasRelation ? "" : (info && info.error ? "读取召唤表失败：" + info.error : "没有官方召唤关系"),
  };
}

// 主人选择：手动选过的仍合法就保留，否则回到合法第一项（主人下阵/替换/换入口都会重新判定）
export function resolveOwner(state, eligible) {
  const best = eligible.length ? eligible[0].slot : null;
  const keep = eligible.some((t) => t.slot === state.owner) ? state.owner : null;
  return state.ownerTouched && keep != null ? keep : best;
}

function findCarryRow(race, carry) {
  const rows = (carry && Array.isArray(carry.candidates)) ? carry.candidates : [];
  for (const c of rows) {
    const races = Array.isArray(c.races) ? c.races : [];
    if (races.indexOf(race) >= 0 || Number(c.base_race_id) === race || Number(c.race_id) === race) return c;
  }
  return null;
}

function findContractRow(race, summon) {
  const rows = (summon && Array.isArray(summon.contracts)) ? summon.contracts : [];
  for (const c of rows) if (Number(c && c.race_id) === race) return c;
  return null;
}

/** 「当前：…」那一行：名称优先用官方候选（旧存档里的天觉召唤/书灵也认得出来），种类用真实携带种类。 */
export function currentLinkText(cur, ctx) {
  const o = ctx || {};
  if (!cur || !cur.a) return "当前：无";
  const names = o.names || {};
  const ar = Number(cur.ar);
  const race = Number(cur.a.r);
  let name = names[race] || "";
  let kind = kindTextOf(cur.ar);
  if (ar === LINK_KINDS["神使"]) {
    const hit = findCarryRow(race, o.carry);
    if (hit) {
      name = candidateName(hit, names);
      kind = (Array.isArray(hit.kinds) && hit.kinds.length ? hit.kinds.join("、") : hit.kind) || kind;
    }
  } else {
    const hit = findContractRow(race, o.summon);
    if (hit) name = candidateName({ name: hit.name, race_id: hit.race_id }, names);
  }
  if (!name) name = candidateName({ race_id: race }, names);
  const where = kind === "天觉召唤" ? "待召唤：有龙尊权能时到最大空格"
    : kind === "书灵" ? "给主人效果，不上场"
    : ar === LINK_KINDS["神使"] ? "与主人同格" : "占 " + (Number(cur.a.p) + 1) + " 号格";
  return "当前：主人 " + (Number(cur.p) + 1) + " 号格 → " + shortName(name) + "（" + kind + "，" + where + "）";
}

async function loadOne(ctx, isServant, race) {
  const loader = isServant ? (ctx.load || {}).carry : (ctx.load || {}).summon;
  try {
    const info = await (loader ? loader(race) : null);
    return info || {};
  } catch (err) {
    // 接口失败是「无法确认」，不是「没有官方关系」：不伪造候选，也不把主人算成有资格
    const detail = (err && err.message) || String(err);
    return isServant
      ? { candidates: [], available: false, reason: "携带接口不可用：" + detail }
      : { contracts: [], summoner_rank: null, error: detail };
  }
}

function ownerRow(ctx, main, info, isServant) {
  const name = (ctx.names || {})[main.r] || main.r;
  if (isServant) {
    const rank = carryOwnerRank(info);
    return { slot: main.p, race: main.r, name, main, info, rank: rank.rank, kinds: rank.kinds,
      available: rank.available, reason: rank.reason, isSummoner: false };
  }
  const rank = summonOwnerRank(info, (ctx.byRace || {})[main.r] || {});
  return { slot: main.p, race: main.r, name, main, info, rank: rank.rank, kinds: [],
    available: true, reason: rank.reason, isSummoner: rank.isSummoner };
}

/** 算一次关联选择器的视图模型；返回 null 表示这次调用已被更新的调用取代（过期结果不得改状态或 DOM）。
 *
 *  过期保护用 state.token（渲染序号）：每次调用先自增，任何一个 await 之后发现序号变了就整体丢弃。
 *  这样接口逆序返回、快速切换入口/主人时，旧结果既不会写回主人/候选，也不会覆盖新界面。 */
export async function buildLinkView(state, ctx) {
  const o = ctx || {};
  const token = ++state.token;
  const names = o.names || {};
  const side = o.side || {};
  const isServant = state.entry === ENTRY_SERVANT;
  const mains = ((side.formation || {}).ps || []).slice().sort((a, b) => a.p - b.p);
  if (!mains.length) {
    return { mainless: true, entry: state.entry, owner: null, owners: [], options: [], optionsNote: "",
      canSet: false, current: null, currentText: "当前：无", empty: [] };
  }
  const rows = [];
  for (const main of mains) {
    const info = await loadOne(o, isServant, main.r);
    if (state.token !== token) return null;             // 过期：不改状态、不画界面
    rows.push(ownerRow(o, main, info, isServant));
  }
  const eligible = rows.filter((t) => t.rank < 2).sort((a, b) => a.rank - b.rank || a.slot - b.slot);
  const owner = resolveOwner(state, eligible);
  state.owner = owner;
  const chosen = rows.find((t) => t.slot === owner) || null;

  let options = [];
  let optionsNote = "";
  if (!eligible.length) {
    if (isServant) {
      const broken = rows.map((t) => (t.available === false ? t.reason : "")).filter(Boolean)[0];
      optionsNote = [broken, NO_CARRY_OWNER_NOTE].filter(Boolean).join("；");
    } else {
      optionsNote = NO_SUMMON_OWNER_NOTE;
    }
  } else if (chosen) {
    // 神使入口：先标出「已是别的主人的神使」的本体（同一只神使不能挂两位主人）
    const resolve = carryResolver(new Map(rows.map((r) => [r.race, r.info])));
    const taken = isServant ? servantsOnOtherOwners(side, owner, names, o.baseOf, resolve) : null;
    options = isServant ? carryOptions(chosen.info, names, taken) : summonOptions(chosen.info, names);
    const raw = isServant ? ((chosen.info.candidates || []).length) : ((chosen.info.contracts || []).length);
    optionsNote = isServant
      ? (chosen.info.available === false ? (chosen.info.reason || "官方携带表不可用")
        : (raw ? "" : (chosen.info.reason || (shortName(chosen.name) + " 没有官方可携带神使、天觉召唤或书灵"))))
      : (chosen.info.error ? ("读取召唤表失败：" + chosen.info.error)
        : (raw ? "" : (chosen.info.reason || (shortName(chosen.name) + " 没有官方召唤关系"))));
  }

  // 候选变化后清掉失效选择：不可用的候选不会被选中，也就不会被提交
  if (!options.some((x) => Number(x.race) === Number(state.race) && x.usable)) state.race = null;

  const cur = chosen ? chosen.main : null;
  const empty = [];
  for (let slot = 0; slot < 9; slot++) if (!occupantsAt(side, slot).length) empty.push(slot);
  // 替换自己的独立关联时，clearLink 会先释放原格；满阵也必须允许复用这个格子。
  if (!isServant && cur && cur.a && Number(cur.ar) !== LINK_KINDS["神使"]
      && !empty.includes(cur.a.p)) empty.push(cur.a.p);
  empty.sort((a, b) => a - b);
  if (isServant) state.target = null;
  else if (state.target != null && empty.indexOf(Number(state.target)) < 0) state.target = null;

  // 当前关联的说明：另一张表用得上时按需补一次（旧的天觉召唤/书灵关联要显示真实名称与种类）
  let carryInfo = isServant ? (chosen && chosen.info) : null;
  let summonInfo = isServant ? null : (chosen && chosen.info);
  if (cur && cur.a) {
    const ar = Number(cur.ar);
    if (isServant && ar !== LINK_KINDS["神使"]) {
      summonInfo = await loadOne(o, false, chosen.race);
      if (state.token !== token) return null;
    }
    if (!isServant && ar === LINK_KINDS["神使"]) {
      carryInfo = await loadOne(o, true, chosen.race);
      if (state.token !== token) return null;
    }
  }
  return {
    mainless: false, entry: state.entry, owner, owners: eligible, rows, chosen, options, optionsNote,
    carryKindOf: isServant ? carryResolver(new Map(rows.map((r) => [r.race, r.info]))) : o.carryKindOf,
    canSet: options.some((x) => x.usable),
    current: cur && cur.a ? { ownerSlot: cur.p, linkSlot: cur.a.p, race: cur.a.r, ar: cur.ar } : null,
    currentText: currentLinkText(cur, { names, carry: carryInfo, summon: summonInfo }),
    empty,
  };
}
