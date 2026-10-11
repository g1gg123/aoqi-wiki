// 加成设置：阵型加成 10 选 1 + 场景插件开关与追加（试用与 PVP 两个场景共用）
// P01：选项显示插件名称与效果；已不存在的插件保留原值并给出中文诊断，不悄悄应用到其他项。
import { api } from "../api.js";
import { el, fill, showError } from "../util.js";
import { AFFIXES } from "./consts.js";
import { unknownPlugins } from "./side.js";
import { getState, setSide, sideOf } from "./store.js";
import { openModal } from "./unit.js";

const label = (p) => (p && p.name ? p.name + "（" + p.id + "）" : (p ? p.id : ""));
const title = (p) => (p && p.effect ? p.effect : "");

export function openAffix(team, onDone) {
  openModal((team === 0 ? "左阵" : "右阵") + "加成设置", async (box, close) => {
    const side = JSON.parse(JSON.stringify(sideOf(team)));
    let scenePlugins = [], library = [];
    let loadError = null;
    try {
      const sc = (await api.presets()).scenes.find((s) => s.name === getState().scene);
      scenePlugins = sc ? (sc.plugins || {})[String(team)] || [] : [];
    } catch (e) { loadError = (e && e.message) || String(e); }
    try { library = (await api.plugins("场景")).plugins || []; } catch (e) { loadError = loadError || ((e && e.message) || String(e)); }
    const byId = Object.fromEntries(library.map((p) => [p.id, p]));
    const body = el("div", {});
    const draw = () => {
      const off = side.scene_plugins_off || [];
      const add = side.scene_plugins_add || [];
      const missing = unknownPlugins(off.concat(add), library);
      const notInScene = off.filter((id) => !scenePlugins.includes(id));
      fill(body,
        el("h4", {}, "阵型加成"),
        AFFIXES.map((name, i) => el("label", { class: "sim-affix" }, el("input", { type: "radio", name: "affix", checked: side.affix === i,
          onchange: () => {
            // 加成档位只有一个来源：`affix` 与阵型代码里的 `formation.a` 同时写（R09：选「无加成」不能被代码里的旧 a 改回）
            side.affix = i;
            if (side.formation && Number.isInteger(side.formation.a)) side.formation.a = i;
          } }), name)),
        el("h4", {}, "场景规则（" + getState().scene + "）"),
        scenePlugins.length ? scenePlugins.map((pid) => el("label", { class: "sim-affix", title: title(byId[pid]) },
          el("input", { type: "checkbox", checked: !off.includes(pid), onchange: (e) => {
            side.scene_plugins_off = off.filter((x) => x !== pid);
            if (!e.target.checked) side.scene_plugins_off.push(pid);
            draw();
          } }), label(byId[pid] || { id: pid }))) : el("div", { class: "muted" }, "当前场景没有预设插件"),
        notInScene.length ? el("div", { class: "sim-warn" },
          "关闭列表里这些 ID 不属于当前场景的预设：" + notInScene.join("、") + "。原值会保留，不会应用到其他项；切回原场景后仍然生效。") : null,
        missing.length ? el("div", { class: "sim-warn" }, "已不存在的插件（保留原值）：" + missing.join("、")) : null,
        loadError ? el("div", { class: "sim-warn" }, "插件库读取失败（" + loadError + "），只显示预设里的 ID。") : null,
        el("h4", {}, "追加插件"),
        add.map((pid) => el("div", {}, label(byId[pid] || { id: pid }), " ", el("a", { onclick: () => {
          side.scene_plugins_add = side.scene_plugins_add.filter((x) => x !== pid); draw(); } }, "×"))),
        el("select", { onchange: (e) => { const v = e.target.value;
          if (v && !(side.scene_plugins_add || []).includes(v)) { side.scene_plugins_add = (side.scene_plugins_add || []).concat([v]); draw(); } } },
          el("option", { value: "" }, library.length ? "选择场景插件…" : "（没有可追加的场景插件）"),
          library.map((p) => el("option", { value: p.id, title: title(p) }, label(p)))),
        el("div", { class: "muted" }, "插件说明：鼠标悬停看效果；下拉选项过长时选中后点右侧「…」展开全文。"));
    };
    draw();
    box.append(body, el("div", { class: "controls" },
      el("button", { onclick: () => { setSide(team, side); close(); if (onDone) onDone(); } }, "完成"),
      el("button", { onclick: close }, "取消")));
  });
}
