// 协议诊断（第 4 点 D）：ses 解释、状态显示串、身份变化 before/after。
// 全部是战报观察：独立于引擎预测，不进 log（九宫格/foldState 不会把它当成预测状态），也不计入任何一致率。
// buildDiagnostics 是纯函数（只读传入的 replay JSON）；renderDiagnostics 只建 DOM，未知字符串一律当文本。
import { el, fill } from "./util.js";

export const OBSERVATION_LABEL = "战报观察，不计入预测一致率";
export const DIMENSION_NOTE = "isse（真正受击）、ishit（命中）、isIm（免疫）、ses（执行返回码）是不同维度，" +
  "不合成「攻击成功/必定失败」";
// 身份台账里展示的字段（与后端 before/after 的键名一致）
const IDENTITY_FIELDS = [["race_id", "raceId"], ["face_id", "faceId"], ["normal_skill_id", "普攻技能号"],
  ["effective_super_skill_id", "有效超杀技能号"], ["race_type_ids", "属性组"],
  ["trans_from_race_id", "初次变身种族"]];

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

function blocksText(block) {
  if (!block || typeof block !== "object") return "—";
  const parts = IDENTITY_FIELDS.filter(([key]) => key in block).map(([key, label]) => label + "=" + text(block[key]));
  return parts.length ? parts.join("，") : "—";
}

function identityText(event) {
  const who = [event.role || "角色未确认", event.unit ? text(event.unit) : "单位未定位"].join("　");
  const timing = "时机 " + (event.timing_name || "未确认") + "（" + (event.timing_confirmed ? "已确认" : "未确认") + "）";
  const parts = [who, timing, "before " + blocksText(event.before) + " → after " + blocksText(event.after)];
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

function normalizeRecord(entry) {
  const ses = entry.skill_execute && typeof entry.skill_execute === "object" ? entry.skill_execute : null;
  const displayBuffs = Array.isArray(entry.display_buffs) ? entry.display_buffs.filter((g) => g && typeof g === "object") : [];
  const identityChanges = Array.isArray(entry.identity_changes)
    ? entry.identity_changes.filter((e) => e && typeof e === "object") : [];
  const dimensions = entry.dimensions && typeof entry.dimensions === "object" ? entry.dimensions : null;
  const items = [];
  if (ses) items.push({ label: "ses 原值 " + text(entry.execute_code), value: explainSes(ses) });
  for (const group of displayBuffs) {
    for (const item of (Array.isArray(group.items) ? group.items : [])) {
      if (item && typeof item === "object") {
        items.push({ label: "状态显示串 " + text(group.path), value: displayText(item, group) });
      }
    }
  }
  for (const event of identityChanges) items.push({ label: "身份变化 " + text(event.path), value: identityText(event) });
  // 后端每条记录都有 dimensions 容器；空容器和说明文字不算实际观察。
  // false/0 也是明确判定，不能用真值判断而隐藏它们。
  const hasDimensions = dimensions && (dimensions.ses !== null && dimensions.ses !== undefined ||
    (Array.isArray(dimensions.targets) ? dimensions.targets : []).some((target) => target &&
      ["isse", "ishit", "isIm"].some((key) => target[key] !== null && target[key] !== undefined)));
  if (hasDimensions) items.push({ label: "判定维度", value: dimensionsText(dimensions) });
  return {
    record: entry.record === undefined ? null : entry.record,
    path: typeof entry.path === "string" ? entry.path : "",
    unit: typeof entry.unit === "string" ? entry.unit : "",
    kind: typeof entry.kind === "string" ? entry.kind : "",
    skillId: entry.skill_id === undefined ? null : entry.skill_id,
    executeCode: entry.execute_code === undefined ? null : entry.execute_code,
    ses, displayBuffs, identityChanges, dimensions, items,
    hasItems: items.length > 0,
  };
}

// replay JSON → 诊断行。旧 JSON 没有 protocol_diagnostics 时返回空结果（不报错、不刷冗余行）。
export function buildDiagnostics(data) {
  const source = data && typeof data.protocol_diagnostics === "object" && data.protocol_diagnostics !== null
    ? data.protocol_diagnostics : null;
  const raw = source && Array.isArray(source.records) ? source.records : [];
  const records = raw.filter((r) => r && typeof r === "object").map(normalizeRecord);
  const shown = records.filter((r) => r.hasItems);
  return {
    available: !!source,
    records, shown,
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
export function diagnosticDetail(rec, located) {
  const out = {
    "记录": rec.record, "path": rec.path || "—", "单位": rec.unit || "未定位",
    "技能号": rec.skillId, "ses 原值": rec.executeCode,
    "ses 解释": explainSes(rec.ses),
    "定位": located ? "已定位到日志" : "未定位：日志里没有该记录（旧版或日志被截断）",
  };
  rec.displayBuffs.forEach((group, i) => {
    group.items.forEach((item, j) => {
      out["状态显示串 " + (i + 1) + "-" + (j + 1)] = text(group.path) + "：" + displayText(item, group);
    });
  });
  rec.identityChanges.forEach((event, i) => {
    out["身份变化 " + (i + 1)] = identityText(event);
  });
  if (rec.dimensions) out["判定维度"] = dimensionsText(rec.dimensions);
  return out;
}

// 渲染诊断区块：点一条记录用 options.locate(record) 定位（返回 log 下标，-1 表示未定位）
export function renderDiagnostics(container, built, options) {
  const opt = options || {};
  const nameOf = opt.nameOf || ((uid) => uid);
  const nodes = [el("div", { class: "muted" }, built.label + "。" + built.note)];
  if (!built.available) {
    // 旧版 replay.json：只留一行说明，不刷逐条空行
    return fill(container, nodes);
  }
  if (built.skillExecuteSource) {
    nodes.push(el("div", { class: "muted" }, "SkillExecuteXML：" + built.skillExecuteSource));
  }
  if (built.empty) {
    nodes.push(el("div", { class: "muted" }, "本场没有可显示的协议诊断（没有 ses、状态显示串与身份变化）"));
    return fill(container, nodes);
  }
  nodes.push(el("div", { class: "muted" }, "带诊断的记录 " + built.shown.length + " / " + built.records.length +
    "　" + built.dimensionsNote));
  for (const rec of built.shown) {
    const located = typeof opt.locate === "function" ? opt.locate(rec.record) : -1;
    nodes.push(el("div", { class: "diag" + (located >= 0 ? "" : " unlocated"),
      onclick: opt.onSelect ? () => opt.onSelect(rec, located) : null },
      el("div", { class: "diag-head" }, "#" + text(rec.record) + "　" + text(nameOf(rec.unit)) +
        (rec.skillId === null || rec.skillId === undefined ? "" : "　技能 " + text(rec.skillId)) +
        (located >= 0 ? "" : "　未定位")),
      ...rec.items.map((item) => el("div", { class: "diag-line" },
        el("span", { class: "muted" }, item.label + "："), item.value))));
  }
  return fill(container, nodes);
}
