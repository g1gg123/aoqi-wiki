// 九宫格：横排 = slot % 3（第 0 横排在上），纵列 = slot // 3（第 1 纵列 = 0/1/2 格，最靠近敌方）。
// 我方第 1 纵列在最右（靠中线），敌方第 1 纵列在最左（镜像）。
//
// 视觉：游戏化布阵舞台（深蓝暗框格 + 金线舞台 + 头像/图标）。**语义一个字都没改**：
// team 0/1 镜像、slot 编号、同格多单位、死亡、出手者/目标高亮、未定位单位全部照旧；
// 头像/属性/职业图标是**增量装饰**，名称与生命/灵盾/气势文本一条都不删（缺图时文字照样可读）。
import { el, fmt, keyActivate, shortName } from "./util.js";
import { attrIcon, avatar, jobIcon } from "./assets.js";
import { metaOf } from "./sim/meta.js";
import { ELEMENTS } from "./sim/consts.js";

const CONTRACT_KINDS = { "契约": "契", "召唤": "召", "神使": "神" };

function unitView(u, highlight, onClick, metaTable) {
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
  // 元信息（属性/职业）只在调用方给了图鉴索引时才有；属性编号单位本身带（输入 units 的 element），
  // 所以缺图鉴索引时属性图标照样能显示，职业图标退回文字/不显示，绝不猜。
  const meta = metaTable && u.race_id !== undefined && u.race_id !== null
    ? metaOf(metaTable, u.race_id, { fallbackName: u.name }) : null;
  // 战斗单位的 u.element（含元素技/幻元技及战斗中属性变化）优先于图鉴静态属性
  const unitElId = u.element !== undefined && u.element !== null && u.element !== "" && Number.isFinite(Number(u.element))
    ? Number(u.element) : null;
  const elementId = unitElId !== null
    ? unitElId
    : (meta && meta.element_id !== null && meta.element_id !== undefined ? meta.element_id : null);
  const elementName = ELEMENTS[String(elementId)]
    || (meta && meta.element_id === elementId ? meta.element : null)
    || null;
  const eleChanged = !!(meta && meta.element_id != null && elementId != null && Number(meta.element_id) !== Number(elementId));
  const attrTitle = eleChanged
    ? ("属性：" + (elementName || elementId) + "（原" + (meta.element || ELEMENTS[String(meta.element_id)] || meta.element_id) + "）")
    : null;
  const icons = (elementId !== null || meta)
    ? el("div", { class: "unit-icons" },
      attrIcon(elementId, elementName, { title: attrTitle, className: eleChanged ? "asset-attr-override" : "" }),
      jobIcon(meta))
    : null;
  // 卡片窄，数字行可能被省略号截断：完整数值放进 title，信息不丢
  const fullTitle = shortName(u.name) + "　生命 " + fmt(Math.round(u.hp)) + " / " + fmt(Math.round(u.maxHp || 0))
    + (u.shield > 0 ? "　灵盾 " + fmt(Math.round(u.shield)) : "")
    + "　气势 " + fmt(u.vigour) + (statusCount ? "　状态 " + statusCount + " 份" : "")
    + "（" + u.uid + "）";
  return el("div", { class: cls.join(" "), title: fullTitle,
    onclick: () => onClick && onClick(u.uid),
    ...keyActivate(() => onClick && onClick(u.uid), fullTitle) },
    // 第一行：头像 + 名称 + 身份徽标；数值行在下面**占满整格宽度**（格宽只有一百来像素，
    // 数值跟着头像缩进就会被省略号吃掉，这里既保住头像也保住完整数字）
    el("div", { class: "unit-head" },
      // 头像优先按官方 faceId（战报单位若带 face_id）换算，其次 raceId；缺图时文字占位。
      avatar({ raceId: u.race_id, faceId: u.face_id, name: u.name, elementId, size: "small" }),
      el("div", { class: "unit-name" }, shortName(u.name), badges)),
    el("div", { class: "hpbar", title: "生命 " + Math.round(u.hp) + " / " + Math.round(u.maxHp || 0) },
      el("i", { style: "width:" + (ratio * 100).toFixed(1) + "%" })),
    el("div", { class: "unit-stat" }, "生命 " + fmt(Math.round(u.hp))),
    u.shield > 0 ? el("div", { class: "unit-stat shield" }, "灵盾 " + fmt(Math.round(u.shield))) : null,
    el("div", { class: "unit-stat" }, "气势 " + fmt(u.vigour) + (statusCount ? "　状态 " + statusCount : "")),
    icons);
}

function grid(state, team, highlight, onClick, metaTable, label) {
  const g = el("div", { class: "board", role: "group", "aria-label": label });
  for (let row = 0; row < 3; row++) {
    for (let k = 0; k < 3; k++) {
      const column = team === 0 ? 2 - k : k;           // 画面上第 k 列对应的纵列
      const slot = column * 3 + row;
      const cell = el("div", { class: "cell" }, el("span", { class: "slotno" }, String(slot + 1)));
      Object.values(state.units).filter((u) => u.team === team && u.slot === slot)
        .forEach((u) => cell.append(unitView(u, highlight, onClick, metaTable)));
      g.append(cell);
    }
  }
  return g;
}

// opts.meta（可选）= {raceId: metaFromPet(...)} 图鉴元信息索引；缺省时只显示头像占位与文本。
export function renderBoard(container, state, highlight, onUnitClick, opts) {
  const o = opts || {};
  const res = (team) => Object.entries(state.resources[team] || {}).map(([k, v]) => k + " " + fmt(v)).join("　") || "—";
  const unplaced = state.unplaced.map((uid) => state.units[uid]).filter((u) => u && u.slot === null);
  // replaceChildren 会把 null 插成文字「null」，先滤掉空项
  container.replaceChildren(...[
    el("div", { class: "boards" },
      el("div", {}, el("div", { class: "muted" }, "我方（阵营 0）"),
        grid(state, 0, highlight, onUnitClick, o.meta, "我方九宫格")),
      el("div", {}, el("div", { class: "muted" }, "敌方（阵营 1）"),
        grid(state, 1, highlight, onUnitClick, o.meta, "敌方九宫格"))),
    el("div", { class: "resources" }, el("span", {}, "我方资源：" + res(0)), el("span", {}, "敌方资源：" + res(1))),
    unplaced.length ? el("div", { class: "muted" }, "未定位单位：",
      unplaced.map((u) => unitView(u, highlight, onUnitClick, o.meta))) : null,
    el("div", { class: "muted" }, "状态只显示份数（近似：事件不带层数与剩余时长）")].filter(Boolean));
}
