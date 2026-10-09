// 3×3 布阵格子：我方第 1 纵列在右、敌方在左（镜像），格子编号显示为 slot+1
import { el, shortName } from "../util.js";
import { WHITEBOARD_RACE } from "./consts.js";
import { gridSlot, occupantsAt } from "./side.js";

const LINK_BADGE = { 契约: "契", 召唤: "召", 神使: "神" };

export function renderGrid(team, side, opts) {
  const o = opts || {};
  const names = o.names || {};
  const g = el("div", { class: "sim-grid " + (o.size === "large" ? "sim-grid-large" : "sim-grid-small") });
  for (let row = 0; row < 3; row++) {
    for (let col = 0; col < 3; col++) {
      const slot = gridSlot(team, row, col);
      const occ = occupantsAt(side, slot);
      const cls = ["sim-cell"];
      if (o.selected === slot) cls.push("selected");
      if (!occ.length) cls.push("empty");
      const cell = el("div", { class: cls.join(" "), onclick: o.onCell ? () => o.onCell(slot) : null },
        el("span", { class: "slotno" }, String(slot + 1)),
        occ.map((u) => el("div", { class: "sim-unit" },
          u.race === WHITEBOARD_RACE ? "白板精英" : shortName(names[u.race] || String(u.race)),
          u.race === WHITEBOARD_RACE ? el("span", { class: "badge" }, "白") : null,
          u.role === "link" ? el("span", { class: "badge" }, LINK_BADGE[u.kind] || "关") : null)));
      g.append(cell);
    }
  }
  return g;
}
