// 九宫格：横排 = slot % 3（第 0 横排在上），纵列 = slot // 3（第 1 纵列 = 0/1/2 格，最靠近敌方）。
// 我方第 1 纵列在最右（靠中线），敌方第 1 纵列在最左（镜像）。
import { el, fmt, shortName } from "./util.js";

const CONTRACT_KINDS = { "契约": "契", "召唤": "召", "神使": "神" };

function unitView(u, highlight, onClick) {
  const cls = ["unit"];
  if (!u.alive) cls.push("dead");
  if (highlight && highlight.actor === u.uid) cls.push("actor");
  if (highlight && highlight.targets && highlight.targets.has(u.uid)) cls.push("target");
  const badges = [];
  const kind = u.relation && u.relation.kind;
  if (kind && CONTRACT_KINDS[kind]) badges.push(el("span", { class: "badge" }, CONTRACT_KINDS[kind]));
  if (u.companion) badges.push(el("span", { class: "badge" }, "伴"));
  if (!u.alive) badges.push(el("span", { class: "badge" }, "亡"));
  const ratio = u.maxHp ? Math.max(0, Math.min(1, u.hp / u.maxHp)) : 0;
  const statusCount = Object.values(u.statuses).reduce((a, b) => a + b, 0);
  return el("div", { class: cls.join(" "), title: u.uid, onclick: () => onClick && onClick(u.uid) },
    el("div", {}, shortName(u.name), badges),
    el("div", { class: "hpbar" }, el("i", { style: "width:" + (ratio * 100).toFixed(1) + "%" })),
    el("div", {}, "生命 " + fmt(Math.round(u.hp))),
    u.shield > 0 ? el("div", { style: "color:var(--shield)" }, "灵盾 " + fmt(Math.round(u.shield))) : null,
    el("div", {}, "气势 " + fmt(u.vigour) + (statusCount ? "　状态 " + statusCount : "")));
}

function grid(state, team, highlight, onClick) {
  const g = el("div", { class: "board" });
  for (let row = 0; row < 3; row++) {
    for (let k = 0; k < 3; k++) {
      const column = team === 0 ? 2 - k : k;           // 画面上第 k 列对应的纵列
      const slot = column * 3 + row;
      const cell = el("div", { class: "cell" }, el("span", { class: "slotno" }, String(slot + 1)));
      Object.values(state.units).filter((u) => u.team === team && u.slot === slot)
        .forEach((u) => cell.append(unitView(u, highlight, onClick)));
      g.append(cell);
    }
  }
  return g;
}

export function renderBoard(container, state, highlight, onUnitClick) {
  const res = (team) => Object.entries(state.resources[team] || {}).map(([k, v]) => k + " " + fmt(v)).join("　") || "—";
  const unplaced = state.unplaced.map((uid) => state.units[uid]).filter((u) => u && u.slot === null);
  // replaceChildren 会把 null 插成文字「null」，先滤掉空项
  container.replaceChildren(...[
    el("div", { class: "boards" },
      el("div", {}, el("div", { class: "muted" }, "我方（阵营 0）"), grid(state, 0, highlight, onUnitClick)),
      el("div", {}, el("div", { class: "muted" }, "敌方（阵营 1）"), grid(state, 1, highlight, onUnitClick))),
    el("div", { class: "resources" }, el("span", {}, "我方资源：" + res(0)), el("span", {}, "敌方资源：" + res(1))),
    unplaced.length ? el("div", { class: "muted" }, "未定位单位：",
      unplaced.map((u) => unitView(u, highlight, onUnitClick))) : null,
    el("div", { class: "muted" }, "状态只显示份数（近似：事件不带层数与剩余时长）")].filter(Boolean));
}
