// 加成设置：阵型加成 10 选 1 + 场景插件开关与追加（试用与 PVP 两个场景共用）
// P01：选项显示插件名称与效果；已不存在的插件保留原值并给出中文诊断，不悄悄应用到其他项。
import { api } from "../api.js";
import { el, fill, showError } from "../util.js";
import { AFFIXES } from "./consts.js";
import { unknownPlugins } from "./side.js";
import { getState, setSide, sideOf } from "./store.js";
import { openModal } from "./unit.js";

// 阵型加成 0–9 的短标签与图标类型（侧栏「加成」槽位与加成弹窗共用）
export const AFFIX_META = [
  { id: 0, short: "无", kind: "none" },
  { id: 1, short: "物攻", kind: "patk" },
  { id: 2, short: "魔攻", kind: "matk" },
  { id: 3, short: "双防", kind: "def" },
  { id: 4, short: "暴击", kind: "crit" },
  { id: 5, short: "防暴", kind: "acrit" },
  { id: 6, short: "命中", kind: "hit" },
  { id: 7, short: "闪避", kind: "dodge" },
  { id: 8, short: "破击", kind: "pierce" },
  { id: 9, short: "格挡", kind: "block" },
];

const SVG_NS = "http://www.w3.org/2000/svg";

function svgNode(tag, attrs, children) {
  const n = document.createElementNS(SVG_NS, tag);
  for (const [k, v] of Object.entries(attrs || {})) n.setAttribute(k, String(v));
  for (const ch of (children || [])) if (ch) n.append(ch);
  return n;
}

function affixSvgShapes(kind) {
  switch (kind) {
    case "patk": // 超物攻：斜剑
      return [
        svgNode("path", { d: "M24 5 L27 8 L14 21 L11 18 Z", fill: "#ffd27d", stroke: "#ff6b35", "stroke-width": "1.5" }),
        svgNode("path", { d: "M9 15 L17 23", stroke: "#ff8c42", "stroke-width": "3", "stroke-linecap": "round" }),
        svgNode("path", { d: "M7 25 L11 21", stroke: "#ffd27d", "stroke-width": "3", "stroke-linecap": "round" }),
      ];
    case "matk": // 超魔攻：法杖星芒
      return [
        svgNode("path", { d: "M8 25 L19 14", stroke: "#b47aff", "stroke-width": "2.6", "stroke-linecap": "round" }),
        svgNode("path", { d: "M21 5 L23 10 L28 12 L23 14 L21 19 L19 14 L14 12 L19 10 Z", fill: "#7be0ff", stroke: "#b47aff", "stroke-width": "1.2" }),
        svgNode("circle", { cx: "10", cy: "11", r: "2", fill: "#ffd6ff" }),
      ];
    case "def": // 双防：双纹盾牌
      return [
        svgNode("path", { d: "M16 4 L26 8 V16 C26 22 21.5 26.5 16 28 C10.5 26.5 6 22 6 16 V8 Z", fill: "rgba(64,170,220,.28)", stroke: "#5cd6ff", "stroke-width": "2" }),
        svgNode("path", { d: "M16 6 V26", stroke: "#ffe082", "stroke-width": "2" }),
        svgNode("path", { d: "M9 13 H23", stroke: "#ffe082", "stroke-width": "1.8", "stroke-linecap": "round" }),
      ];
    case "crit": // 暴击：八角爆发星芒
      return [
        svgNode("path", { d: "M16 3 L19 11 L27 7 L22 14 L29 17 L21 20 L25 27 L17 22 L15 29 L13 21 L5 24 L10 17 L4 13 L12 12 L9 5 L15 10 Z", fill: "#ff5c4d", stroke: "#ffd54f", "stroke-width": "1.3", "stroke-linejoin": "round" }),
        svgNode("circle", { cx: "16", cy: "16", r: "3.2", fill: "#fff3b0" }),
      ];
    case "acrit": // 防暴：翡翠护心盾
      return [
        svgNode("path", { d: "M16 4 L26 8 V16 C26 22 21.5 26.5 16 28 C10.5 26.5 6 22 6 16 V8 Z", fill: "rgba(66,211,146,.24)", stroke: "#42d392", "stroke-width": "2" }),
        svgNode("path", { d: "M11.5 16 L15 19.5 L21.5 12.5", fill: "none", stroke: "#c8ffe6", "stroke-width": "2.4", "stroke-linecap": "round", "stroke-linejoin": "round" }),
      ];
    case "hit": // 命中：橙色靶心（与官方一致）
      return [
        svgNode("circle", { cx: "16", cy: "16", r: "10.5", fill: "none", stroke: "#f57c20", "stroke-width": "2.2" }),
        svgNode("circle", { cx: "16", cy: "16", r: "5.5", fill: "none", stroke: "#f57c20", "stroke-width": "2" }),
        svgNode("path", { d: "M16 3 V29 M3 16 H29", stroke: "#f57c20", "stroke-width": "2", "stroke-linecap": "round" }),
        svgNode("circle", { cx: "16", cy: "16", r: "2.4", fill: "#ffae42" }),
      ];
    case "dodge": // 闪避：疾风双折线
      return [
        svgNode("path", { d: "M6 12 H18 L14 8 M6 19 H23 L19 15 M10 25 H26 L22 21", fill: "none", stroke: "#54c6ff", "stroke-width": "2.3", "stroke-linecap": "round", "stroke-linejoin": "round" }),
        svgNode("circle", { cx: "24", cy: "9", r: "2", fill: "#d6f3ff" }),
      ];
    case "pierce": // 破击：穿透箭矢破盾
      return [
        svgNode("path", { d: "M10 8 C6 12 6 20 10 24", fill: "none", stroke: "#8aa0b8", "stroke-width": "2.4", "stroke-linecap": "round" }),
        svgNode("path", { d: "M7 16 H25 M19 10 L26 16 L19 22", fill: "none", stroke: "#ff6b35", "stroke-width": "2.5", "stroke-linecap": "round", "stroke-linejoin": "round" }),
        svgNode("circle", { cx: "11", cy: "16", r: "2", fill: "#ffe066" }),
      ];
    case "block": // 格挡：重装圆盾
      return [
        svgNode("circle", { cx: "16", cy: "16", r: "10.5", fill: "rgba(122,168,255,.22)", stroke: "#7aa8ff", "stroke-width": "2.2" }),
        svgNode("path", { d: "M8 16 H24", stroke: "#e2ecff", "stroke-width": "2.4", "stroke-linecap": "round" }),
        svgNode("circle", { cx: "16", cy: "16", r: "3.2", fill: "#e2ecff", stroke: "#4d7bd9", "stroke-width": "1.2" }),
      ];
    default:
      return [
        svgNode("circle", { cx: "16", cy: "16", r: "9", fill: "none", stroke: "rgba(243,234,210,.35)", "stroke-width": "1.8", "stroke-dasharray": "3 3" }),
      ];
  }
}

export function affixMeta(affix) {
  const i = Number(affix);
  return AFFIX_META[Number.isInteger(i) && i >= 0 && i < AFFIX_META.length ? i : 0];
}

export function affixEmblem(affix, opts) {
  const o = opts || {};
  const meta = affixMeta(affix);
  const cls = ["sim-affix-emblem", "kind-" + meta.kind];
  if (o.compact) cls.push("compact");
  const wrap = el("span", { class: cls.join(" "), "data-affix": String(meta.id), "aria-hidden": "true" });
  if (typeof document !== "undefined" && typeof document.createElementNS === "function") {
    const svg = svgNode("svg", { viewBox: "0 0 32 32", class: "sim-affix-svg" }, affixSvgShapes(meta.kind));
    wrap.append(svg);
  } else {
    wrap.append(el("span", { class: "sim-affix-fallback" }, meta.short));
  }
  if (o.withSwap) wrap.append(el("span", { class: "sim-affix-swap" }, "↻"));
  return wrap;
}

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
        AFFIXES.map((name, i) => el("label", { class: "sim-affix" + (side.affix === i ? " active" : "") },
          el("input", { type: "radio", name: "affix", checked: side.affix === i,
            onchange: () => {
              // 加成档位只有一个来源：`affix` 与阵型代码里的 `formation.a` 同时写（R09：选「无加成」不能被代码里的旧 a 改回）
              side.affix = i;
              if (side.formation && Number.isInteger(side.formation.a)) side.formation.a = i;
              draw();
            } }),
          affixEmblem(i, { compact: true }),
          el("span", {}, name))),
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
