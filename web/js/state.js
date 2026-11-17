// 局面折叠（纯函数，无 DOM）：从输入的开战状态起，按日志事件累加到任意一步。
// 已知近似：状态事件不带层数与剩余时长，状态只记「名称 × 份数」。
const TEAM_OF = (uid) => Number(String(uid).split(":")[0]);

function makeUnit(u) {
  const ini = u.initial || null;
  const maxHp = ini && ini.max_hp != null ? ini.max_hp : (u.max_hp || 0);
  const hp = ini && ini.hp != null ? ini.hp : maxHp;
  return {
    uid: u.uid, team: u.team != null ? u.team : TEAM_OF(u.uid), slot: u.slot != null ? u.slot : null,
    name: u.name || u.uid, race_id: u.race_id, element: u.element !== undefined ? u.element : null,
    relation: u.relation || null, tags: u.tags || [],
    maxHp, hp, shield: ini && ini.shield != null ? ini.shield : 0, vigour: ini && ini.vigour != null ? ini.vigour : 0,
    alive: hp > 0, statuses: {}, counters: {}, companion: false,
  };
}

export function initialState(units) {
  const state = { units: {}, resources: { 0: {}, 1: {} }, unplaced: [] };
  for (const u of units || []) {
    state.units[u.uid] = makeUnit(u);
    if (state.units[u.uid].slot === null) state.unplaced.push(u.uid);
  }
  return state;
}

function unit(state, uid) {
  if (uid === null || uid === undefined) return null;
  if (!state.units[uid]) {
    state.units[uid] = makeUnit({ uid, name: uid });
    state.unplaced.push(uid);
  }
  return state.units[uid];
}

export function applyEvent(state, e) {
  switch (e.type) {
    case "伤害": {
      const t = unit(state, e.target);
      if (!t) break;
      if (e.hp_after != null) t.hp = e.hp_after;
      if (e.shield_damage) t.shield = Math.max(0, t.shield - e.shield_damage);
      break;
    }
    case "回血": { const u = unit(state, e.unit); if (u && e.after != null) u.hp = e.after; break; }
    case "气势": { const u = unit(state, e.unit); if (u && e.after != null) u.vigour = e.after; break; }
    case "灵盾": { const u = unit(state, e.unit); if (u && e.after != null) u.shield = e.after; break; }
    case "同步": {
      const u = unit(state, e.unit);
      if (!u) break;
      if (e.hp != null) u.hp = e.hp;
      if (e.shield != null) u.shield = e.shield;
      if (e.vigour != null) u.vigour = e.vigour;
      if (e.alive != null) u.alive = !!e.alive;
      break;
    }
    case "死亡": { const u = unit(state, e.unit); if (u) u.alive = false; break; }
    case "复生": { const u = unit(state, e.unit); if (u) { u.alive = true; if (e.hp != null) u.hp = e.hp; } break; }
    case "状态": { const u = unit(state, e.unit); if (u) u.statuses[e.name] = (u.statuses[e.name] || 0) + 1; break; }
    case "状态结束": {
      const u = unit(state, e.unit);
      if (u && u.statuses[e.name]) { u.statuses[e.name] -= 1; if (u.statuses[e.name] <= 0) delete u.statuses[e.name]; }
      break;
    }
    case "计数": { const u = unit(state, e.unit); if (u) u.counters[e.name] = e.after; break; }
    case "阵营资源": {
      const team = Number(e.team);
      (state.resources[team] = state.resources[team] || {})[e.resource] = e.after;
      break;
    }
    case "伴生": { const u = unit(state, e.unit); if (u) u.companion = true; break; }
    case "效果": {
      if (e.effect === "属性变化") {
        const u = unit(state, e.unit);
        if (u && e.to !== undefined) u.element = e.to;
      }
      break;
    }
    default: break;
  }
  return state;
}

export function foldState(units, log, uptoIndex) {
  const state = initialState(units);
  const n = Math.min(uptoIndex, (log || []).length - 1);
  for (let i = 0; i <= n; i++) applyEvent(state, log[i]);
  return state;
}

const KIND = { normal: "普攻", ultimate: "超杀" };

export function summarize(e, nameOf) {
  const n = (uid) => nameOf(uid);
  const num = (v) => (v === null || v === undefined ? "—" : Math.round(v).toLocaleString("zh-CN"));
  switch (e.type) {
    case "出手": return "出手 " + n(e.actor) + " " + (KIND[e.kind] || e.kind || "") + "（气势 " + num(e.vigour) + "）" + (e.extra ? " 额外：" + e.extra : "");
    case "伤害": return "伤害 " + n(e.actor) + " → " + n(e.target) + " 实际 " + num(e.value) + " 预测 " + num(e.predicted) +
      (e.critical ? " 暴击" : "") + (e.block ? " 格挡" : "");
    case "状态": return "状态 + [" + e.name + "] " + n(e.unit) + (e.outcome === "stacked" ? "（叠加）" : "");
    case "状态结束": return "状态 − [" + e.name + "] " + n(e.unit);
    case "气势": return "气势 " + n(e.unit) + " " + num(e.before) + "→" + num(e.after);
    case "回血": return "回血 " + n(e.unit) + " " + num(e.before) + "→" + num(e.after);
    case "灵盾": return "灵盾 " + n(e.unit) + " +" + num(e.value) + " = " + num(e.after);
    case "死亡": return "死亡 " + n(e.unit) + (e.by ? "（" + n(e.by) + "）" : "");
    case "复生": return "复生 " + n(e.unit) + " 生命 " + num(e.hp);
    case "同步": return "同步 " + n(e.unit) + " 生命 " + num(e.hp) + " 灵盾 " + num(e.shield) + " 气势 " + num(e.vigour);
    case "计数": return "计数 " + n(e.unit) + " " + e.name + " " + num(e.before) + "→" + num(e.after);
    case "阵营资源": return "阵营 " + e.team + " " + e.resource + " " + num(e.before) + "→" + num(e.after);
    case "通灵": return "通灵 " + n(e.unit) + " 消耗 " + num(e.consumed) + "（第 " + e.nth + " 次）";
    case "不支持": return "不支持：" + e.message;
    default: {
      const rest = Object.entries(e).filter(([k]) => !["type", "seq", "round", "turn", "record", "source"].includes(k))
        .map(([k, v]) => k + "=" + (typeof v === "object" ? JSON.stringify(v) : v)).join(" ");
      return e.type + " " + rest;
    }
  }
}
