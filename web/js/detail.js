// 详情面板：伤害事件的乘区明细、其他事件或差异的键值对、单位当前局面、协议诊断记录
import { el, fmt } from "./util.js";
import { diagnosticDetail, OBSERVATION_LABEL } from "./diagnostics.js";

function cell(v) {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return fmt(Math.abs(v) < 100 && !Number.isInteger(v) ? Number(v.toFixed(4)) : v);
  if (Array.isArray(v)) return v.map((x) => (typeof x === "object" ? JSON.stringify(x) : cell(x))).join("，");
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

function kvTable(obj, skip) {
  const rows = Object.entries(obj || {}).filter(([k]) => !(skip || []).includes(k)).flatMap(([k, v]) => {
    if (v && typeof v === "object" && !Array.isArray(v)) {
      return Object.entries(v).map(([k2, v2]) => el("tr", {}, el("td", {}, k + "." + k2), el("td", {}, cell(v2))));
    }
    return [el("tr", {}, el("td", {}, k), el("td", {}, cell(v)))];
  });
  return el("table", {}, rows);
}

export function renderDetail(container, item) {
  if (!item) { container.replaceChildren(el("div", { class: "muted" }, "点差异、事件或单位查看详情")); return; }
  const { kind, data, sample } = item;
  const parts = [];
  if (kind === "diagnostics" && data) {
    // 协议诊断：战报观察的键值明细（包含定位说明按 mode 展现、攻击明细与状态批次；未知字符串一律当文本显示）
    parts.push(el("h3", {}, "协议诊断（" + OBSERVATION_LABEL + "）"),
      kvTable(diagnosticDetail(data, item.located, item.names)));
  } else if (kind === "event" && data.type === "伤害") {
    const ratio = data.predicted ? (data.value / data.predicted).toFixed(4) : "—";
    parts.push(el("h3", {}, "伤害"),
      el("table", {},
        el("tr", {}, el("td", {}, "实际"), el("td", {}, fmt(data.value))),
        el("tr", {}, el("td", {}, "预测"), el("td", {}, fmt(data.predicted))),
        el("tr", {}, el("td", {}, "比值"), el("td", {}, ratio)),
        el("tr", {}, el("td", {}, "区间"), el("td", {}, data.range ? fmt(data.range[0]) + " ～ " + fmt(data.range[1]) : "—")),
        el("tr", {}, el("td", {}, "暴击 / 格挡"), el("td", {}, (data.critical ? "暴击" : "非暴击") + " / " + (data.block ? "格挡" : "未格挡")))),
      el("h3", {}, "说明"), el("ul", {}, (data.notes || []).map((n) => el("li", {}, n))),
      el("h3", {}, "乘区明细"), kvTable(data.components || {}));
    if (sample) parts.push(el("h3", {}, "样本"), kvTable({ skip: sample.skip, kill_unscaled: sample.kill_unscaled }));
  } else if (kind === "unit") {
    parts.push(el("h3", {}, data.name + "（" + data.uid + "）"),
      kvTable({ 生命: data.hp, 生命上限: data.maxHp, 灵盾: data.shield, 气势: data.vigour, 存活: data.alive ? "是" : "否",
        格子: data.slot === null ? "未知" : data.slot + 1, raceId: data.race_id }),
      el("h3", {}, "状态（份数）"), kvTable(data.statuses),
      el("h3", {}, "计数"), kvTable(data.counters));
  } else {
    parts.push(el("h3", {}, kind === "diff" ? "差异" : "事件"), kvTable(data));
  }
  container.replaceChildren(...parts);
}
