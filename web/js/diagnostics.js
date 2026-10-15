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
  const name = nameOf ? nameOf(uid) : uid;
  const side = unitSide(uid, names);
  return side ? side + "「" + name + "」" : "「" + name + "」";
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
    if (ev.type === "状态出现" || ev.type === "状态清除") {
      const verb = ev.type === "状态出现" ? "出现" : "清除";
      actionText = targetPrefix(ev.subject) + verb + "状态「" + getBufName(ev.buff_id) + "」";
    } else if (typeof ev.type === "string" && ev.type.startsWith("未知显示类型")) {
      actionText = targetPrefix(ev.subject) + ev.type + (ev.buff_id ? "（状态 " + ev.buff_id + "）" : "");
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
    const c = ds.counts || {};
    let dimText = "作用对象 " + ds.total + " 位：受击 " + ((c.isse && c.isse.true) || 0) + "/" + ds.total +
      "，命中 " + ((c.ishit && c.ishit.true) || 0) + "/" + ds.total +
      "，免疫 " + ((c.isIm && c.isIm.true) || 0) + "/" + ds.total;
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

  return {
    record: entry.record === undefined ? null : entry.record,
    path: typeof entry.path === "string" ? entry.path : "",
    unit: entry.unit ? String(entry.unit) : null,
    team: entry.team !== undefined ? entry.team : null,
    executeBufferId: entry.execute_buffer_id !== undefined ? entry.execute_buffer_id : null,
    kind: typeof entry.kind === "string" ? entry.kind : "",
    skillId: entry.skill_id === undefined ? null : entry.skill_id,
    executeCode: entry.execute_code === undefined ? null : entry.execute_code,
    ses, displayBuffs, identityChanges, dimensions, dimensionsSummary, changesets, unbatched,
    names: names || {},
    items,
    hasItems: items.length > 0 || changesets.length > 0 || unbatched.length > 0 || displayBuffs.length > 0,
  };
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
    dimensionsNote: (source && source.dimensions_note) || DIMENSION_NOTE,
    skillExecuteSource: (source && source.skill_execute_source) || null,
    predictionSupported: false,
  };
}

// 按战报记录号找 log 下标；旧版 log（没有 record 字段）与找不到时返回 -1（界面写「未定位」）
export function locateRecordIndex(log, record) {
  if (!Array.isArray(log) || record === null || record === undefined) return -1;
  return log.findIndex((e) => e && e.record === record);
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

  const out = {
    "记录": rec.record,
    "path": rec.path || "—",
    "单位": rec.unit || "未定位",
    "队伍": rec.team != null ? teamLabel(rec.team, n) : "—",
    "代表事件 buffId": rec.executeBufferId != null ? getBufName(rec.executeBufferId) : "—",
    "技能号": rec.skillId != null ? rec.skillId : "—",
    "ses 原值": rec.executeCode != null ? rec.executeCode : "—",
    "ses 解释": explainSes(rec.ses),
    "定位": located ? "已定位到日志" : "未定位：日志里没有该记录（旧版或日志被截断）",
  };

  if (Array.isArray(rec.changesets) && rec.changesets.length > 0) {
    rec.changesets.forEach((cs) => {
      (cs.events || []).forEach((ev, idx) => {
        const key = "批次 " + cs.changeset + "（" + cs.phase + "）-" + (idx + 1);
        const info = ev.buff_id != null ? bNames[String(ev.buff_id)] : null;
        const src = info && info.name_source ? " [来源: " + info.name_source + "]" : "";
        out[key] = text(ev.path) + "：" + (ev.type || "") + " " + text(relabelTeams(ev.subject, n)) +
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

  const nodes = [el("div", { class: "muted" }, built.label + "。" + built.note)];
  if (!built.available) {
    return fill(container, nodes);
  }
  if (built.skillExecuteSource) {
    nodes.push(el("div", { class: "muted" }, "SkillExecuteXML：" + built.skillExecuteSource));
  }
  if (built.empty) {
    nodes.push(el("div", { class: "muted" }, "本场没有可显示的协议诊断（没有 ses、状态显示串与身份变化）"));
    return fill(container, nodes);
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
  const filterBar = el("div", { class: "diag-filter-bar" },
    el("label", {}, filterCb, " 隐藏纯特效/隐藏状态"),
    el("span", { class: "muted", style: "margin-left: 16px;" },
      "带诊断的记录 " + built.shown.length + " / " + built.records.length + "　" + built.dimensionsNote));
  nodes.push(filterBar);

  const listContainer = el("div", { class: "diag-list" });
  nodes.push(listContainer);

  function drawList() {
    const listNodes = [];
    for (const rec of built.shown) {
      const located = typeof opt.locate === "function" ? opt.locate(rec.record) : -1;

      let headTitle = "#" + text(rec.record) + "　";
      const isRep = rec.kind === "representer_event" || (!rec.unit && rec.team !== null && rec.team !== undefined) || rec.unit === (rec.team + ":None");
      if (isRep) {
        const epbiName = formatBufferName(rec.executeBufferId, names);
        headTitle += teamLabel(text(rec.team), names) + " · 代表事件「" + epbiName + "」（" + text(rec.executeBufferId) + "）";
      } else {
        const side = unitSide(rec.unit, names);
        const uName = text(nameOf(rec.unit));
        headTitle += side ? side + "「" + uName + "」" : uName;
        if (rec.skillId !== null && rec.skillId !== undefined) {
          const sName = skillNames[String(rec.skillId)];
          headTitle += sName ? "　技能「" + sName + "」（" + rec.skillId + "）" : "　技能 " + text(rec.skillId);
        }
      }
      if (located < 0) headTitle += "　未定位";

      const cLines = changesetLines(rec, names, nameOf);
      const visibleLines = hideEffects ? cLines.filter((l) => !l.effect && !l.hidden) : cLines;
      const lineElements = visibleLines.map((l) => {
        const badge = l.effect ? el("span", { class: "diag-badge" }, "〔特效〕") : null;
        return el("div", { class: "diag-line" }, l.text, badge);
      });

      const itemElements = rec.items.map((item) =>
        el("div", { class: "diag-line" },
          el("span", { class: "muted" }, item.label + "："), item.value));

      listNodes.push(el("div", {
        class: "diag" + (located >= 0 ? "" : " unlocated"),
        onclick: opt.onSelect ? () => opt.onSelect(rec, located) : null,
      },
        el("div", { class: "diag-head" }, headTitle),
        ...lineElements,
        ...itemElements));
    }
    fill(listContainer, listNodes);
  }

  drawList();
  return fill(container, nodes);
}
