// 3×3 布阵格子：我方第 1 纵列在右、敌方在左（镜像），格子编号显示为 slot+1。
// 同时提供本页共用的拖拽协议：HTML5 drag 事件（鼠标）+ 指针事件（触屏），落点按格子的 data-team/data-slot 判定。
import { el, shortName } from "../util.js";
import { WHITEBOARD_RACE } from "./consts.js";
import { gridSlot, occupantsAt } from "./side.js";
import { api } from "../api.js";

const LINK_BADGE = { 契约: "契", 召唤: "召", 神使: "神", 天觉召唤: "觉", 书灵: "书" };
export async function carryOccupants(side, slot) {
  const occ = occupantsAt(side, slot);
  for (const unit of occ) {
    if (unit.role !== "link" || Number(unit.entry.ar) !== 2) continue;
    try {
      const info = await api.carry(unit.entry.r);
      const hit = (info.candidates || []).find((c) => (c.races || []).includes(unit.race));
      unit.kind = hit ? hit.kind : "未登记携带";
    } catch (_) { unit.kind = "携带关系未知"; }
  }
  return occ;
}
const carryHint = (kind) => kind === "天觉召唤" ? "待召唤：开战时有[龙尊权能]才召唤到编号最大的空格"
  : kind === "书灵" ? "书灵给主人提供效果，不上场" : kind;
export const DRAG_MIME = "application/x-aoqi-sim";
const DRAG_THRESHOLD = 8;      // 触屏：移动超过这么多像素才算拖拽，否则算点击

// 当前拖拽载荷：HTML5 drag 的 dataTransfer 在 dragover 阶段读不到数据，用模块内变量兜底
let payload = null;
export const setDragPayload = (p) => { payload = p; };
export const getDragPayload = () => payload;
export const clearDragPayload = () => { payload = null; };

function cellInfo(cell) {
  if (!cell) return null;
  return { team: Number(cell.dataset.team), slot: Number(cell.dataset.slot) };
}

function cellAt(x, y) {
  const node = document.elementFromPoint(x, y);
  return node && node.closest ? node.closest(".sim-cell") : null;
}

// 指针（触屏/触控板）拖拽：按下后移动超过阈值开始拖，抬起时找落点交给 onDrop。
// 没超过阈值就什么都不做，让浏览器照常派发 click（保留「点击选取」入口）。
export function startPointerDrag(ev, data, opts) {
  const o = opts || {};
  if (!ev || ev.button > 0) return;
  const startX = ev.clientX, startY = ev.clientY;
  let ghost = null, active = false, lastCell = null;
  const move = (e) => {
    if (!active) {
      if (Math.abs(e.clientX - startX) < DRAG_THRESHOLD && Math.abs(e.clientY - startY) < DRAG_THRESHOLD) return;
      active = true;
      ghost = el("div", { class: "sim-drag-ghost" }, String(data && data.label ? data.label : "拖动中…"));
      document.body.append(ghost);
      document.body.classList.add("sim-dragging");
    }
    if (ghost) { ghost.style.left = e.clientX + "px"; ghost.style.top = e.clientY + "px"; }
    const cell = cellAt(e.clientX, e.clientY);
    if (cell !== lastCell) {
      if (lastCell) lastCell.classList.remove("drop-hover");
      lastCell = cell;
      if (cell) cell.classList.add("drop-hover");
    }
    if (e.cancelable) e.preventDefault();
  };
  const up = (e) => {
    document.removeEventListener("pointermove", move);
    document.removeEventListener("pointerup", up);
    document.removeEventListener("pointercancel", cancel);
    if (ghost) ghost.remove();
    document.body.classList.remove("sim-dragging");
    if (lastCell) lastCell.classList.remove("drop-hover");
    if (active) {
      const info = cellInfo(lastCell) || cellInfo(cellAt(e.clientX, e.clientY));
      // 落点回调统一只传**格号数字**（与 HTML5 drop 的 o.onDropTo(slot, data) 同一口径），
      // 不把 {team, slot} 对象混进去：编辑器按数字格号选目标，混用会报「目标格号不合法」。
      if (info && o.onDrop) o.onDrop(info.slot, data);
    }
  };
  const cancel = () => {
    document.removeEventListener("pointermove", move);
    document.removeEventListener("pointerup", up);
    document.removeEventListener("pointercancel", cancel);
    if (ghost) ghost.remove();
    document.body.classList.remove("sim-dragging");
    if (lastCell) lastCell.classList.remove("drop-hover");
  };
  document.addEventListener("pointermove", move, { passive: false });
  document.addEventListener("pointerup", up);
  document.addEventListener("pointercancel", cancel);
}

// 把一段 DOM 变成可拖拽项：鼠标走 HTML5 drag，触屏走指针事件；两者都只提供载荷，不在这里改阵容。
// opts.touchHandle：触屏只认这个选择器命中的区域（列表项用，保证手指滑动列表仍能滚动页面）。
export function makeDraggable(node, data, opts) {
  const o = opts || {};
  node.draggable = true;
  node.addEventListener("dragstart", (e) => {
    setDragPayload(data);
    try { e.dataTransfer.setData(DRAG_MIME, JSON.stringify(data)); e.dataTransfer.effectAllowed = "move"; } catch (err) { /* 老浏览器 */ }
    node.classList.add("dragging");
  });
  node.addEventListener("dragend", () => { node.classList.remove("dragging"); clearDragPayload(); });
  node.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse") return;                     // 鼠标交给 HTML5 drag
    if (o.touchHandle && !(e.target.closest && e.target.closest(o.touchHandle))) return;
    startPointerDrag(e, data, { onDrop: o.onDrop });
  });
  return node;
}

// 长文本可点击展开（P05）：截断的选中内容不能只靠 hover，触屏也要能读全。
// 不传 text 时，展开内容跟随当前选中项（下拉换选项后自动更新）。
// 注意：`el("select", {id, name, ...})` 的 id/name 是 HTML 属性，包一层 div 后 `<label for>` 会失效，
// 所以这里把原 select 上的 id/name 显式复制到外层容器（调用方给 select 传的 id 仍留着，两者都能命中）。
export function longTextSelect(select, text) {
  const box = el("div", { class: "long-text" });
  if (select && select.id) box.id = select.id + "-box";
  if (select && select.name) box.setAttribute("data-name", select.name);
  const dynamic = text === undefined || text === null;
  const full = el("div", { class: "long-text-full" }, dynamic ? selectedOptionText(select) : String(text));
  if (dynamic) select.addEventListener("change", () => { full.textContent = selectedOptionText(select); });
  box.append(select, el("button", { class: "long-text-toggle", type: "button", title: "查看完整内容",
    onclick: () => box.classList.toggle("open") }, "…"), full);
  return box;
}

export const selectedOptionText = (select) => {
  const opt = select && select.options && select.options[select.selectedIndex];
  return opt ? opt.textContent : "";
};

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
      const cell = el("div", {
        class: cls.join(" "), "data-team": team, "data-slot": slot,
        onclick: o.onCell ? () => o.onCell(slot) : null,
        ondragover: (e) => {
          if (!o.onDropTo) return;
          const types = e.dataTransfer && e.dataTransfer.types ? Array.from(e.dataTransfer.types) : [];
          if (!types.includes(DRAG_MIME) && !getDragPayload()) return;
          e.preventDefault();
          cell.classList.add("drop-hover");
        },
        ondragleave: () => cell.classList.remove("drop-hover"),
        ondrop: (e) => {
          cell.classList.remove("drop-hover");
          if (!o.onDropTo) return;
          e.preventDefault();
          let data = getDragPayload();
          try { if (!data) data = JSON.parse(e.dataTransfer.getData(DRAG_MIME) || "null"); } catch (err) { data = null; }
          clearDragPayload();
          if (data) o.onDropTo(slot, data);
        },
      },
        el("span", { class: "slotno" }, String(slot + 1)),
        occ.map((u) => {
          const label = u.race === WHITEBOARD_RACE ? "白板精英" : shortName(names[u.race] || String(u.race));
          const row2 = el("div", { class: "sim-unit", title: label },
            el("span", { class: "unit-name" }, label),
            u.race === WHITEBOARD_RACE ? el("span", { class: "badge" }, "白") : null,
            u.role === "link" ? el("span", { class: "badge" }, LINK_BADGE[u.kind] || "关") : null);
          if (u.role === "link" && Number(u.entry.ar) === 2) {
            const badge = row2.lastChild || row2.childNodes[row2.childNodes.length - 1];
            badge.textContent = "关";
            carryOccupants(side, slot).then((items) => {
              const found = items.find((x) => x.role === "link" && x.race === u.race);
              if (found) { badge.textContent = LINK_BADGE[found.kind] || "关"; row2.title = label + "：" + carryHint(found.kind); }
            });
          }
          // 主精灵整格可拖；独立占格的契约/召唤兽也允许拖到空格；神使与主人同格，拖它会明确拒绝
          if (u.role === "main") {
            makeDraggable(row2, { kind: "cell", team, slot, role: "main", race: u.race, label }, { onDrop: o.onDropTo });
          } else {
            makeDraggable(row2, { kind: "cell", team, slot, role: "link", kind2: u.kind, race: u.race, label }, { onDrop: o.onDropTo });
          }
          return row2;
        }));
      g.append(cell);
    }
  }
  return g;
}
