// 精灵 / 白板设置面板
import { api } from "../api.js";
import { el, fill, fmt } from "../util.js";
import { ELEMENTS, WB_RANGES, WHITEBOARD_RACE } from "./consts.js";
import { removeAt, setExtra, togglePlugin } from "./side.js";
import { sideOf } from "./store.js";

const PANEL_KEYS = ["生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防", "暴击率", "防暴率", "命中率", "闪避率", "破击率", "格挡率"];

export function openModal(title, build) {
  const box = el("div", { class: "sim-modal" });
  const back = el("div", { class: "sim-modal-back", onclick: (e) => { if (e.target === back) close(); } }, box);
  function close() { back.remove(); }
  box.append(el("h3", {}, title));
  build(box, close);
  document.body.append(back);
  return close;
}

export function openUnit(team, slot, occ, onChange) {
  const isWb = occ.race === WHITEBOARD_RACE;
  openModal((isWb ? "白板精英" : "精灵设置") + "（" + (slot + 1) + " 号格）", (box, close) => {
    const body = el("div", {});
    box.append(body, el("div", { class: "controls" },
      el("button", { onclick: () => { onChange(removeAt(sideOf(team), slot)); close(); } }, "下阵"),
      el("button", { onclick: close }, "关闭")));
    if (isWb) drawWhiteboard(body, team, occ, onChange);
    else drawSpirit(body, team, occ, onChange);
  });
}

function drawWhiteboard(body, team, occ, onChange) {
  const cur = Object.assign({ "生命": 10000000, "超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
    element: "27", attack_kind: "魔" }, ((sideOf(team).extras[occ.key] || {}).whiteboard) || {});
  const commit = () => onChange(setExtra(sideOf(team), occ.key, { whiteboard: Object.assign({}, cur) }));
  for (const [k, [lo, hi]] of Object.entries(WB_RANGES)) {
    const step = k === "生命" ? 1000000 : 10000;
    const num = el("input", { type: "number", min: lo, max: hi, step, value: cur[k] });
    const rng = el("input", { type: "range", min: lo, max: hi, step, value: cur[k] });
    const set = (v) => { const n = Math.min(hi, Math.max(lo, Number(v) || lo)); cur[k] = n; num.value = n; rng.value = n; commit(); };
    num.addEventListener("change", (e) => set(e.target.value));
    rng.addEventListener("input", (e) => set(e.target.value));
    body.append(el("div", { class: "sim-slider" }, el("span", {}, k), rng, num));
  }
  body.append(el("div", { class: "controls" }, "属性：",
    el("select", { onchange: (e) => { cur.element = e.target.value; commit(); } },
      Object.entries(ELEMENTS).map(([k, v]) => el("option", { value: k, selected: cur.element === k }, v))),
    "　攻击类型：",
    ["物", "魔"].map((k) => el("label", {}, el("input", { type: "radio", name: "wbkind", checked: cur.attack_kind === k,
      onchange: () => { cur.attack_kind = k; commit(); } }), k === "物" ? "物理" : "魔法"))));
  body.append(el("div", { class: "muted" }, "生命 1000 万～10 亿，四项攻防各 10 万～300 万；开战生命另加约 5544 基础。"));
  commit();
}

async function drawSpirit(body, team, occ, onChange) {
  body.append(el("div", { class: "muted" }, "加载模板 5 面板…"));
  let preview;
  try { preview = await api.unitPreview(occ.race); } catch (err) {
    body.replaceChildren(el("div", { class: "error" }, err.message));
    return;
  }
  let library = [];
  try { library = (await api.plugins("养成")).plugins; } catch (err) { library = []; }
  const draw = () => {
    const extra = sideOf(team).extras[occ.key] || {};
    const removed = new Set(extra.plugins_remove || []);
    const added = extra.plugins_add || [];
    fill(body,
      el("table", {}, PANEL_KEYS.map((k) => el("tr", {}, el("td", {}, k), el("td", { class: "num" }, fmt(preview.panel[k]))))),
      el("h4", {}, "自动装配的养成插件（勾选＝去掉）"),
      preview.plugins.length ? preview.plugins.map((pid) => el("label", { style: "display:block" },
        el("input", { type: "checkbox", checked: removed.has(pid), onchange: () => { onChange(togglePlugin(sideOf(team), occ.key, pid, "remove")); draw(); } }), pid))
        : el("div", { class: "muted" }, "无"),
      preview.unmodeled.length ? el("div", { class: "sim-warn" }, "未建模：" + preview.unmodeled.join("、")) : null,
      el("h4", {}, "额外添加"),
      added.map((pid) => el("div", {}, pid, " ", el("a", { onclick: () => { onChange(togglePlugin(sideOf(team), occ.key, pid, "add")); draw(); } }, "×"))),
      el("select", { onchange: (e) => { if (e.target.value) { onChange(togglePlugin(sideOf(team), occ.key, e.target.value, "add")); draw(); } } },
        el("option", { value: "" }, "选择要添加的插件…"),
        library.filter((p) => !preview.plugins.includes(p.id) && !added.includes(p.id))
          .map((p) => el("option", { value: p.id }, p.id + (p.name ? "（" + p.name + "）" : "")))));
  };
  draw();
}
