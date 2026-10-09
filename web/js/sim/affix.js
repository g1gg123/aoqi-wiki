// 加成设置：阵型加成 10 选 1 + 场景插件开关与追加
import { api } from "../api.js";
import { el, fill } from "../util.js";
import { AFFIXES } from "./consts.js";
import { getState, setSide, sideOf } from "./store.js";
import { openModal } from "./unit.js";

export function openAffix(team, onDone) {
  openModal((team === 0 ? "左阵" : "右阵") + "加成设置", async (box, close) => {
    const side = JSON.parse(JSON.stringify(sideOf(team)));
    let scenePlugins = [], library = [];
    try { const sc = (await api.presets()).scenes.find((s) => s.name === getState().scene); scenePlugins = sc ? sc.plugins[String(team)] : []; } catch (e) { /* 留空 */ }
    try { library = (await api.plugins("场景")).plugins; } catch (e) { /* 留空 */ }
    const body = el("div", {});
    const draw = () => fill(body, 
      el("h4", {}, "阵型加成"),
      AFFIXES.map((name, i) => el("label", { style: "display:block" }, el("input", { type: "radio", name: "affix", checked: side.affix === i,
        onchange: () => { side.affix = i; } }), name)),
      el("h4", {}, "场景规则（" + getState().scene + "）"),
      scenePlugins.length ? scenePlugins.map((pid) => el("label", { style: "display:block" },
        el("input", { type: "checkbox", checked: !side.scene_plugins_off.includes(pid), onchange: (e) => {
          side.scene_plugins_off = side.scene_plugins_off.filter((x) => x !== pid);
          if (!e.target.checked) side.scene_plugins_off.push(pid);
        } }), pid)) : el("div", { class: "muted" }, "当前场景没有预设插件"),
      el("h4", {}, "追加插件"),
      side.scene_plugins_add.map((pid) => el("div", {}, pid, " ", el("a", { onclick: () => {
        side.scene_plugins_add = side.scene_plugins_add.filter((x) => x !== pid); draw(); } }, "×"))),
      el("select", { onchange: (e) => { const v = e.target.value; if (v && !side.scene_plugins_add.includes(v)) { side.scene_plugins_add.push(v); draw(); } } },
        el("option", { value: "" }, library.length ? "选择场景插件…" : "（没有可追加的场景插件）"),
        library.map((p) => el("option", { value: p.id }, p.id + (p.name ? "（" + p.name + "）" : "")))));
    draw();
    box.append(body, el("div", { class: "controls" },
      el("button", { onclick: () => { setSide(team, side); close(); if (onDone) onDone(); } }, "完成"),
      el("button", { onclick: close }, "取消")));
  });
}
