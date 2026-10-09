// PVP：我方阵型代码 + 背包；敌方从抓包里的「查看对手」消息导入
import { api } from "../api.js";
import { el, fmt, shortName, showError } from "../util.js";
import { normalizeSide } from "./side.js";
import { setSide, sideOf } from "./store.js";
import { openModal } from "./unit.js";
import { renderGrid } from "./grid.js";
import { loadCatalog } from "./library.js";

export async function renderPvpLeft(container, onDone) {
  const left = sideOf(0);
  const ta = el("textarea", { rows: 4, style: "width:100%", placeholder: "粘贴我方阵型代码（AQ…LEGEND）" }, (left.pvp && left.pvp.code) || "");
  const msg = el("div", {});
  const rosterBox = el("div", { class: "muted" }, "读取背包…");
  container.replaceChildren(el("h4", {}, "我方：阵型代码 + 背包"), ta,
    el("div", { class: "controls" }, el("button", { onclick: async () => {
      msg.replaceChildren();
      try {
        const data = await api.decodeCode(ta.value);
        setSide(0, normalizeSide(Object.assign({}, sideOf(0), { formation: data.formation, extras: {},
          pvp: { code: ta.value.trim(), instance_choice: {} } })));
        if (onDone) onDone();
      } catch (err) { showError(msg, err); }
    } }, "导入")), msg, el("h4", {}, "背包"), rosterBox);
  try {
    const pets = (await api.roster()).pets;
    rosterBox.replaceChildren(el("div", { class: "muted" }, "共 " + pets.length + " 只；同一本体有多只时默认用战斗力最高的。"),
      el("div", { class: "sim-lib-list" }, pets.map((p) => el("div", { class: "sim-lib-item" },
        shortName(p.name), el("div", { class: "muted" }, "战斗力 " + fmt(p.power_max))))));
  } catch (err) { rosterBox.replaceChildren(); showError(rosterBox, err); }
}

export function openOpponentImport(onDone) {
  openModal("从抓包导入对手", async (box, close) => {
    const listBox = el("div", {});
    const port = el("input", { type: "number", value: 8001, style: "width:90px" });
    const select = el("select", {});
    box.append(el("div", { class: "controls" }, "抓包：", select, "　游戏端口：", port,
      el("button", { onclick: read }, "读取对手")),
      el("div", { class: "muted" }, "游戏 10-09 起连 8001 端口，更早的抓包多是 8000；读不到对手时换端口再试。"), listBox, el("div", { class: "controls" }, el("button", { onclick: close }, "关闭")));
    try {
      const files = (await api.captures()).files;
      if (!files.length) select.append(el("option", { value: "" }, "capture/ 下没有抓包文件"));
      files.forEach((f) => select.append(el("option", { value: f.name },
        f.name + "（" + (f.size / 1048576).toFixed(1) + " MB，" + new Date(f.mtime * 1000).toLocaleString("zh-CN", { hour12: false }) + "）")));
    } catch (err) { showError(listBox, err); }
    async function read() {
      if (!select.value) { showError(listBox, new Error("先选一个抓包文件")); return; }
      listBox.replaceChildren(el("div", { class: "muted" }, "解析中…"));
      try {
        const names = Object.fromEntries((await loadCatalog()).map((p) => [p.race_id, p.name]));
        const opps = (await api.opponents(select.value, port.value)).opponents;
        listBox.replaceChildren(...opps.map((o) => el("div", { class: "sim-card" },
          el("div", { title: o.warnings.join("；") }, el("b", {}, o.name || "（无名）"), "　UID " + o.uid + (o.warnings.length ? "　警告 " + o.warnings.length + " 条（悬停查看）" : "")),
          renderGrid(1, normalizeSide({ formation: o.formation }), { size: "small", names: Object.assign({}, names, o.names || {}) }),
          el("button", { onclick: () => {
            setSide(1, normalizeSide({ formation: o.formation, affix: (o.extra || {}).affix || 0,
              pvp: { pcap: select.value, uid: o.uid, port: Number(port.value) || 8001, names: o.names || {} } }));
            close(); if (onDone) onDone();
          } }, "使用这个对手"))));
      } catch (err) { listBox.replaceChildren(); showError(listBox, err); }
    }
  });
}
