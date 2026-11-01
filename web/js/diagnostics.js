// 协议诊断（第 4 点 D）：ses 解释、状态显示串、身份变化 before/after。
// 全部是战报观察：独立于引擎预测，不进 log（九宫格/foldState 不会把它当成预测状态），也不计入任何一致率。
// buildDiagnostics 是纯函数（只读传入的 replay JSON）；renderDiagnostics 只建 DOM，未知字符串一律当文本。
import { el, fill, shortName } from "./util.js";

export const OBSERVATION_LABEL = "战报观察，不计入预测一致率";
export const DIMENSION_NOTE = "isse（真正受击）、ishit（命中）、isIm（免疫）、ses（执行返回码）是不同维度，" +
  "不合成「攻击成功/必定失败」";

export const CHANGE_KIND_NAMES = {
  transform: "变身",
  value_update: "数值更新",
  summon: "召唤登场",
  buff_state_change: "状态变化",
  self_replication: "分身登场",
  transform_attr: "属性变化",
  buff_adding: "状态添加",
  buff_layers_change: "层数变化",
};

// 身份台账里展示的字段（与后端 before/after 的键名一致）
const IDENTITY_FIELDS = [
  ["race_id", "raceId"], ["face_id", "faceId"], ["normal_skill_id", "普攻技能号"],
  ["effective_super_skill_id", "有效超杀技能号"], ["race_type_ids", "属性组"],
  ["trans_from_race_id", "初次变身种族"]
];

// 任何值转成显示用文本：未知字符串照原样返回（绝不当 HTML），对象退化成 JSON 文本
export function text(value) {
  if (value === null || value === undefined) return "—";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try { return JSON.stringify(value); } catch (e) { return String(value); }
}

function listText(values) {
  return Array.isArray(values) && values.length ? values.map(text).join("、") : "—";
}

function explainSes(ses) {
  if (!ses || typeof ses !== "object") return "没有 ses 解释（只保留原码）";
  if (ses.known) {
    return text(ses.name) + "（type=" + text(ses.type) + " " + (ses.type_name || "类型未登记") +
      "；effect_id=" + text(ses.effect_id) + "）";
  }
  return ses.source || "只保留原码，不猜含义";
}

function displayText(item, group) {
  const raw = text(item.raw);
  const first = raw === "—" ? "—" : raw.split("_")[0];
  const type = item.display_type_known
    ? (item.display_type_name || "显示类型未解析")
    : "未知显示类型：" + first;
  const parts = [raw + " → " + type, "buffId=" + text(item.buff_id), "其余段 " + listText(item.rest)];
  const uid = item.target_uid || (group && group.target_uid);
  parts.push("目标 " + (uid ? text(uid) : "UID 缺失"));
  return parts.join("；");
}

function formatIdentityValue(key, val, names) {
  if (val === null || val === undefined) return "—";
  const rNames = (names && names.race_names) || {};
  const sNames = (names && names.skill_names) || {};
  if (key === "race_id" || key === "trans_from_race_id") {
    const name = rNames[String(val)];
    return name ? `${name}（${val}）` : text(val);
  }
  if (key === "normal_skill_id" || key === "effective_super_skill_id") {
    const name = sNames[String(val)];
    return name ? `${name}（${val}）` : text(val);
  }
  return text(val);
}

function blocksText(block, names) {
  if (!block || typeof block !== "object") return "—";
  const knownKeys = new Set(IDENTITY_FIELDS.map(([k]) => k));
  const parts = IDENTITY_FIELDS.filter(([key]) => key in block).map(([key, label]) =>
    label + "=" + formatIdentityValue(key, block[key], names));
  for (const [k, v] of Object.entries(block)) {
    if (!knownKeys.has(k)) {
      parts.push(k + "=" + text(v));
    }
  }
  return parts.length ? parts.join("，") : "—";
}

function identityText(event, names) {
  const side = unitSide(event.unit, names);
  const unitStr = event.unit ? (side ? side + " " : "") + text(event.unit) : "单位未定位";
  const who = [event.role || "角色未确认", unitStr].join("　");
  const timing = "时机 " + (event.timing_name || "未确认") + "（" + (event.timing_confirmed ? "已确认" : "未确认") + "）";
  const parts = [who, timing, "before " + blocksText(event.before, names) + " → after " + blocksText(event.after, names)];
  if (event.engine_morph) parts.push("引擎已有变身事件（观察，不驱动引擎）");
  if (event.unit_note) parts.push(event.unit_note);
  if (event.subject_note) parts.push(event.subject_note);
  if (event.timing_note) parts.push(event.timing_note);
  return parts.join("；");
}

function dimensionsText(dimensions) {
  const targets = Array.isArray(dimensions.targets) ? dimensions.targets : [];
  const shown = targets.slice(0, 3).map((t) => text(t.uid) + "（isse=" + text(t.isse) + "，ishit=" + text(t.ishit) +
    "，isIm=" + text(t.isIm) + "）");
  return "ses=" + text(dimensions.ses) + (shown.length ? "；目标 " + shown.join("　") : "") +
    (targets.length > 3 ? "　等 " + targets.length + " 个目标" : "") + "；" + (dimensions.note || DIMENSION_NOTE);
}

// 判定维度汇总：只算精灵目标（官方 trl[]），玩家层（prl[]）单列——两套数组不同语义
// （I:battle/data/RoundResult.as:76-86 / SkillResult.as:38：玩家层没有受击/命中/免疫语义）
export function dimensionsSummaryText(ds) {
  if (!ds || typeof ds !== "object") return "";
  const c = ds.counts || {};
  const total = typeof ds.total === "number" ? ds.total : 0;
  let dimText = "作用对象 " + total + " 位（精灵）：受击 " + ((c.isse && c.isse.true) || 0) + "/" + total +
    "，命中 " + ((c.ishit && c.ishit.true) || 0) + "/" + total +
    "，免疫 " + ((c.isIm && c.isIm.true) || 0) + "/" + total;
  const repTotal = typeof ds.representer_total === "number" ? ds.representer_total : null;
  if (repTotal === null) {
    // 旧 replay.json 没有 representer_total：那时玩家层目标算进了分母
    dimText += "；玩家层未单列（旧数据：可能计入分母）";
  } else if (repTotal > 0) {
    dimText += "；玩家层 " + repTotal + " 位（另一套数组，不计入受击/命中/免疫）";
  }
  return dimText;
}

// 出手队列性质：fbs 缺省 = 额外出手（官方 RoundResult.as:44,120-123：默认 false，写了才覆盖）
export function queueText(rec) {
  if (!rec || (rec.regular !== true && rec.regular !== false)) {
    return "未记录队列性质（代表事件或旧数据）";
  }
  if (rec.regular === true) return "常规队列（fbs=true）";
  if (rec.fbsPresent === true) return "额外出手（fbs=" + text(rec.fbsRaw) + "）";
  if (rec.fbsPresent === false) return "额外出手（官方 fbs 缺省 = 额外）";
  return "额外出手（fbs 标记未记录）";
}

// 先手方观察（A3）：sp 只是观察字段，不是判定——语义待证（U13）
export function firstSideText(obs) {
  if (!obs || typeof obs !== "object") return "";
  const totals = obs.totals && typeof obs.totals === "object" ? obs.totals : {};
  const keys = Object.keys(totals).sort();
  const missing = Array.isArray(obs.missing) ? obs.missing : [];
  const comparable = typeof obs.comparable === "number" ? obs.comparable : 0;
  // 完全没有可观察的数据（旧战报、没有玩家层 sp）时不刷行
  if (!keys.length && !missing.length && !comparable) return "";
  const totalText = keys.map((k) => "队伍 " + k + " sp " + text(totals[k]))
    .concat(missing.map((t) => "队伍 " + t + " sp 缺值")).join("、");
  let head;
  if (obs.tie) {
    head = "sp 平手";
  } else if (obs.top === null || obs.top === undefined) {
    head = (keys.length || missing.length) ? "sp 缺值，不给顶队" : "战报没有玩家层 sp";
  } else {
    head = "sp 顶队 队伍 " + obs.top;
  }
  const parts = [head + (totalText ? "（" + totalText + "）" : "")];
  if (typeof obs.comparable === "number") {
    parts.push("与战报首手方一致 " + text(obs.consistent) + "/" + obs.comparable + " 个大回合");
  }
  parts.push("sp 与先手高度相关、语义待证（U13）：只作观察，不改先手判定");
  return parts.join("；");
}

// 协议字段口径块（A4）：只说明不改变行为，把死字段/同名不同义/缺省方向写进产物
export function protocolFieldsText(fields) {
  const list = (Array.isArray(fields) ? fields : []).filter((f) => f && typeof f === "object");
  if (!list.length) return "";
  const names = list.map((f) => (f.name || f.key || "字段") + "（" + (f.status || "未标注") + "）");
  const ashp = list.find((f) => f.key === "ashp");
  const ashpPart = ashp && typeof ashp.count === "number"
    ? "；本场 ashp " + ashp.count + " 项、非 0 " + text(ashp.nonzero) + " 项" : "";
  return names.join("、") + ashpPart;
}

export function formatBufferName(buffId, names) {
  if (buffId === null || buffId === undefined) return "未知状态";
  const bNames = (names && names.buffer_names) || {};
  const info = bNames[String(buffId)];
  if (!info) return "状态 " + buffId;
  if (info.hidden && !info.name) return "隐藏状态（官方无名称）";
  return info.name || ("状态 " + buffId);
}

// 队伍号 → 「左阵（队伍 0）」：试用回放按 team_sides（随「交换左右」）标左右阵；没有对应信息时照写「队伍 N」
export function teamLabel(team, names) {
  const sides = names && names.team_sides;
  const side = sides && team !== null && team !== undefined ? sides[String(team)] : null;
  return side ? side + "（队伍 " + team + "）" : "队伍 " + team;
}

// 后端主体文字里开头的「队伍 N」（玩家层、来源队伍）换成 teamLabel
export function relabelTeams(value, names) {
  if (typeof value !== "string") return value;
  const m = /^队伍 (-?\d+)(.*)$/.exec(value);
  return m ? teamLabel(m[1], names) + m[2] : value;
}

// 单位 uid（形如 "0:1"）所在阵营："左阵" / "右阵"，无 team_sides 或不匹配时返回 null
export function unitSide(uid, names) {
  if (typeof uid !== "string") return null;
  const m = /^(-?\d+):/.exec(uid);
  if (!m) return null;
  const sides = names && names.team_sides;
  if (!sides || typeof sides !== "object") return null;
  const side = sides[m[1]];
  return side || null;
}

// 单位显示名：有 unitSide 时返回 `右阵「名字」`，没有时返回 `「名字」`
export function unitLabel(uid, names, nameOf) {
  const name = nameOf ? nameOf(uid) : ((names && names.unit_names && names.unit_names[uid]) || uid);
  const side = unitSide(uid, names);
  return side ? side + "「" + name + "」" : "「" + name + "」";
}

export function canInferGiver(rec, ev) {
  return !!(rec && rec.kind === "skill" && rec.unit && ev && ev.type === "状态出现" && ev.subject && ev.subject !== rec.unit);
}

export function changesetLines(rec, names, nameOf) {
  const bNames = (names && names.buffer_names) || {};
  const targetPrefix = (subj) => {
    if (!subj) return "「未确认」";
    if (typeof subj === "string" && subj.startsWith("队伍 ")) {
      return relabelTeams(subj, names) + " ";
    }
    return unitLabel(subj, names, nameOf);
  };
  const getBufInfo = (bid) => bNames[String(bid)] || null;
  const getBufName = (bid) => {
    if (bid === null || bid === undefined) return "未知状态";
    const info = getBufInfo(bid);
    if (!info) return "状态 " + bid;
    if (info.hidden && !info.name) return "隐藏状态（官方无名称）";
    return info.name || ("状态 " + bid);
  };
  const getFlags = (bid) => {
    const info = getBufInfo(bid);
    if (!info) return { effect: false, hidden: false };
    const effectStr = info.effect != null ? String(info.effect).trim() : "";
    const effect = effectStr !== "" && effectStr.includes("特效");
    const hidden = !!info.hidden;
    return { effect, hidden };
  };

  const lines = [];

  const formatEvent = (ev, phase, csNum) => {
    let actionText = "";
    let { effect, hidden } = getFlags(ev.buff_id);
    let inferred = false;
    if (ev.type === "状态出现" || ev.type === "状态清除") {
      const verb = ev.type === "状态出现" ? "出现" : "清除";
      let giverPrefix = "";
      if (canInferGiver(rec, ev)) {
        giverPrefix = "[推断] " + unitLabel(rec.unit, names, nameOf) + " → ";
        inferred = true;
      }
      actionText = giverPrefix + targetPrefix(ev.subject) + verb + "状态「" + getBufName(ev.buff_id) + "」";
    } else if (typeof ev.type === "string" && ev.type.startsWith("未知显示类型")) {
      actionText = targetPrefix(ev.subject) + ev.type + (ev.buff_id ? "（状态 " + ev.buff_id + "）" : "");
    } else if (ev.t === 4 || (ev.type === "变化记录" && ev.kind === "buff_state_change" && ev.t === 4)) {
      const bufName = getBufName(ev.buff_id);
      // 玩家层主体后不留空格：「右阵（队伍 1） 玩家层「X」」
      const subj = targetPrefix(ev.subject).replace(/\s+$/, "");
      if (ev.consumed) {
        actionText = subj + "「" + bufName + "」消耗 " + (ev.old != null ? ev.old : 0) + " → " + (ev.new != null ? ev.new : 0);
      } else {
        const delta = ev.delta != null ? ev.delta : 0;
        const dStr = delta > 0 ? "+" + delta : (delta < 0 ? "−" + Math.abs(delta) : "0");
        const maxStr = ev.max != null ? "，显示上限 " + ev.max : "";
        actionText = subj + "「" + bufName + "」" + (ev.old != null ? ev.old : 0) + " → " + (ev.new != null ? ev.new : 0) +
          "（" + dStr + maxStr + "）";
        if (ev.capped) {
          actionText += "（显示被上限截断，真实值见下一条）";
        }
      }
    } else if (ev.type === "变化记录") {
      const kindName = CHANGE_KIND_NAMES[ev.kind];
      const kStr = kindName ? kindName + "（变化记录 t=" + ev.t + "）" : "变化记录 t=" + ev.t;
      actionText = targetPrefix(ev.subject) + kStr;
    } else if (["生命", "气势", "灵盾"].includes(ev.type) || ev.value !== null) {
      const valNum = Number(ev.value);
      const valStr = isNaN(valNum)
        ? String(ev.value)
        : (valNum > 0 ? "+" + valNum : (valNum < 0 ? "−" + Math.abs(valNum) : "+0"));
      let srcStr = "";
      if (ev.buff_id !== null && ev.buff_id !== undefined && Number(ev.buff_id) !== -1) {
        srcStr = "（来源状态「" + getBufName(ev.buff_id) + "」）";
      }
      actionText = targetPrefix(ev.subject) + ev.type + " " + valStr + srcStr;
    } else {
      actionText = targetPrefix(ev.subject) + (ev.type || "效果");
    }
    const header = csNum !== null && csNum !== undefined
      ? "批次 " + csNum + " · " + phase
      : "无批次 · " + phase;
    return {
      phase,
      changeset: csNum,
      text: header + "  " + actionText,
      inferred,
      effect,
      hidden,
      raw: ev.raw,
      path: ev.path,
    };
  };

  if (Array.isArray(rec.changesets) && rec.changesets.length > 0) {
    for (const cs of rec.changesets) {
      const phase = cs.phase || "结算后";
      const csNum = cs.changeset;
      for (const ev of cs.events || []) {
        lines.push(formatEvent(ev, phase, csNum));
      }
    }
    for (const ev of rec.unbatched || []) {
      lines.push(formatEvent(ev, "阶段未知", null));
    }
  } else {
    // 旧版 fallback：从 displayBuffs / display_buffs 取原串第 3 段排序
    const buffs = rec.displayBuffs || rec.display_buffs;
    if (Array.isArray(buffs) && buffs.length > 0) {
      const oldItems = [];
      for (const group of buffs) {
        const phase = group.phase || "结算后";
        for (const it of group.items || []) {
          const raw = String(it.raw || "");
          const parts = raw.split("_");
          const csNum = parts.length >= 3 && !isNaN(parseInt(parts[2], 10)) ? parseInt(parts[2], 10) : 9999;
          const verb = it.display_type === 1 ? "出现" : (it.display_type === 0 ? "清除" : ("未知显示类型 " + it.display_type));
          const { effect, hidden } = getFlags(it.buff_id);
          const subj = it.target_uid || group.target_uid || "目标未确认";
          const action = (it.display_type === 1 || it.display_type === 0)
            ? verb + "状态「" + getBufName(it.buff_id) + "」"
            : verb + (it.buff_id ? "（状态 " + it.buff_id + "）" : "");
          const text = "批次 " + (csNum === 9999 ? "无批次" : csNum) + " · " + phase + "  " +
            targetPrefix(subj) + action;
          oldItems.push({
            phase, changeset: csNum,
            text, effect, hidden,
            raw: it.raw, path: it.path,
          });
        }
      }
      oldItems.sort((a, b) => a.changeset - b.changeset);
      lines.push(...oldItems);
    }
  }

  return lines;
}

export function attackLines(rec, names, nameOf, perspectiveUnit = null) {
  if (!rec || !rec.attack || typeof rec.attack !== "object") return [];
  const att = rec.attack;
  const lines = [];

  const actor = att.actor;
  const targets = Array.isArray(att.targets) ? att.targets : [];

  const fmtDmg = (s, isSingleSeg = false) => {
    const parts = [];
    if (s.shield !== null && s.shield !== undefined && s.shield !== 0) {
      parts.push("灵盾吸收 " + Math.abs(s.shield));
    }
    if (s.hp !== null && s.hp !== undefined) {
      if (s.hp === 0) {
        if (isSingleSeg || parts.length === 0) {
          parts.push("生命不变");
        }
      } else if (s.hp < 0) {
        parts.push("生命 −" + Math.abs(s.hp));
      } else {
        parts.push("生命 +" + s.hp);
      }
    }
    if (s.vigour !== null && s.vigour !== undefined) {
      parts.push("气势 " + (s.vigour < 0 ? "−" + Math.abs(s.vigour) : (s.vigour > 0 ? "+" + s.vigour : "0")));
    }
    if (parts.length === 0) return "生命不变";
    return isSingleSeg && parts.length > 1 ? parts.join("，") : parts.join("、");
  };

  const fmtTotal = (t) => {
    const parts = [];
    if (t.total_hp !== 0 && t.total_hp !== null && t.total_hp !== undefined) {
      parts.push("生命 " + (t.total_hp < 0 ? "−" + Math.abs(t.total_hp) : "+" + t.total_hp));
    }
    if (t.total_shield !== 0 && t.total_shield !== null && t.total_shield !== undefined) {
      parts.push("灵盾吸收 " + Math.abs(t.total_shield));
    }
    if (parts.length === 0) parts.push("生命不变");
    return parts.join("、");
  };

  // If perspectiveUnit is set and is one of the targets (and not actor):
  if (perspectiveUnit && targets.some((t) => t.uid === perspectiveUnit) && actor !== perspectiveUnit) {
    const myTgt = targets.find((t) => t.uid === perspectiveUnit);
    const attackerLabel = actor ? unitLabel(actor, names, nameOf) : (teamLabel(rec.team, names) + "代表事件");
    const segCount = (myTgt.segments || []).length || 1;
    if (myTgt.dodge) {
      lines.push({
        text: "  受到 " + attackerLabel + "攻击：闪避，未造成伤害" + (myTgt.final_hp != null ? "；结算后生命 " + myTgt.final_hp : ""),
        kind: "target",
        path: myTgt.path,
      });
    } else {
      const dmgStr = fmtTotal(myTgt);
      lines.push({
        text: "  受到 " + attackerLabel + "攻击 " + segCount + " 段：" + dmgStr + (myTgt.final_hp != null ? "；结算后生命 " + myTgt.final_hp : ""),
        kind: "target",
        path: myTgt.path,
      });
    }
    return lines;
  }

  // 1. Header line
  let headText = "";
  if (rec.kind === "representer_event" || !actor) {
    headText = "效果：" + teamLabel(rec.team, names) + "代表事件 → " + targets.length + " 位目标";
  } else {
    headText = "攻击：" + unitLabel(actor, names, nameOf) + " → " + targets.length + " 位目标";
  }
  const extras = [];
  if (Array.isArray(att.actor_vigour) && att.actor_vigour.length > 0) {
    const vStrs = att.actor_vigour.map((v) => (v < 0 ? "−" + Math.abs(v) : (v > 0 ? "+" + v : "0")));
    extras.push("自身气势 " + vStrs.join("、"));
  }
  if (att.actor_final && typeof att.actor_final === "object") {
    const finParts = [];
    if (att.actor_final.hp !== null && att.actor_final.hp !== undefined) {
      finParts.push("生命 " + att.actor_final.hp);
    }
    if (att.actor_final.vigour !== null && att.actor_final.vigour !== undefined) {
      finParts.push("气势 " + att.actor_final.vigour);
    }
    if (finParts.length > 0) {
      extras.push("结算后" + finParts.join("、"));
    }
  }
  if (extras.length > 0) {
    headText += "；" + extras.join("，");
  }
  lines.push({ text: headText, kind: "attack", path: rec.path, raw: att });

  // 2. Targets
  for (const t of targets) {
    let tName = "";
    if (typeof t.uid === "string" && t.uid.startsWith("队伍 ")) {
      tName = relabelTeams(t.uid, names);
    } else {
      tName = unitLabel(t.uid, names, nameOf);
    }

    const flags = t.flags || {};
    const tags = [];
    if (flags.critical) tags.push("〔暴击〕");
    if (flags.block) tags.push("〔格挡〕");
    if (flags.immunity) tags.push("〔免疫〕");
    if (t.dodge) tags.push("〔闪避〕");
    if (flags.counter) tags.push("〔反击〕");
    if (t.killed) tags.push("〔击杀〕");
    const tagStr = tags.join("");

    const segments = Array.isArray(t.segments) ? t.segments : [];
    if (t.dodge) {
      let dLine = "  → " + tName + tagStr + "：闪避，未造成伤害";
      if (t.final_hp !== null && t.final_hp !== undefined) {
        dLine += "；结算后生命 " + t.final_hp;
      }
      lines.push({ text: dLine, kind: "target", path: t.path, raw: t });
    } else if (segments.length === 1) {
      const segText = fmtDmg(segments[0], true);
      let sLine = "  → " + tName + tagStr + "受到 1 段攻击：" + segText;
      if (t.final_hp !== null && t.final_hp !== undefined) {
        sLine += "；结算后生命 " + t.final_hp;
      }
      lines.push({ text: sLine, kind: "target", path: t.path, raw: t });
    } else if (segments.length > 1) {
      lines.push({
        text: "  → " + tName + tagStr + "受到 " + segments.length + " 段攻击：",
        kind: "target",
        path: t.path,
        raw: t,
      });
      segments.forEach((s, idx) => {
        lines.push({
          text: "      第 " + (idx + 1) + " 段 " + fmtDmg(s, false),
          kind: "seg",
          path: t.path,
        });
      });
      let totLine = "      合计 " + fmtTotal(t);
      if (t.final_hp !== null && t.final_hp !== undefined) {
        totLine += "；结算后生命 " + t.final_hp;
      }
      lines.push({ text: totLine, kind: "seg", path: t.path });
    } else {
      let sLine = "  → " + tName + tagStr;
      if (t.final_hp !== null && t.final_hp !== undefined) {
        sLine += "：结算后生命 " + t.final_hp;
      }
      lines.push({ text: sLine, kind: "target", path: t.path, raw: t });
    }

    if (Array.isArray(t.counter) && t.counter.length > 0) {
      const attackerLabel = actor ? unitLabel(actor, names, nameOf) : "攻击者";
      const cDmg = t.counter.map((cs) => fmtDmg(cs, false)).join("、");
      lines.push({
        text: "    ← 反击 " + attackerLabel + "：" + cDmg,
        kind: "counter",
        path: t.path,
      });
    }
  }

  // 3. Bystanders
  if (att.bystanders > 0) {
    lines.push({
      text: "  （另有 " + att.bystanders + " 位未受击，只有状态或数值变化）",
      kind: "bystander",
    });
  }

  return lines;
}

export function statusSummaryLines(rec, names, nameOf, hideEffects = false) {
  if (!rec) return [];
  const bNames = (names && names.buffer_names) || {};
  const getBufInfo = (bid) => bNames[String(bid)] || null;
  const getBufName = (bid) => {
    if (bid === null || bid === undefined) return "未知状态";
    const info = getBufInfo(bid);
    if (!info) return "状态 " + bid;
    if (info.hidden && !info.name) return "隐藏状态（官方无名称）";
    return info.name || ("状态 " + bid);
  };
  const getFlags = (bid) => {
    const info = getBufInfo(bid);
    if (!info) return { effect: false, hidden: false };
    const effectStr = info.effect != null ? String(info.effect).trim() : "";
    const effect = effectStr !== "" && effectStr.includes("特效");
    const hidden = !!info.hidden;
    return { effect, hidden };
  };
  const targetPrefix = (subj) => {
    if (!subj) return "「未确认」";
    if (typeof subj === "string" && subj.startsWith("队伍 ")) {
      return relabelTeams(subj, names) + " ";
    }
    return unitLabel(subj, names, nameOf);
  };

  const allEvents = [];
  for (const cs of rec.changesets || []) {
    for (const ev of cs.events || []) allEvents.push(ev);
  }
  for (const ev of rec.unbatched || []) allEvents.push(ev);

  const isStatusEvent = (ev) => {
    return ev.type === "状态出现" || ev.type === "状态清除" ||
      ["生命", "气势", "灵盾"].includes(ev.type) ||
      (ev.value !== null && ev.buff_id !== null && Number(ev.buff_id) !== -1);
  };

  const statusEvents = allEvents.filter(isStatusEvent);
  if (statusEvents.length === 0) return [];

  let visibleEvents = statusEvents;
  let hiddenCount = 0;
  if (hideEffects) {
    visibleEvents = statusEvents.filter((ev) => {
      const { effect, hidden } = getFlags(ev.buff_id);
      if (effect || hidden) {
        hiddenCount++;
        return false;
      }
      return true;
    });
    if (visibleEvents.length === 0 && hiddenCount > 0) {
      return [{ text: "状态：只有特效变化（已隐藏 " + hiddenCount + " 项）", kind: "empty" }];
    }
  }
  if (visibleEvents.length === 0) return [];

  const gains = visibleEvents.filter((ev) => ev.type === "状态出现");
  const clears = visibleEvents.filter((ev) => ev.type === "状态清除");
  const values = visibleEvents.filter((ev) =>
    ["生命", "气势", "灵盾"].includes(ev.type) || (ev.value !== null && ev.buff_id !== null && Number(ev.buff_id) !== -1));

  const lines = [];

  // 1. 获得
  if (gains.length > 0) {
    const bySubj = new Map();
    for (const ev of gains) {
      const key = ev.subject || "";
      if (!bySubj.has(key)) bySubj.set(key, []);
      bySubj.get(key).push(ev);
    }
    const subjStrs = [];
    const domEntries = [];
    for (const [subj, evList] of bySubj.entries()) {
      let subjPrefix = targetPrefix(subj);
      const inferred = canInferGiver(rec, { type: "状态出现", subject: subj });
      if (inferred) {
        subjPrefix = "[推断] " + unitLabel(rec.unit, names, nameOf) + " → " + subjPrefix;
      }
      const bStrs = evList.map((ev) => {
        const { effect } = getFlags(ev.buff_id);
        return "「" + getBufName(ev.buff_id) + "」" + (effect ? "〔特效〕" : "");
      });
      subjStrs.push(subjPrefix + bStrs.join("、"));
      domEntries.push({
        inferred,
        giver: inferred ? unitLabel(rec.unit, names, nameOf) : null,
        target: targetPrefix(subj),
        buffs: evList.map((ev) => ({
          name: getBufName(ev.buff_id),
          buff_id: ev.buff_id,
          effect: getFlags(ev.buff_id).effect,
          info: getBufInfo(ev.buff_id),
        })),
      });
    }
    const prefix = lines.length === 0 ? "状态：获得 —— " : "      获得 —— ";
    lines.push({ text: prefix + subjStrs.join("；"), kind: "gain", entries: domEntries });
  }

  // 2. 清除
  if (clears.length > 0) {
    const bySubj = new Map();
    for (const ev of clears) {
      const key = ev.subject || "";
      if (!bySubj.has(key)) bySubj.set(key, []);
      bySubj.get(key).push(ev);
    }
    const subjStrs = [];
    const domEntries = [];
    for (const [subj, evList] of bySubj.entries()) {
      const subjPrefix = targetPrefix(subj);
      const bStrs = evList.map((ev) => "「" + getBufName(ev.buff_id) + "」");
      subjStrs.push(subjPrefix + bStrs.join("、"));
      domEntries.push({
        target: subjPrefix,
        buffs: evList.map((ev) => ({
          name: getBufName(ev.buff_id),
          buff_id: ev.buff_id,
          info: getBufInfo(ev.buff_id),
        })),
      });
    }
    const prefix = lines.length === 0 ? "状态：清除 —— " : "      清除 —— ";
    lines.push({ text: prefix + subjStrs.join("；"), kind: "clear", entries: domEntries });
  }

  // 3. 数值
  if (values.length > 0) {
    const vStrs = values.map((ev) => {
      const valNum = Number(ev.value);
      const valStr = isNaN(valNum)
        ? String(ev.value)
        : (valNum > 0 ? "+" + valNum : (valNum < 0 ? "−" + Math.abs(valNum) : "+0"));
      const srcStr = (ev.buff_id != null && Number(ev.buff_id) !== -1)
        ? "（来源状态「" + getBufName(ev.buff_id) + "」）" : "";
      return targetPrefix(ev.subject) + ev.type + " " + valStr + srcStr;
    });
    const domEntries = values.map((ev) => {
      const valNum = Number(ev.value);
      const valStr = isNaN(valNum)
        ? String(ev.value)
        : (valNum > 0 ? "+" + valNum : (valNum < 0 ? "−" + Math.abs(valNum) : "+0"));
      return {
        target: targetPrefix(ev.subject),
        type: ev.type,
        value: valStr,
        buff_id: ev.buff_id,
        buff_name: (ev.buff_id != null && Number(ev.buff_id) !== -1) ? getBufName(ev.buff_id) : null,
        info: (ev.buff_id != null && Number(ev.buff_id) !== -1) ? getBufInfo(ev.buff_id) : null,
      };
    });
    const prefix = lines.length === 0 ? "状态：数值 —— " : "      数值 —— ";
    lines.push({ text: prefix + vStrs.join("；"), kind: "value", entries: domEntries });
  }

  return lines;
}

// 离群目标逐维度写明取值（未观察 = 战报没有该字段），不合成「攻击成功/失败」
function outlierText(o) {
  const v = (value, yes, no) => (value === true ? yes : (value === false ? no : null));
  const parts = [v(o.isse, "受击", "未受击"), v(o.ishit, "命中", "未命中"), v(o.isIm, "免疫", "未免疫")]
    .filter((x) => x !== null);
  return parts.length ? parts.join("、") : "三项都未观察";
}

export function normalizeRecord(entry, names) {
  const ses = entry.skill_execute && typeof entry.skill_execute === "object" ? entry.skill_execute : null;
  const displayBuffs = Array.isArray(entry.display_buffs) ? entry.display_buffs.filter((g) => g && typeof g === "object") : [];
  const identityChanges = Array.isArray(entry.identity_changes)
    ? entry.identity_changes.filter((e) => e && typeof e === "object") : [];
  const dimensions = entry.dimensions && typeof entry.dimensions === "object" ? entry.dimensions : null;
  const dimensionsSummary = entry.dimensions_summary && typeof entry.dimensions_summary === "object" ? entry.dimensions_summary : null;
  const changesets = Array.isArray(entry.changesets) ? entry.changesets : [];
  const unbatched = Array.isArray(entry.unbatched) ? entry.unbatched : [];

  const items = [];
  if (ses) items.push({ label: "ses 原值 " + text(entry.execute_code), value: explainSes(ses) });

  if (dimensionsSummary) {
    const ds = dimensionsSummary;
    let dimText = dimensionsSummaryText(ds);
    if (Array.isArray(ds.outliers) && ds.outliers.length > 0) {
      const outStrs = ds.outliers.map((o) => {
        const side = unitSide(o.uid, names);
        // 有阵营时按单位名显示（名字取重放数据的 units，缺失时退回 uid）
        const unitNames = (names && names.unit_names) || {};
        const target = side ? unitLabel(o.uid, names, (uid) => unitNames[uid] || uid)
          : text(relabelTeams(o.uid, names));
        return target + "（" + outlierText(o) + "）";
      });
      dimText += "；离群：" + outStrs.join("、") + (ds.outliers_more ? " 等 " + ds.outliers_more + " 位" : "");
    }
    items.push({ label: "判定维度汇总", value: dimText });
  } else {
    const hasDimensions = dimensions && (dimensions.ses !== null && dimensions.ses !== undefined ||
      (Array.isArray(dimensions.targets) ? dimensions.targets : []).some((target) => target &&
        ["isse", "ishit", "isIm"].some((key) => target[key] !== null && target[key] !== undefined)));
    if (hasDimensions) items.push({ label: "判定维度", value: dimensionsText(dimensions) });
  }

  for (const event of identityChanges) {
    items.push({ label: "身份变化 " + text(event.path), value: identityText(event, names) });
  }

  const attack = entry.attack && typeof entry.attack === "object" ? entry.attack : null;
  const locateHint = typeof entry.locate_hint === "string" ? entry.locate_hint : null;

  return {
    record: entry.record === undefined ? null : entry.record,
    path: typeof entry.path === "string" ? entry.path : "",
    unit: entry.unit ? String(entry.unit) : null,
    team: entry.team !== undefined ? entry.team : null,
    executeBufferId: entry.execute_buffer_id !== undefined ? entry.execute_buffer_id : null,
    kind: typeof entry.kind === "string" ? entry.kind : "",
    skillId: entry.skill_id === undefined ? null : entry.skill_id,
    executeCode: entry.execute_code === undefined ? null : entry.execute_code,
    // 完整回合划分（批 4 追加：只读展示用，旧数据缺失时为 null）
    round: entry.round === undefined ? null : entry.round,
    playerRound: entry.player_round === undefined ? null : entry.player_round,
    regular: entry.regular === undefined ? null : entry.regular,
    // A5：fbs 官方标记（缺省 = 额外出手）与未识别 orrt 的原值，只作展示
    fbsPresent: entry.fbs_present === undefined ? null : entry.fbs_present,
    fbsRaw: entry.fbs_raw === undefined ? null : entry.fbs_raw,
    orrtRaw: entry.orrt_raw === undefined ? null : entry.orrt_raw,
    attack,
    locateHint,
    ses, displayBuffs, identityChanges, dimensions, dimensionsSummary, changesets, unbatched,
    names: names || {},
    items,
    hasItems: items.length > 0 || changesets.length > 0 || unbatched.length > 0 || displayBuffs.length > 0 || attack !== null,
  };
}

// 单条记录的表头文字（flat 组标题与步骤小标题都用它）
export function recordHeadTitle(rec, names, nameOf) {
  const pick = nameOf || ((uid) => ((names && names.unit_names && names.unit_names[uid]) || uid));
  let headTitle = "#" + text(rec.record) + "　";
  const isRep = rec.kind === "representer_event" || (!rec.unit && rec.team !== null && rec.team !== undefined) || rec.unit === (rec.team + ":None");
  if (isRep) {
    const epbiName = formatBufferName(rec.executeBufferId, names);
    headTitle += teamLabel(text(rec.team), names) + " · 代表事件「" + epbiName + "」（" + text(rec.executeBufferId) + "）";
  } else {
    const side = unitSide(rec.unit, names);
    const uName = text(pick(rec.unit));
    headTitle += side ? side + "「" + uName + "」" : uName;
    if (rec.skillId !== null && rec.skillId !== undefined) {
      const sName = ((names && names.skill_names) || {})[String(rec.skillId)];
      headTitle += sName ? "　技能「" + sName + "」（" + rec.skillId + "）" : "　技能 " + text(rec.skillId);
    }
    // A5：官方唯一标记就是 fbs，缺省（不写）= 额外出手（RoundResult.as:44,120-123）。
    // 标在记录头而不是步骤小标题：后者的写法是规格 4.2 明文约定（不带 #N、不写「技能」前缀），
    // 既有前端自检按精确串断言它，不为了这一条标记去改规格格式。
    if (rec.regular === false) headTitle += "　（额外出手）";
  }
  return headTitle;
}

// 技能号 → 「普攻/超杀「名」(id)」：首位 1 普攻、2 超杀，其他写「技能 id」；没有名称时退回技能号
function skillTitle(skillId, names) {
  if (skillId === null || skillId === undefined) return "";
  const idStr = String(skillId);
  const name = ((names && names.skill_names) || {})[idStr];
  const kind = idStr.charAt(0) === "1" ? "普攻" : (idStr.charAt(0) === "2" ? "超杀" : "技能");
  return kind + (name ? "「" + name + "」" : "") + "(" + idStr + ")";
}

// 步骤小标题（规格 4.2）：「1. 万始归终·极 超杀「万法终极归一」(207532)」——不带「#N」，不写「技能」二字前缀
export function stepTitle(rec, index, names, nameOf) {
  if (!rec) return "";
  const name = nameOf || ((uid) => ((names && names.unit_names && names.unit_names[uid]) || uid));
  const actor = rec.unit ? name(rec.unit) : "—";
  const skill = skillTitle(rec.skillId, names);
  return (index === null || index === undefined ? "" : index + ". ") + actor + (skill ? " " + skill : "");
}

// 组内免疫数：全部步骤 attack.targets[] 里 flags.immunity 为真的目标数
function groupImmuneCount(group) {
  let n = 0;
  for (const rec of group.steps || []) {
    const targets = (rec.attack && rec.attack.targets) || [];
    for (const t of targets) {
      if (t && t.flags && t.flags.immunity) n += 1;
    }
  }
  return n;
}

// 诊断记录 → 完整回合分组（规格 4.1）。输入是 buildDiagnostics(...).records（全部记录，不只 shown）。
export function groupDiagnosticTurns(records) {
  const list = (records || []).filter((r) => r && typeof r === "object");

  const makeGroup = (kind, items) => ({
    kind, team: null, playerRound: null, round: null, regular: null,
    pre: [], steps: [],
    records: items.slice(),
    firstRecord: items.length ? items[0].record : null,
    lastRecord: items.length ? items[items.length - 1].record : null,
  });
  const pushRepresenter = (items, round) => ({
    kind: "round", team: null, playerRound: null, round: round, regular: null,
    pre: items, steps: [], records: items,
    firstRecord: items.length ? items[0].record : null,
    lastRecord: items.length ? items[items.length - 1].record : null,
  });

  // 旧数据（整份结果一条都没有完整回合字段）或字段全为空：每条单独成 flat 组，保持原平铺顺序。
  // 注意：代表事件的 player_round 合法值就是 null，所以按「有没有 round 键」判新旧。
  const hasTurnFields = (rec) => Object.prototype.hasOwnProperty.call(rec, "round");
  if (!list.some(hasTurnFields) || !list.some((rec) => rec.playerRound !== null && rec.playerRound !== undefined)) {
    return list.map((rec) => makeGroup("flat", [rec]));
  }
  return finalizeGroups(list, makeGroup, pushRepresenter);
}

// 按完整回合划分（批 4 修正版）：
// 1) 一段连续的代表事件（中间没有出手，不论哪一方）整体处理，N = 紧接其后的第一条出手记录；
// 2) 这段在第一条出手之前 → 整段成一条「开战结算」；
// 3) 否则从这段末尾往前取与 N 同方的连续部分 → 作为 N 所在**新**完整回合的 pre（绝不再并进之前已有步骤的回合）；
// 4) 剩下的前部（以及没有 N 的整段）→ 按大回合号切成「大回合 R 结算」，同号连续部分合并成一条；
// 5) 出手记录照旧：同方同 pr 连续合并成一个完整回合。
function finalizeGroups(list, makeGroup, pushRepresenter) {
  const rows = list.map((rec) => ({
    rec, skill: rec.kind !== "representer_event",
    team: rec.unit ? String(rec.unit).split(":")[0] : (rec.team === null || rec.team === undefined ? null : String(rec.team)),
    playerRound: rec.playerRound, round: rec.round, regular: rec.regular !== false,
  }));
  const groups = [];                                  // turn / start 组（按出现顺序）
  const roundGroups = [];                             // 「大回合 R 结算」组（最后按记录号插回顺序）
  let i = 0;
  let sawSkill = false;
  let pending = null;
  const flushPending = () => {
    if (pending && (pending.pre.length || pending.steps.length)) groups.push(pending);
    pending = null;
  };
  const newTurn = (row, team) => {
    flushPending();
    pending = makeGroup("turn", []);
    pending.team = team;
    pending.playerRound = row.playerRound;
    pending.round = row.round;
    pending.regular = row.regular;
    return pending;
  };
  const absorbPre = (group, recs) => {
    group.pre.push(...recs);
    group.records.push(...recs);
    if (group.firstRecord === null) group.firstRecord = recs[0].record;
    group.lastRecord = recs[recs.length - 1].record;
  };
  // 一段代表事件的前部按大回合号切分，相邻同号的合并成一条
  const pushSettlements = (items) => {
    let k = 0;
    while (k < items.length) {
      const round = items[k].round;
      let end = k + 1;
      while (end < items.length && items[end].round === round) end += 1;
      roundGroups.push(pushRepresenter(items.slice(k, end).map((r) => r.rec), round));
      k = end;
    }
  };
  while (i < rows.length) {
    const row = rows[i];
    if (row.skill) {
      if (!pending || pending.kind !== "turn" || pending.team !== row.team || pending.playerRound !== row.playerRound) {
        newTurn(row, row.team);
      }
      pending.steps.push(row.rec);
      pending.records.push(row.rec);
      if (pending.firstRecord === null) pending.firstRecord = row.rec.record;
      pending.lastRecord = row.rec.record;
      sawSkill = true;
      i += 1;
      continue;
    }
    // 一段连续的代表事件（不论哪一方，中间只要没有出手就属同一段）
    let j = i;
    while (j < rows.length && !rows[j].skill) j += 1;
    const run = rows.slice(i, j);
    if (!sawSkill && !pending) {
      // 第一条出手之前：整段成一条开战结算
      const group = makeGroup("start", run.map((r) => r.rec));
      group.pre = group.records;
      groups.push(group);
      i = j;
      continue;
    }
    const next = j < rows.length ? rows[j] : null;    // N：紧接其后的第一条出手记录
    if (next && next.team !== null) {
      // 从末尾往前取与 N 同方的连续部分 → N 所在新完整回合的 pre
      let k = j;                                      // k 指向段内第一个「属于 pre」的下标
      while (k > i && rows[k - 1].team === next.team) k -= 1;
      const preRows = rows.slice(k, j);
      if (preRows.length) {
        newTurn(next, next.team);
        absorbPre(pending, preRows.map((r) => r.rec));
      }
      pushSettlements(rows.slice(i, k));
    } else {
      // 段后没有出手：整段按大回合号成结算组
      flushPending();
      pushSettlements(run);
    }
    i = j;
  }
  flushPending();
  // 结算组按起始记录号插回顺序（代表事件按「大回合号切分」后顺序与记录号一致）
  const all = groups.concat(roundGroups);
  all.sort((a, b) => {
    const av = a.firstRecord === null || a.firstRecord === undefined ? -1 : a.firstRecord;
    const bv = b.firstRecord === null || b.firstRecord === undefined ? -1 : b.firstRecord;
    return av - bv;
  });
  return all;
}

// 组标题（规格 4.1 turnTitle）：turn/start/round/flat。
// 三类新组的标题不带「#N」前缀、不带定位模式提示（提示只在点击定位后显示）；记录号范围由调用方另加。
export function turnTitle(group, names, nameOf) {
  if (!group) return "";
  const headRecord = (group.records || [])[0] || null;
  if (group.kind === "start") return "开战结算　" + (group.records || []).length + " 项";
  if (group.kind === "round") {
    return "大回合 " + text(group.round) + " 结算　" + (group.records || []).length + " 项";
  }
  if (group.kind !== "turn") {
    return headRecord ? recordHeadTitle(headRecord, names, nameOf) : "";
  }
  const steps = group.steps || [];
  const first = steps[0] || null;
  const pre = group.pre || [];
  // 没有 team_sides 时阵营与「第」之间加空格（「队伍 1 第 1 个完整回合」）
  const sides = names && names.team_sides;
  const teamPart = sides ? teamLabel(group.team, names) : teamLabel(group.team, names) + " ";
  const parts = ["大回合 " + text(group.round),
    teamPart + "第 " + text(group.playerRound) + " 个完整回合"];
  if (group.regular) {
    parts.push("（常规）");
  } else if (pre.length) {
    parts.push("（额外完整回合，前置：代表事件「" + formatBufferName(pre[0].executeBufferId, names) + "」）");
  } else {
    parts.push("（额外完整回合）");
  }
  if (first) {
    const actor = first.unit ? (nameOf ? nameOf(first.unit) : ((names && names.unit_names && names.unit_names[first.unit]) || first.unit)) : null;
    const targets = (first.attack && first.attack.targets) || [];
    let summary = (actor ? actor : "—") + " " + skillTitle(first.skillId, names);
    if (targets.length) summary += " → " + targets.length + " 目标";
    if (steps.length > 1) summary += "，＋额外出手 " + (steps.length - 1) + " 次";
    parts.push(summary);
  }
  const immune = groupImmuneCount(group);
  if (immune > 0) parts.push("免疫 " + immune);
  return parts.join("　");
}

// replay JSON → 诊断行。旧 JSON 没有 protocol_diagnostics 时返回空结果（不报错、不刷冗余行）。
export function buildDiagnostics(data) {
  const source = data && typeof data.protocol_diagnostics === "object" && data.protocol_diagnostics !== null
    ? data.protocol_diagnostics : null;
  const names = {
    buffer_names: (data && data.buffer_names) || {},
    race_names: (data && data.race_names) || {},
    skill_names: (data && data.skill_names) || {},
    team_sides: (data && data.team_sides) || null,
    unit_names: Object.fromEntries(((data && data.units) || []).filter((u) => u && u.uid)
      .map((u) => [u.uid, shortName(u.name)])),
  };
  const raw = source && Array.isArray(source.records) ? source.records : [];
  const records = raw.filter((r) => r && typeof r === "object").map((r) => normalizeRecord(r, names));
  const shown = records.filter((r) => r.hasItems);
  return {
    available: !!source,
    records, shown, names,
    counts: Object.assign({}, (source && source.counts) || {}),
    empty: shown.length === 0,
    label: (source && source.observation_label) || OBSERVATION_LABEL,
    note: (source && source.note) ||
      (source ? "本场重放结果没有提供说明文字" : "这份重放结果没有协议诊断字段（旧版 replay.json）：不显示诊断行"),
    attackNote: (data && data.attack_note) || null,
    dimensionsNote: (source && source.dimensions_note) || DIMENSION_NOTE,
    skillExecuteSource: (source && source.skill_execute_source) || null,
    // A4：协议字段口径块（死字段 / 同名不同义 / 缺段 / 缺省方向），旧 replay.json 没有这个键
    protocolFields: (source && Array.isArray(source.protocol_fields)) ? source.protocol_fields : [],
    // A3：先手方观察（玩家层 sp），不是 check；旧 replay.json 没有这个键
    firstSideObservation: (data && data.first_side_observations && typeof data.first_side_observations === "object")
      ? data.first_side_observations : null,
    predictionSupported: false,
  };
}

// 按战报记录号找 log 下标及定位模式：exact / deferred / nearest / none
export function locateRecord(log, record) {
  if (!Array.isArray(log) || log.length === 0 || record === null || record === undefined) {
    return { index: -1, mode: "none" };
  }
  // 1. exact
  const exactIdx = log.findIndex((e) => e && e.record === record);
  if (exactIdx >= 0) return { index: exactIdx, mode: "exact" };

  // 2. deferred
  const defIdx = log.findIndex((e) => e && e.report_record === record);
  if (defIdx >= 0) return { index: defIdx, mode: "deferred" };

  // 3. nearest
  const validLogs = [];
  for (let i = 0; i < log.length; i++) {
    const e = log[i];
    if (e && typeof e.record === "number") validLogs.push({ index: i, record: e.record });
  }
  if (validLogs.length > 0) {
    const next = validLogs.find((item) => item.record > record);
    if (next) return { index: next.index, mode: "nearest", target_record: next.record };
    const prev = [...validLogs].reverse().find((item) => item.record < record);
    if (prev) return { index: prev.index, mode: "nearest", target_record: prev.record };
  }

  return { index: -1, mode: "none" };
}

// 兼容旧调用：返回 log 下标
export function locateRecordIndex(log, record) {
  return locateRecord(log, record).index;
}

// 详情面板用的键值对（纯数据，交给 detail.js 渲染）
export function diagnosticDetail(rec, located, names = null) {
  const n = names || rec.names || {};
  const bNames = n.buffer_names || {};
  const getBufName = (bid) => {
    if (bid === null || bid === undefined) return "—";
    if (Number(bid) === -1) return "无来源状态";
    const info = bNames[String(bid)];
    return info && info.name ? info.name + " (" + bid + ")" : "状态 " + bid;
  };

  let locMode = "none";
  let targetRec = null;
  if (typeof located === "object" && located !== null) {
    locMode = located.mode || (located.index >= 0 ? "exact" : "none");
    targetRec = located.target_record;
  } else if (typeof located === "boolean") {
    locMode = located ? "exact" : "none";
  } else if (typeof located === "number") {
    locMode = located >= 0 ? "exact" : "none";
  }

  let locText = "";
  if (locMode === "exact") {
    locText = "已定位到日志（记录 #" + rec.record + "）";
  } else if (locMode === "deferred") {
    locText = "通灵效果在回合末执行，已定位到执行处";
  } else if (locMode === "nearest") {
    const tr = targetRec != null ? "（记录 #" + targetRec + "）" : (rec.record != null ? "（记录 #" + rec.record + "）" : "");
    locText = "代表事件只做同步、没有引擎日志，已定位到其后第一条日志" + tr;
  } else {
    locText = "未定位：日志为空";
  }

  const out = {
    "记录": rec.record,
    "path": rec.path || "—",
    "单位": rec.unit || "未定位",
    "队伍": rec.team != null ? teamLabel(rec.team, n) : "—",
    "代表事件 buffId": rec.executeBufferId != null ? getBufName(rec.executeBufferId) : "—",
    "技能号": rec.skillId != null ? rec.skillId : "—",
    "ses 原值": rec.executeCode != null ? rec.executeCode : "—",
    "ses 解释": explainSes(rec.ses),
    "定位": locText,
  };

  if (rec.attack && Array.isArray(rec.attack.targets)) {
    if (rec.attack.actor) {
      out["攻击者"] = unitLabel(rec.attack.actor, n) +
        (rec.attack.actor_final ? "（结算后生命 " + text(rec.attack.actor_final.hp) + "、气势 " + text(rec.attack.actor_final.vigour) + "）" : "");
    }
    rec.attack.targets.forEach((tgt, idx) => {
      const tgtName = unitLabel(tgt.uid, n);
      const key = "攻击 → " + tgtName + (rec.attack.targets.length > 1 ? " (" + (idx + 1) + ")" : "");
      const segStrs = [];
      const rawAtt = tgt.raw && typeof tgt.raw === "object" ? tgt.raw : {};
      const rawParts = Object.keys(rawAtt).sort().map((k) => k + "=\"" + text(rawAtt[k]) + "\"");
      if (rawParts.length) segStrs.push(rawParts.join("; "));
      if (tgt.dodge) {
        segStrs.push("闪避，未造成伤害");
      } else {
        (tgt.segments || []).forEach((s, sIdx) => {
          const parts = [];
          if (s.shield != null && s.shield !== 0) parts.push("灵盾吸收 " + Math.abs(s.shield));
          if (s.hp != null) parts.push(s.hp === 0 ? "生命不变" : (s.hp < 0 ? "生命 −" + Math.abs(s.hp) : "生命 +" + s.hp));
          if (s.vigour != null) parts.push("气势 " + (s.vigour < 0 ? "−" + Math.abs(s.vigour) : "+" + s.vigour));
          segStrs.push("第 " + (sIdx + 1) + " 段 " + parts.join("、"));
        });
        if (tgt.total_hp != null || tgt.total_shield != null) {
          const totParts = [];
          if (tgt.total_hp != null) totParts.push("合计生命 " + (tgt.total_hp < 0 ? "−" + Math.abs(tgt.total_hp) : tgt.total_hp));
          if (tgt.total_shield != null && tgt.total_shield !== 0) totParts.push("合计灵盾吸收 " + Math.abs(tgt.total_shield));
          segStrs.push(totParts.join("、"));
        }
      }
      if (tgt.final_hp != null) segStrs.push("结算后生命 " + tgt.final_hp);
      if (tgt.notes && tgt.notes.length) segStrs.push("notes: " + tgt.notes.join("；"));
      out[key] = segStrs.join("；");
    });
    if (rec.attack.bystanders > 0) {
      out["旁观者"] = rec.attack.bystanders + " 位未受击（只有状态或数值变化）";
    }
  }

  if (Array.isArray(rec.changesets) && rec.changesets.length > 0) {
    rec.changesets.forEach((cs) => {
      (cs.events || []).forEach((ev, idx) => {
        const key = "批次 " + cs.changeset + "（" + cs.phase + "）-" + (idx + 1);
        const info = ev.buff_id != null ? bNames[String(ev.buff_id)] : null;
        const src = info && info.name_source ? " [来源: " + info.name_source + "]" : "";
        const giver = canInferGiver(rec, ev) ? "[推断] 给予者 " + text(rec.unit) + " → " : "";
        out[key] = text(ev.path) + "：" + giver + (ev.type || "") + " " + text(relabelTeams(ev.subject, n)) +
          (ev.buff_id != null ? " buffId=" + ev.buff_id + "（" + getBufName(ev.buff_id) + "）" + src : "") +
          (ev.value != null ? " 数值=" + ev.value : "") +
          (ev.raw ? " 原值=" + text(ev.raw) : "");
      });
    });
    (rec.unbatched || []).forEach((ev, idx) => {
      const key = "无批次-" + (idx + 1);
      const info = ev.buff_id != null ? bNames[String(ev.buff_id)] : null;
      const src = info && info.name_source ? " [来源: " + info.name_source + "]" : "";
      out[key] = text(ev.path) + "：" + (ev.type || "") + " " + text(relabelTeams(ev.subject, n)) +
        (ev.buff_id != null ? " buffId=" + ev.buff_id + "（" + getBufName(ev.buff_id) + "）" + src : "") +
        (ev.value != null ? " 数值=" + ev.value : "") +
        (ev.raw ? " 原值=" + text(ev.raw) : "");
    });
  } else {
    (rec.displayBuffs || []).forEach((group, i) => {
      (group.items || []).forEach((item, j) => {
        out["状态显示串 " + (i + 1) + "-" + (j + 1)] = text(group.path) + "：" + displayText(item, group);
      });
    });
  }

  (rec.identityChanges || []).forEach((event, i) => {
    out["身份变化 " + (i + 1)] = identityText(event, n);
  });
  if (rec.kind === "skill") {
    // A5：官方 fbs 标记（缺省 = 额外出手）；判定仍只用 regular
    out["出手队列"] = queueText(rec);
  }
  if (rec.kind === "unclassified" && rec.orrtRaw !== null && rec.orrtRaw !== undefined) {
    // A4：官方语义「非 1 即代表记录」（RoundResult.as:52-59），本实现只认 2
    out["未识别的 orrt"] = text(rec.orrtRaw) + "（官方语义：非 1 即代表记录，本实现只认 2，只做观察同步）";
  }
  if (rec.dimensionsSummary) {
    const item = (rec.items || []).find((x) => x.label === "判定维度汇总");
    out["判定维度汇总"] = item ? item.value : "—";
  } else if (rec.dimensions) {
    out["判定维度"] = dimensionsText(rec.dimensions);
  }
  return out;
}

// 渲染诊断区块：点一条记录用 options.locate(record) 定位（返回 log 下标，-1 表示未定位）
export function renderDiagnostics(container, built, options) {
  const opt = options || {};
  const nameOf = opt.nameOf || ((uid) => uid);
  const names = built.names || {};
  const skillNames = names.skill_names || {};

  let hideEffects = false;
  try {
    if (typeof localStorage !== "undefined" && localStorage) {
      hideEffects = localStorage.getItem("aoqi-diag-hide-effects") === "true";
    }
  } catch (_) {}

  let selectedUnit = "";
  try {
    if (typeof localStorage !== "undefined" && localStorage) {
      selectedUnit = localStorage.getItem("aoqi-diag-unit") || "";
    }
  } catch (_) {}

  // 只看有免疫（规格 4.2；localStorage 键 aoqi-diag-only-immune）
  let onlyImmune = false;
  try {
    if (typeof localStorage !== "undefined" && localStorage) {
      onlyImmune = localStorage.getItem("aoqi-diag-only-immune") === "true";
    }
  } catch (_) {}

  const nodes = [el("div", { class: "muted" }, built.label + "。" + built.note)];
  if (!built.available) {
    return fill(container, nodes);
  }
  if (built.skillExecuteSource) {
    nodes.push(el("div", { class: "muted" }, "SkillExecuteXML：" + built.skillExecuteSource));
  }
  // A3：先手方观察（玩家层 sp）——只作观察，不改先手判定；旧 replay.json 没有该字段时不刷行
  const firstSide = firstSideText(built.firstSideObservation);
  if (firstSide) {
    nodes.push(el("div", { class: "muted" }, "先手方观察：" + firstSide));
  }
  // A4：协议字段口径（死字段 / 同名不同义 / 缺段 / 缺省方向），只说明不改变行为
  const fieldsText = protocolFieldsText(built.protocolFields);
  if (fieldsText) {
    nodes.push(el("div", { class: "muted" }, "字段口径（只说明，不改判定）：" + fieldsText));
  }
  if (built.empty) {
    nodes.push(el("div", { class: "muted" }, "本场没有可显示的协议诊断（没有 ses、状态显示串与身份变化）"));
    return fill(container, nodes);
  }
  if (built.attackNote) {
    nodes.push(el("div", { class: "muted notice" }, built.attackNote));
  }
  nodes.push(el("div", { class: "muted" }, "战报不提供灵盾余额，灵盾只显示获得与吸收。（战报只记录出现/清除，不含层数、持续时间与给予者）"));

  // Units list for dropdown
  const unitsList = Array.isArray(opt.units) && opt.units.length > 0
    ? opt.units
    : Object.keys(names.unit_names || {}).map((uid) => ({ uid, name: names.unit_names[uid] }));
  if (selectedUnit && unitsList.length > 0 && !unitsList.some((u) => u.uid === selectedUnit)) {
    selectedUnit = "";
  }

  const filterCb = el("input", {
    type: "checkbox",
    checked: hideEffects,
    onchange: (e) => {
      hideEffects = e.target.checked;
      try {
        if (typeof localStorage !== "undefined" && localStorage) {
          localStorage.setItem("aoqi-diag-hide-effects", String(hideEffects));
        }
      } catch (_) {}
      drawList();
    },
  });

  const immuneCb = el("input", {
    type: "checkbox",
    checked: onlyImmune,
    onchange: (e) => {
      onlyImmune = e.target.checked;
      try {
        if (typeof localStorage !== "undefined" && localStorage) {
          localStorage.setItem("aoqi-diag-only-immune", String(onlyImmune));
        }
      } catch (_) {}
      drawList();
    },
  });

  const unitSelect = el("select", {
    class: "diag-unit-select",
    onchange: (e) => {
      selectedUnit = e.target.value;
      try {
        if (typeof localStorage !== "undefined" && localStorage) {
          localStorage.setItem("aoqi-diag-unit", selectedUnit);
        }
      } catch (_) {}
      drawList();
    },
  });
  unitSelect.append(el("option", { value: "" }, "单位：全部"));
  for (const u of unitsList) {
    const uLabel = unitLabel(u.uid, names, () => (opt.nameOf ? opt.nameOf(u.uid) : null) || u.name || u.uid);
    const optEl = el("option", { value: u.uid }, uLabel);
    if (u.uid === selectedUnit) optEl.selected = true;
    unitSelect.append(optEl);
  }

  const filterBar = el("div", { class: "diag-filter-bar" },
    el("label", {}, filterCb, " 隐藏纯特效/隐藏状态"),
    el("label", {}, immuneCb, " 只看有免疫"),
    unitSelect,
    el("button", { type: "button", class: "diag-fold-all", onclick: () => setAllOpen(true) }, "全部展开"),
    el("button", { type: "button", class: "diag-fold-all", onclick: () => setAllOpen(false) }, "全部收起"),
    el("span", { class: "muted", style: "margin-left: 16px;" },
      "带诊断的记录 " + built.shown.length + " / " + built.records.length + "　" + built.dimensionsNote));
  nodes.push(filterBar);

  const listContainer = el("div", { class: "diag-list" });
  nodes.push(listContainer);

  // 全部展开/收起：只切 details.open，不重绘（默认全部折叠，规格 4.2）
  let groupDetails = [];
  function setAllOpen(open) {
    for (const node of groupDetails) node.open = open;
  }

  const renderLine = (l) => {
    const badge = l.effect ? el("span", { class: "diag-badge" }, "〔特效〕") : null;
    if (l.inferred && l.text.includes("[推断] ")) {
      const parts = l.text.split("[推断] ");
      return el("div", { class: "diag-line" },
        parts[0],
        el("span", { class: "diag-inferred", title: "战报不记录给予者，按本条记录的出手者推断" }, "[推断]"),
        " ",
        parts.slice(1).join("[推断] "),
        badge);
    }
    return el("div", { class: "diag-line" }, l.text, badge);
  };

  // 分组：一条 = 一方的一个完整回合（规格 4.1）；缺 player_round 的旧数据每组 flat。
  // 正常数据 records 是全部记录（分组不会因出手记录缺失而断开）；只给了 shown 的调用方就退回用 shown。
  const groupedSource = (built.records && built.records.length) ? built.records : (built.shown || []);
  const diagGroups = groupDiagnosticTurns(groupedSource);

  // 单条记录里是否涉及某单位（口径与批 4 前一致，现有单块筛选整体平移到组筛选）
  function recordHitsUnit(rec, uid) {
    if (!uid) return true;
    if (rec.unit === uid) return true;
    if (rec.attack) {
      if (rec.attack.actor === uid) return true;
      if (Array.isArray(rec.attack.targets) && rec.attack.targets.some((t) => t.uid === uid)) return true;
    }
    for (const cs of rec.changesets || []) {
      for (const ev of cs.events || []) {
        if (ev.subject === uid) return true;
      }
    }
    for (const ev of rec.unbatched || []) {
      if (ev.subject === uid) return true;
    }
    for (const g of rec.displayBuffs || []) {
      if (g.target_uid === uid) return true;
      for (const it of g.items || []) {
        if (it.target_uid === uid) return true;
      }
    }
    return false;
  }

  function locateOf(record) {
    if (typeof opt.locate !== "function") return { index: -1, mode: "none" };
    const res = opt.locate(record);
    if (typeof res === "object" && res !== null) return res;
    if (typeof res === "number") return { index: res, mode: res >= 0 ? "exact" : "none" };
    return { index: -1, mode: "none" };
  }

  // 结算后一行（规格 4.2）：出手者取 actor_final，目标取 targets[].final_hp；不写灵盾余额
  function finalStateLine(group) {
    const units = [];
    const seen = new Set();
    const add = (uid, hp, vigour) => {
      if (!uid || seen.has(uid)) return;
      if (hp === null || hp === undefined || typeof hp !== "number") return;
      seen.add(uid);
      units.push({ uid, hp, vigour: typeof vigour === "number" ? vigour : null });
    };
    for (const rec of group.steps || []) {
      const att = rec.attack;
      if (!att) continue;
      const actorFinal = att.actor_final || {};
      add(att.actor, actorFinal.hp, actorFinal.vigour);
      for (const t of att.targets || []) add(t.uid, t.final_hp, null);
    }
    if (!units.length) return null;
    return "结算后：" + units.map((u) => {
      const dead = u.hp === 0 ? "〔阵亡〕" : "";
      const vig = u.vigour === null ? "" : "　气势 " + u.vigour;
      return unitLabel(u.uid, names, nameOf) + " 生命 " + u.hp + dead + vig;
    }).join("；");
  }

  // 单条记录的诊断内容（批次行 → 攻击结算 → 状态汇总 → 判定维度/身份变化 → 引擎预测状态）
  function buildRecordBody(rec) {
    const children = [];
    const cLines = changesetLines(rec, names, nameOf);
    const visibleCLines = hideEffects ? cLines.filter((l) => !l.effect && !l.hidden) : cLines;
    const preLines = visibleCLines.filter((l) => l.phase === "结算前");
    const postLines = visibleCLines.filter((l) => l.phase !== "结算前");
    children.push(...preLines.map(renderLine));

    const aLines = attackLines(rec, names, nameOf, selectedUnit);
    for (const al of aLines) {
      let cls = "diag-line diag-attack-line";
      if (al.kind === "attack") cls += " diag-attack-head";
      else if (al.kind === "target") cls += " diag-attack-target";
      else if (al.kind === "seg") cls += " diag-attack-seg";
      else if (al.kind === "counter") cls += " diag-attack-target";
      else if (al.kind === "bystander") cls += " diag-attack-bystander";
      children.push(el("div", { class: cls }, al.text));
    }

    const sLines = statusSummaryLines(rec, names, nameOf, hideEffects);
    for (const sl of sLines) {
      if (sl.kind === "empty") {
        children.push(el("div", { class: "diag-line diag-status-summary muted" }, sl.text));
        continue;
      }
      if (!sl.entries || !sl.entries.length) {
        if (sl.text.includes("[推断] ")) {
          const parts = sl.text.split("[推断] ");
          children.push(el("div", { class: "diag-line diag-status-summary" },
            parts[0],
            el("span", { class: "diag-inferred", title: "战报不记录给予者，按本条记录的出手者推断" }, "[推断]"),
            " ",
            parts.slice(1).join("[推断] ")));
        } else {
          children.push(el("div", { class: "diag-line diag-status-summary" }, sl.text));
        }
        continue;
      }
      const rowChildren = [];
      const prefixText = sl.text.startsWith("状态：") ? "状态：" + (sl.kind === "gain" ? "获得" : (sl.kind === "clear" ? "清除" : "数值")) + " —— "
        : "      " + (sl.kind === "gain" ? "获得" : (sl.kind === "clear" ? "清除" : "数值")) + " —— ";
      rowChildren.push(prefixText);

      if (sl.kind === "gain" || sl.kind === "clear") {
        sl.entries.forEach((ent, eIdx) => {
          if (eIdx > 0) rowChildren.push("；");
          if (ent.inferred) {
            rowChildren.push(
              el("span", { class: "diag-inferred", title: "战报不记录给予者，按本条记录的出手者推断" }, "[推断]"),
              " " + ent.giver + " → "
            );
          }
          rowChildren.push(ent.target);
          ent.buffs.forEach((b, bIdx) => {
            if (bIdx > 0) rowChildren.push("、");
            const titleParts = [];
            if (b.info && b.info.effect) titleParts.push(String(b.info.effect).trim());
            if (b.info && b.info.desc) titleParts.push(String(b.info.desc).trim());
            const bTitle = titleParts.length ? titleParts.join("\n") : null;
            const nameEl = el("span", { title: bTitle || undefined }, "「" + b.name + "」");
            rowChildren.push(nameEl);
            if (b.effect) rowChildren.push(el("span", { class: "diag-badge" }, "〔特效〕"));
          });
        });
      } else if (sl.kind === "value") {
        sl.entries.forEach((ent, eIdx) => {
          if (eIdx > 0) rowChildren.push("；");
          rowChildren.push(ent.target + ent.type + " " + ent.value);
          if (ent.buff_name) {
            const titleParts = [];
            if (ent.info && ent.info.effect) titleParts.push(String(ent.info.effect).trim());
            if (ent.info && ent.info.desc) titleParts.push(String(ent.info.desc).trim());
            const bTitle = titleParts.length ? titleParts.join("\n") : null;
            rowChildren.push("（来源状态", el("span", { title: bTitle || undefined }, "「" + ent.buff_name + "」"), "）");
          }
        });
      }
      children.push(el("div", { class: "diag-line diag-status-summary" }, ...rowChildren));
    }

    children.push(...postLines.map(renderLine));

    for (const item of rec.items) {
      children.push(el("div", { class: "diag-line" },
        el("span", { class: "muted" }, item.label + "："), item.value));
    }

    // 引擎预测的状态变化（仍是底部折叠，localStorage 键不变）
    if (Array.isArray(opt.log)) {
      const engEvents = opt.log.filter((e) =>
        e && e.record === rec.record && (e.type === "状态" || e.type === "状态结束"));
      if (engEvents.length > 0) {
        let openEngine = false;
        try {
          if (typeof localStorage !== "undefined" && localStorage) {
            openEngine = localStorage.getItem("aoqi-diag-engine-status") === "true";
          }
        } catch (_) {}
        const detailsEl = el("details", {
          class: "diag-engine-status",
          ontoggle: (e) => {
            try {
              if (typeof localStorage !== "undefined" && localStorage) {
                localStorage.setItem("aoqi-diag-engine-status", String(e.target.open));
              }
            } catch (_) {}
          },
        });
        if (openEngine) detailsEl.open = true;
        detailsEl.append(
          el("summary", {}, "引擎预测的状态变化（" + engEvents.length + " 项，不是战报观察）")
        );
        for (const ev of engEvents) {
          const uName = unitLabel(ev.unit, names, nameOf);
          let verb = "获得";
          if (ev.type === "状态结束" || ev.outcome === "removed") verb = "失去";
          else if (ev.outcome === "immune") verb = "免疫（未获得）";
          let srcStr = "";
          if (ev.source) srcStr = "（来源：" + ev.source + "）";
          else if (ev.by) srcStr = "（来源：" + ev.by + "）";
          const lineText = uName + verb + "「" + (ev.name || "未知状态") + "」" + srcStr;
          detailsEl.append(el("div", { class: "diag-engine-line" }, lineText));
        }
        children.push(detailsEl);
      }
    }
    return children;
  }

  // 单条记录的表头文字（flat 组标题与步骤小标题都用同一个函数）
  function recordHeadTitleOf(rec) {
    return recordHeadTitle(rec, names, nameOf);
  }

  function locateSuffix(loc) {
    if (loc.mode === "deferred") return "（在回合末执行）";
    if (loc.mode === "nearest") return "（无引擎日志，就近定位）";
    if (loc.mode === "none") return "　未定位";
    return "";
  }

  // 分组是否显示：组内任一条记录涉及该单位；「只看有免疫」按组内免疫数筛
  function groupVisible(group) {
    const records = group.records || [];
    if (selectedUnit && !records.some((rec) => recordHitsUnit(rec, selectedUnit))) return false;
    if (onlyImmune && groupImmuneCount(group) <= 0) return false;
    return true;
  }

  function drawList() {
    const listNodes = [];
    groupDetails = [];
    for (const group of diagGroups) {
      if (!groupVisible(group)) continue;
      const loc = locateOf(group.lastRecord);
      // 三类新组的标题不带定位提示（点击定位后的提示在详情面板里）
      const title = turnTitle(group, names, nameOf);
      const summary = el("summary", { class: "diag-head" },
        el("span", { class: "diag-title" }, title + (group.kind === "flat" ? locateSuffix(loc) : "")),
        el("span", { class: "muted diag-records" }, "　#" + text(group.firstRecord)
          + (group.lastRecord === group.firstRecord ? "" : "～#" + text(group.lastRecord))));
      const body = el("div", { class: "diag-body" });
      const mark = el("span", { class: "diag-mark" }, "▶");
      const details = el("details", { class: "diag-group", ontoggle: () => fill(mark, details.open ? "▼" : "▶") },
        summary, body);
      groupDetails.push(details);

      if (group.kind === "flat") {
        // 旧数据：每条一个块，标题就是原来的记录头（不再重复一行）
        fill(body, ...buildRecordBody(group.records[0]));
      } else {
        if (group.kind === "turn" && (group.pre || []).length) {
          body.append(el("div", { class: "diag-subhead" }, "完整回合开始前"));
          for (const rec of group.pre) {
            body.append(el("div", { class: "diag-subhead diag-pre-head" }, recordHeadTitleOf(rec)));
            body.append(...buildRecordBody(rec));
          }
        }
        const steps = group.steps || [];
        steps.forEach((rec, idx) => {
          // 「额外出手」后缀加在**调用处**（t8 L2）：stepTitle 返回的字符串是规格 4.2 的精确格式
          // （前端自检按精确串断言它），分组视图要的标记只能在拼装这一层追加。
          const stepText = stepTitle(rec, idx + 1, names, nameOf) +
            (rec.regular === false ? "　（额外出手）" : "");
          const stepNode = el("div", { class: "diag-subhead diag-step" }, stepText);
          if (typeof opt.onSelect === "function") {
            stepNode.addEventListener("click", (ev) => {
              if (ev && ev.stopPropagation) ev.stopPropagation();
              opt.onSelect(rec, locateOf(rec.record));
            });
          }
          body.append(stepNode, ...buildRecordBody(rec));
        });
        if (group.kind !== "turn") {
          // start / round 组：直接列并入的代表事件块
          for (const rec of group.pre) {
            body.append(el("div", { class: "diag-subhead diag-pre-head" }, recordHeadTitleOf(rec)),
              ...buildRecordBody(rec));
          }
        }
        const finalLine = finalStateLine(group);
        if (finalLine) body.append(el("div", { class: "diag-final" }, finalLine));
      }

      const children = [details];
      listNodes.push(el("div", {
        class: "diag" + (loc.index >= 0 ? "" : " unlocated"),
        onclick: opt.onSelect ? () => opt.onSelect(group.records[group.records.length - 1], loc) : null,
      }, mark, ...children));
    }
    fill(listContainer, listNodes);
  }

  drawList();
  return fill(container, nodes);
}
