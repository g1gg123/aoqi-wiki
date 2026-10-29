// 时间轴：按战报记录分组（旧版无 record 时按大回合/完整回合分组），只渲染当前记录前后各 2 组
import { el, keyActivate } from "./util.js";
import { summarize } from "./state.js";

const WINDOW = 2;

function groupKey(e, legacy) {
  if (!legacy) return e.record === null || e.record === undefined ? "开战前" : "记录 " + e.record;
  return "大回合 " + (e.round ?? "?") + " · 完整回合 " + (e.turn ?? "?");
}

export function createTimeline(container, log, nameOf, opts) {
  const legacy = !!opts.legacy;
  const groups = [];                                 // [{key, head, indices: []}]
  const groupOf = [];
  log.forEach((e, i) => {
    const key = groupKey(e, legacy);
    if (!groups.length || groups[groups.length - 1].key !== key) {
      groups.push({ key, head: key + "　大回合 " + (e.round ?? "?") + " · 完整回合 " + (e.turn ?? "?"), indices: [] });
    }
    groups[groups.length - 1].indices.push(i);
    groupOf[i] = groups.length - 1;
  });
  let current = log.length ? 0 : -1;
  const hidden = opts.hidden || new Set();
  const visible = (i) => !hidden.has(log[i].type);
  // 复选框列表 = 原有 5 项 ∪ 调用方传入的隐藏项（顺序：原有 5 项在前，其余按传入顺序追加）——
  // 模拟回放传入的记录边界标记因此可以取消隐藏；查看器真实重放的行为不变
  const DEFAULT_FILTERS = ["计数", "同步", "阵营资源", "效果", "通灵预测"];
  const filterItems = DEFAULT_FILTERS.concat([...hidden].filter((t) => !DEFAULT_FILTERS.includes(t)));

  const slider = el("input", { type: "range", min: 0, max: Math.max(0, groups.length - 1), value: 0,
    oninput: (ev) => select(groups[Number(ev.target.value)].indices[0]) });
  const filters = el("span", { class: "muted" }, "隐藏：",
    filterItems.map((t) => el("label", {},
      el("input", { type: "checkbox", checked: hidden.has(t), onchange: (ev) => {
        if (ev.target.checked) hidden.add(t); else hidden.delete(t);
        draw();
      } }), t + " ")));
  const list = el("div", { class: "timeline" });

  function step(delta) {
    let i = current;
    do { i += delta; } while (i >= 0 && i < log.length && !visible(i));
    if (i >= 0 && i < log.length) select(i);
  }
  function jump(delta) {
    const g = Math.max(0, Math.min(groups.length - 1, groupOf[current] + delta));
    select(groups[g].indices[0]);
  }
  const controls = el("div", { class: "controls" },
    el("button", { onclick: () => jump(-1), title: "上一记录（Shift+←）" }, "⏮"),
    el("button", { onclick: () => step(-1), title: "上一事件（←）" }, "◀"),
    slider,
    el("button", { onclick: () => step(1), title: "下一事件（→）" }, "▶"),
    el("button", { onclick: () => jump(1), title: "下一记录（Shift+→）" }, "⏭"));

  function draw() {
    if (current < 0) { list.replaceChildren(el("div", { class: "muted" }, "没有日志")); return; }
    const g = groupOf[current];
    slider.value = g;
    const nodes = [];
    for (let k = Math.max(0, g - WINDOW); k <= Math.min(groups.length - 1, g + WINDOW); k++) {
      nodes.push(el("div", { class: "group-head" }, groups[k].head));
      for (const i of groups[k].indices) {
        if (!visible(i) && i !== current) continue;
        const cls = ["event"];
        if (i === current) cls.push("selected");
        if (opts.flagged && opts.flagged(i)) cls.push("flag");
        const text = summarize(log[i], nameOf);
        nodes.push(el("div", { class: cls.join(" "), "data-i": i, onclick: () => select(i),
          ...keyActivate(() => select(i), text) }, text));
      }
    }
    list.replaceChildren(...nodes);
    const sel = list.querySelector(".event.selected");
    if (sel) sel.scrollIntoView({ block: "nearest" });
  }

  function select(i) {
    if (i < 0 || i >= log.length) return;
    current = i;
    draw();
    if (opts.onSelect) opts.onSelect(i);
  }

  document.addEventListener("keydown", (ev) => {
    if (!container.isConnected || ev.target.tagName === "INPUT") return;
    if (ev.key === "ArrowLeft") { ev.shiftKey ? jump(-1) : step(-1); ev.preventDefault(); }
    if (ev.key === "ArrowRight") { ev.shiftKey ? jump(1) : step(1); ev.preventDefault(); }
  });

  container.replaceChildren(controls, filters, list);
  draw();
  return { select, current: () => current, redraw: draw };
}
