// 3×3 布阵格子：我方第 1 纵列在右、敌方在左（镜像），格子编号显示为 slot+1。
// 同时提供本页共用的拖拽协议：HTML5 drag 事件（鼠标）+ 指针事件（触屏）。
// 落点统一由 onDropTarget(target, data) 上报，target 是格号数字或 DROP_ZONE（下阵区）——
// 鼠标与触屏走**同一个**回调口径，两种输入的操作语义完全一致（规格第 4 节）。
import { el, shortName } from "../util.js";
import { attrIcon, avatar, jobIcons } from "../assets.js";
import { DROP_ZONE, ELEMENTS, WHITEBOARD_RACE } from "./consts.js";
import { elementIdOf, gridSlot, occupantsAt } from "./side.js";
import { api } from "../api.js";
import { elementLine, metaForUnit, metaOf, specialLabels, specialLine, specialText } from "./meta.js";

// 落点口径（格号数字 / 下阵区）与 side.applyDrop 共用同一份常量，调用方从任一处导入都对
export { DROP_ZONE };

// 身份徽标：与职业分开显示（规格 §3.1 第 5 条），名称保留当前实际单位名称
const LINK_BADGE = { 契约: "契约", 召唤: "召唤", 神使: "神使", 天觉召唤: "天觉召唤", 书灵: "书灵" };
const LINK_SHORT = { 契约: "契", 召唤: "召", 神使: "神", 天觉召唤: "觉", 书灵: "书" };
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

function suppressDragClick(pointerId) {
  let timer;
  const clear = () => {
    clearTimeout(timer);
    document.removeEventListener("click", click, true);
    document.removeEventListener("pointerdown", clear, true);
  };
  const click = (e) => {
    // 键盘激活或另一根手指的点击不属于本次拖拽。
    if (e.detail === 0 || (e.pointerId !== undefined && pointerId !== undefined && e.pointerId !== pointerId)) return;
    e.preventDefault();
    e.stopImmediatePropagation();
    clear();
  };
  document.addEventListener("click", click, true);
  document.addEventListener("pointerdown", clear, true);
  timer = setTimeout(clear, 800);
}

// 当前拖拽载荷：HTML5 drag 的 dataTransfer 在 dragover 阶段读不到数据，用模块内变量兜底
let payload = null;
export const setDragPayload = (p) => { payload = p; };
export const getDragPayload = () => payload;
export const clearDragPayload = () => { payload = null; };

function cellInfo(cell) {
  if (!cell) return null;
  return { team: Number(cell.dataset.team), slot: Number(cell.dataset.slot) };
}

function nodeAt(x, y) {
  if (typeof document === "undefined" || typeof document.elementFromPoint !== "function") return null;
  const node = document.elementFromPoint(x, y);
  return node && node.closest ? (node.closest(".sim-cell") || node.closest(".sim-dropzone")) : null;
}

// 落点节点（`.sim-cell` 或下阵区 `.sim-dropzone`）→ 上报给编辑器的 target（格号数字或 DROP_ZONE）
function dropTargetOf(node) {
  if (!node || !node.closest) return null;
  const zone = node.closest(".sim-dropzone");
  if (zone) return DROP_ZONE;
  const info = cellInfo(node.closest(".sim-cell"));
  return info ? info.slot : null;
}

function dropAt(x, y, opts) {
  const at = (opts && opts.dropTargetAt) || ((px, py) => dropTargetOf(nodeAt(px, py)));
  return at(x, y);
}

// 指针（触屏/触控板）拖拽：按下后移动超过阈值开始拖，抬起时找落点交给 onDropTarget。
// 没超过阈值就什么都不做，让浏览器照常派发 click（保留「点击选取」入口）。
// 只认**同一根手指**的 pointerId：另一根手指的 pointerup/pointercancel 不会结束当前拖拽。
export function startPointerDrag(ev, data, opts) {
  const o = opts || {};
  if (!ev || ev.button > 0) return;
  const pointerId = ev.pointerId;
  const samePointer = (e) => pointerId === undefined || e.pointerId === undefined || e.pointerId === pointerId;
  const startX = ev.clientX, startY = ev.clientY;
  let ghost = null, active = false, lastNode = null;
  const markHover = (node) => {
    if (node === lastNode) return;
    if (lastNode) lastNode.classList.remove("drop-hover");
    lastNode = node;
    if (node) node.classList.add("drop-hover");
  };
  const nodeAt = (x, y) => {
    if (o.dropNodeAt) return o.dropNodeAt(x, y);
    const node = document.elementFromPoint(x, y);
    return node && node.closest ? (node.closest(".sim-cell") || node.closest(".sim-dropzone")) : null;
  };
  const move = (e) => {
    if (!samePointer(e)) return;
    if (!active) {
      if (Math.abs(e.clientX - startX) < DRAG_THRESHOLD && Math.abs(e.clientY - startY) < DRAG_THRESHOLD) return;
      active = true;
      ghost = el("div", { class: "sim-drag-ghost" }, String(data && data.label ? data.label : "拖动中…"));
      document.body.append(ghost);
      document.body.classList.add("sim-dragging");
    }
    if (ghost) { ghost.style.left = e.clientX + "px"; ghost.style.top = e.clientY + "px"; }
    markHover(nodeAt(e.clientX, e.clientY));
    if (e.cancelable) e.preventDefault();
  };
  const stop = () => {
    document.removeEventListener("pointermove", move);
    document.removeEventListener("pointerup", up);
    document.removeEventListener("pointercancel", cancel);
    if (ghost) ghost.remove();
    document.body.classList.remove("sim-dragging");
    markHover(null);
    clearDragPayload();                       // 触屏也要清载荷，否则残留的载荷会干扰下一次 dragover
  };
  const up = (e) => {
    if (!samePointer(e)) return;              // 另一根手指抬起：当前拖拽继续
    const target = active ? dropAt(e.clientX, e.clientY, o) : null;
    stop();
    if (active) suppressDragClick(pointerId);
    if (active && target !== null && o.onDropTarget) o.onDropTarget(target, data);
  };
  const cancel = (e) => {
    if (!samePointer(e)) return;
    stop();                                   // 取消：不删任何单位，也不改阵容
  };
  document.addEventListener("pointermove", move, { passive: false });
  document.addEventListener("pointerup", up);
  document.addEventListener("pointercancel", cancel);
}

// 把一段 DOM 变成可拖拽项：鼠标走 HTML5 drag，触屏走指针事件；两者都只提供载荷，不在这里改阵容。
// opts.touchHandle：触屏只认这个选择器命中的区域（列表项用，保证手指滑动列表仍能滚动页面）。
// 触屏拖拽必须有 touch-action: none，否则浏览器会把后续手势当页面滚动接管（pointermove 不再派发、
// 拖拽被 pointercancel 截断）。app.css 已对 .sim-unit/.sim-drag-handle 声明；这里再写内联样式兜底，
// 防止未加载 app.css 的宿主页面静默失效。
export function makeDraggable(node, data, opts) {
  const o = opts || {};
  node.draggable = true;
  if (o.touchHandle) {
    for (const handle of node.querySelectorAll(o.touchHandle)) handle.style.touchAction = "none";
    // 触屏从手柄开始的手势：只靠 touch-action 仍会被浏览器在出滑动区后接管（pointercancel，
    // 之后 pointermove 不再派发，拖拽悄悄丢失）；对 touchstart preventDefault 才能真正保住手势。
    // 只在手柄区域阻止——行内其余位置的点按照常派发 click（保留点击上阵），整行也仍能滚动页面。
    node.addEventListener("touchstart", (e) => {
      if (e.target && e.target.closest && e.target.closest(o.touchHandle)) e.preventDefault();
    }, { passive: false });
  } else {
    node.style.touchAction = "none";
  }
  node.addEventListener("dragstart", (e) => {
    // 整格与格内单位行都能起拖，事件冒泡时这两个处理按「先行后格」依次执行：
    // 行已经写好载荷时（keepRowPayload）不能再用整格的载荷覆盖它。
    if (o.keepRowPayload && getDragPayload()) return;
    setDragPayload(data);
    try { e.dataTransfer.setData(DRAG_MIME, JSON.stringify(data)); e.dataTransfer.effectAllowed = "move"; } catch (err) { /* 老浏览器 */ }
    node.classList.add("dragging");
  });
  node.addEventListener("dragend", () => { node.classList.remove("dragging"); clearDragPayload(); });
  node.addEventListener("pointerdown", (e) => {
    if (e.pointerType === "mouse") return;                     // 鼠标交给 HTML5 drag
    // 单位行已处理本次触屏拖拽，冒泡至整格时不能再启动主精灵拖拽。
    if (o.keepRowPayload && e.target && e.target.closest && e.target.closest(".sim-unit")) return;
    if (o.touchHandle && !(e.target.closest && e.target.closest(o.touchHandle))) return;
    startPointerDrag(e, data, { onDropTarget: o.onDropTarget, dropTargetAt: o.dropTargetAt, dropNodeAt: o.dropNodeAt });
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
  const hlSummon = new Set(((o.highlights && o.highlights.summon) || []).map(Number));
  const hlEffect = new Set(((o.highlights && o.highlights.effect) || []).map(Number));
  const g = el("div", { class: "sim-grid " + (o.size === "large" ? "sim-grid-large" : "sim-grid-small") });
  for (let row = 0; row < 3; row++) {
    for (let col = 0; col < 3; col++) {
      const slot = gridSlot(team, row, col);
      const occ = occupantsAt(side, slot);
      const cls = ["sim-cell"];
      if (o.selected === slot) cls.push("selected");
      if (hlSummon.has(slot)) cls.push("hl-summon");
      if (hlEffect.has(slot)) cls.push("hl-effect");
      if (occ.length) cls.push("occupied"); else cls.push("empty");
      const cell = el("div", {
        class: cls.join(" "), "data-team": team, "data-slot": slot,
        onclick: o.onCell ? () => o.onCell(slot) : null,
        ondragover: (e) => {
          if (!o.onDropTarget) return;
          const types = e.dataTransfer && e.dataTransfer.types ? Array.from(e.dataTransfer.types) : [];
          if (!types.includes(DRAG_MIME) && !getDragPayload()) return;
          e.preventDefault();
          cell.classList.add("drop-hover");
        },
        ondragleave: () => cell.classList.remove("drop-hover"),
        ondrop: (e) => {
          cell.classList.remove("drop-hover");
          if (!o.onDropTarget) return;
          e.preventDefault();
          const data = dropPayload(e);
          if (data) o.onDropTarget(slot, data);
        },
      },
        el("span", { class: "slotno" }, String(slot + 1)),
        occ.map((u, uIdx) => {
          const label = u.race === WHITEBOARD_RACE ? "白板精英" : shortName(names[u.race] || String(u.race));
          const meta = metaForUnit(o.meta, u, side, { names, fallbackName: label,
            from: u.race === WHITEBOARD_RACE ? "白板精英（图鉴无记录）" : "缺少图鉴资料" });
          const fullName = (meta && meta.name) ? shortName(meta.name) : label;
          const override = (uIdx === 0 && o.elementOverrides) ? o.elementOverrides[slot] : null;
          const eleText = override ? elementLine(meta, override) : elementLine(meta);
          const hasOverride = !!(override && (override.name || override.element_id != null || override.element != null));
          const effectiveElementName = hasOverride
            ? (override.name || ELEMENTS[String(override.element_id ?? override.element)] || (meta ? meta.element : null))
            : (meta ? meta.element : null);
          const effectiveElementId = hasOverride
            ? elementIdOf(override.element_id ?? override.element, effectiveElementName)
            : (meta ? meta.element_id : null);
          const eleChanged = hasOverride && !!effectiveElementName
            && (!meta || !meta.element || effectiveElementName !== meta.element);
          const attrTitle = eleChanged
            ? ("属性：" + effectiveElementName + "（" + (override.source || "幻元")
              + "，原" + (meta && meta.element ? meta.element : "未知") + "）")
            : null;
          const title = (meta && meta.name ? meta.name : label) + "　" + eleText
            + "　" + specialText(meta);
          const small = o.size !== "large";
          const linkBadge = u.role === "link"
            ? el("span", { class: "badge" }, (small ? LINK_SHORT : LINK_BADGE)[u.kind] || "关联") : null;
          // 形态徽标（特殊精灵的自由切换形态）：组内多于 1 个形态时才标，单形态不加噪声
          const forms = (meta && Array.isArray(meta.forms)) ? meta.forms : [];
          const formPos = forms.findIndex((item) => Number(item.race_id) === Number(u.race));
          const formBadge = meta && meta.form && forms.length > 1
            ? el("span", { class: "badge form",
              title: "形态：" + meta.form + (formPos >= 0 ? "（形态 " + (formPos + 1) + "/" + forms.length + "）" : "")
                + "　组内形态：" + forms.map((item) => item.label || item.race_id).join(" / ") }, meta.form)
            : null;
          // 属性图标独立 + 每个特殊职业/基础职业各一枚（全部按官方编号折帧取图；窄屏由 app.css 按档缩小）
          const iconSize = small ? 16 : 44;
          const icons = el("div", { class: "unit-icons" },
            attrIcon(effectiveElementId, effectiveElementName, {
              size: iconSize,
              title: attrTitle,
              className: eleChanged ? "asset-attr-override" : "",
            }),
            jobIcons(meta, { size: iconSize }));
          const body = el("div", { class: "sim-unit-body" },
            el("div", { class: "unit-name" }, fullName,
              u.race === WHITEBOARD_RACE ? el("span", { class: "badge" }, "白") : null,
              formBadge,
              linkBadge),
            el("div", { class: "unit-meta" + (small ? " compact" : "") }, eleText),
            el("div", { class: "unit-meta special" + (small ? " compact" : "") }, specialLine(meta)),
            small ? icons : null);
          const row2 = el("div", { class: "sim-unit occupied", title },
            // 头像与图标都是**增量装饰**：名称、属性/职业文字、特殊职业标签一条都不删
            avatar({ raceId: u.race, name: fullName, elementId: effectiveElementId,
              size: small ? "small" : "large" }),
            body,
            // 大格把属性/职业图标放到右上角（不再塞进底部名称条）；缩略格保持原行内布局
            small ? null : icons);
          // 特殊职业用紧凑标签（缩略格允许换行），文字名称始终在，不用图标代替
          const tags = specialLabels(meta);
          if (tags.length) {
            const tagRow = el("div", { class: "unit-tags" }, tags.map((name) => el("span", { class: "unit-tag" }, name)));
            body.append(tagRow);
          }
          if (linkBadge && Number(u.entry.ar) === 2) {
            // 身份先用 side.occupantsAt 已知的「神使」；携带表回来后再细分成 天觉召唤／书灵（不删主人）
            carryOccupants(side, slot).then((items) => {
              const found = items.find((x) => x.role === "link" && x.race === u.race);
              if (found) {
                linkBadge.textContent = (small ? LINK_SHORT : LINK_BADGE)[found.kind] || linkBadge.textContent;
                row2.title = title + "（" + carryHint(found.kind) + "）";
              }
            });
          }
          // 主精灵整格可拖；独立占格的契约/召唤兽也允许拖到空格或下阵区；
          // 神使与主人同格：拖到阵格拒绝，拖到下阵区只解除神使（不删主人）。
          const drag = {
            kind: "cell", team, slot, role: u.role === "main" ? "main" : "link",
            kind2: u.role === "main" ? undefined : u.kind, race: u.race, label: fullName,
            ownerSlot: u.ownerSlot, ownerRace: u.entry.r,
          };
          makeDraggable(row2, drag, { onDropTarget: o.onDropTarget });
          return row2;
        }));
      // 整格可拖：格子里单位行只占一行文字的高度，剩下大半个格子是空白——用户从空白处按下时
      // 浏览器不会开始拖拽（`.sim-unit` 之外的节点都不可拖），于是「拖着单位去下阵区」完全没反应。
      // 这里把整格也做成拖拽项（`makeDraggable` 统一设 draggable / touch-action，不另起一套协议），
      // 载荷是这一格的**主体行**，语义与直接拖主体行完全一致（主体 + 同格神使 + 独立契约/召唤一起走）；
      // 拖到某个关联单位的行上时，载荷已由那一行自己的 dragstart 写好，这里原样放行。
      // 没有主精灵的格（纯关联格、空格）不参与：空白区不该悄悄拖走别人的关联单位。
      // 只读棋盘（没有 onDropTarget）不设可拖，迷你棋盘保持原样。
      const main = o.onDropTarget ? occ.find((u) => u.role === "main") : null;
      if (main) {
        const mainMeta = metaOf(o.meta, main.race, { names, fallbackName: String(main.race) });
        const mainDrag = {
          kind: "cell", team, slot, role: "main", race: main.race,
          label: main.race === WHITEBOARD_RACE ? "白板精英"
            : shortName((mainMeta && mainMeta.name) || names[main.race] || String(main.race)),
        };
        makeDraggable(cell, mainDrag, { onDropTarget: o.onDropTarget, keepRowPayload: true });
      }
      g.append(cell);
    }
  }
  return g;
}

function dropPayload(e) {
  let data = getDragPayload();
  try { if (!data) data = JSON.parse(e.dataTransfer.getData(DRAG_MIME) || "null"); } catch (err) { data = null; }
  clearDragPayload();
  return data;
}

/** 「拖到这里下阵」区域（规格第 4 节）：鼠标与触屏共用同一个落点回调 onDropTarget(DROP_ZONE, data)。

 *  放在网格下方、清楚可见；拖动中高亮，拖拽结束（含取消）由各自的事件处理清理高亮与载荷。
 *  没有 onDropTarget 时（只读的首页迷你棋盘）不渲染这个区域。 */
export function renderDropZone(opts) {
  const o = opts || {};
  if (!o.onDropTarget) return null;
  const zone = el("div", { class: "sim-dropzone", title: "把阵格里的单位拖到这里下阵" },
    el("span", { class: "dropzone-title" }, "⤓ 拖到这里下阵"),
    el("span", { class: "dropzone-note" }, "主精灵会连同它的同格神使与独立契约/召唤精灵一起下阵；独立契约/召唤与同格神使只解除自己，主人保留"));
  zone.addEventListener("dragover", (e) => {
    const types = e.dataTransfer && e.dataTransfer.types ? Array.from(e.dataTransfer.types) : [];
    if (!types.includes(DRAG_MIME) && !getDragPayload()) return;
    e.preventDefault();
    zone.classList.add("drop-hover");
  });
  zone.addEventListener("dragleave", () => zone.classList.remove("drop-hover"));
  zone.addEventListener("drop", (e) => {
    zone.classList.remove("drop-hover");
    e.preventDefault();
    const data = dropPayload(e);
    if (data) o.onDropTarget(DROP_ZONE, data);
  });
  return zone;
}
