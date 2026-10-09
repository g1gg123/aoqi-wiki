// 布阵器：左栏技能与加成、中间 3×3、右侧精灵库（PVP 我方换成代码导入）
import { api } from "../api.js";
import { el, fill, shortName, showError } from "../util.js";
import { AFFIXES, TRIAL_SCENE } from "./consts.js";
import * as S from "./side.js";
import { getState, setSide, sideOf } from "./store.js";
import { renderGrid } from "./grid.js";
import { createLibrary, loadCatalog } from "./library.js";
import { openModal, openUnit } from "./unit.js";
import { openAffix } from "./affix.js";
import { renderPvpLeft } from "./pvp.js";

// 阵型代码里的技能号不在候选列表时（如非灵初记录的通灵技号），保留为一项「代码原值」，避免显示成「无/不指定」
function keepCurrent(current, ids) {
  if (!current || ids.some((id) => Number(id) === Number(current))) return null;
  return el("option", { value: current, selected: true }, "代码原值（" + current + "）");
}

export async function render(c, params) {
  const team = params.get("side") === "1" ? 1 : 0;
  const catalog = await loadCatalog();
  const names = Object.fromEntries(catalog.map((p) => [p.race_id, p.name]));
  const byRace = Object.fromEntries(catalog.map((p) => [p.race_id, p]));
  let heroSkills = [], elementSkills = [], scenes = [];
  try { heroSkills = (await api.heroSkills()).skills; } catch (e) { /* 留空 */ }
  try { elementSkills = (await api.elementSkills()).skills; } catch (e) { /* 留空 */ }
  try { scenes = (await api.presets()).scenes; } catch (e) { /* 留空 */ }
  let selected = null;
  const msg = el("div", {});
  const left = el("div", { class: "sim-side-panel sim-card" });
  const mid = el("div", {});
  const right = el("div", { class: "sim-card" });
  c.replaceChildren(el("h2", {}, (team === 0 ? "左阵（我方）" : "右阵（敌方）") + " 布阵　",
    el("a", { href: "#/sim" }, "← 返回主界面")), msg, el("div", { class: "sim-editor" }, left, mid, right));

  const scene = () => scenes.find((s) => s.name === getState().scene) || { name: TRIAL_SCENE, lineup: null };
  const isPvp = () => getState().scene !== TRIAL_SCENE;
  const change = (side) => { setSide(team, side); redraw(); };
  const fail = (err) => { msg.replaceChildren(); showError(msg, err); };

  function drawLeft() {
    const side = sideOf(team);
    const occupants = [];
    for (let slot = 0; slot < 9; slot++) S.occupantsAt(side, slot).forEach((o) => occupants.push(Object.assign({ slot }, o)));
    const psychics = occupants.filter((o) => (byRace[o.race] || {}).psychic_skill);
    const mains = side.formation.ps;
    const linkState = { owner: mains.length ? mains[0].p : null, kind: "契约", race: null, target: null };
    const linkBox = el("div", {});
    async function drawLink() {
      const owner = mains.find((e) => e.p === linkState.owner);
      let options = [];
      if (owner && linkState.kind !== "神使") {
        try { options = (await api.summon(owner.r)).contracts; } catch (err) { options = []; }
      } else if (owner) {
        options = catalog.filter((p) => p.has_template5).map((p) => ({ race_id: p.race_id, name: p.name }));
      }
      const empty = [];
      for (let slot = 0; slot < 9; slot++) if (!S.occupantsAt(side, slot).length) empty.push(slot);
      const current = owner && owner.a ? "当前：" + shortName(names[owner.a.r] || owner.a.r) + "（" + (owner.ar === 1 ? "召唤" : owner.ar === 2 ? "神使" : "契约") + "，" + (owner.a.p + 1) + " 号格）" : "当前：无";
      fill(linkBox, 
        el("div", {}, "主人：", el("select", { onchange: (e) => { linkState.owner = Number(e.target.value); drawLink(); } },
          mains.map((e) => el("option", { value: e.p, selected: e.p === linkState.owner }, (e.p + 1) + " 号 " + shortName(names[e.r] || e.r))))),
        el("div", {}, ["契约", "召唤", "神使"].map((k) => el("label", {}, el("input", { type: "radio", name: "linkkind", checked: linkState.kind === k,
          onchange: () => { linkState.kind = k; drawLink(); } }), k))),
        el("select", { onchange: (e) => { linkState.race = Number(e.target.value) || null; } },
          el("option", { value: "" }, options.length ? "选择精灵…" : "（召唤表里没有可选精灵）"),
          options.map((o) => el("option", { value: o.race_id }, shortName(o.name) + (o.coeff ? "（系数 " + o.coeff + "）" : "")))),
        linkState.kind !== "神使" ? el("select", { onchange: (e) => { linkState.target = Number(e.target.value); } },
          el("option", { value: "" }, "放到哪个空格…"), empty.map((s) => el("option", { value: s }, (s + 1) + " 号格"))) : null,
        el("button", { onclick: () => {
          if (!linkState.race) { fail(new Error("先选择契约精灵")); return; }
          try { change(S.setLink(sideOf(team), linkState.owner, linkState.race, linkState.kind, linkState.target)); }
          catch (err) { fail(err); }
        } }, "设定"),
        el("div", { class: "muted" }, current),
        owner && owner.a ? el("button", { onclick: () => change(S.clearLink(sideOf(team), owner.p)) }, "解除") : null);
    }
    const ele = S.elementSkillOf(side) || {};
    fill(left, 
      el("div", {}, el("b", {}, "通灵技"), el("select", { onchange: (e) => change(S.setPsychic(sideOf(team), e.target.value || null)) },
        el("option", { value: "" }, "不指定"),
        psychics.map((o) => { const sid = byRace[o.race].psychic_skill;
          return el("option", { value: sid, selected: S.psychicOf(side) === sid }, shortName(names[o.race]) + "（" + sid + "）"); }),
        keepCurrent(S.psychicOf(side), psychics.map((o) => byRace[o.race].psychic_skill)))),
      el("div", {}, el("b", {}, "英雄技"), el("select", { onchange: (e) => change(S.setHero(sideOf(team), e.target.value || null)) },
        el("option", { value: "" }, "无"),
        heroSkills.map((s) => el("option", { value: s.id, selected: S.heroOf(side) === s.id }, s.name + "（" + s.id + "）")),
        keepCurrent(S.heroOf(side), heroSkills.map((s) => s.id)))),
      el("div", {}, el("b", {}, "契约兽"), mains.length ? linkBox : el("div", { class: "muted" }, "先放主精灵")),
      el("div", {}, el("b", {}, "元能技"),
        el("select", { onchange: (e) => change(S.setElementSkill(sideOf(team), e.target.value || null, ele.targetSlot != null ? ele.targetSlot : (mains[0] || {}).p)) },
          el("option", { value: "" }, "无"),
          elementSkills.map((s) => el("option", { value: s.id, selected: ele.skillId === s.id }, s.name + (s.modeled ? "" : "（部分建模）")))),
        ele.skillId ? el("select", { onchange: (e) => change(S.setElementSkill(sideOf(team), ele.skillId, Number(e.target.value))) },
          [...new Set(occupants.map((o) => o.slot))].map((slot) => el("option", { value: slot, selected: ele.targetSlot === slot }, "目标 " + (slot + 1) + " 号格"))) : null),
      el("div", { class: "muted" }, el("b", {}, "幻元技"), "　第一版不做"),
      el("div", {}, el("b", {}, "加成"), "　" + AFFIXES[side.affix || 0] + "　", el("button", { onclick: () => openAffix(team, redraw) }, "设置")));
    if (mains.length) drawLink();
  }

  function drawMid() {
    const side = sideOf(team);
    const errors = S.lineupErrors(side, scene().lineup);
    fill(mid, 
      renderGrid(team, side, { size: "large", selected, names: Object.assign({}, names, (side.pvp && side.pvp.names) || {}), onCell: (slot) => {
        const occ = S.occupantsAt(side, slot);
        if (selected === slot && occ.length) {
          if (occ.length === 1) openUnit(team, slot, occ[0], change);
          else openModal("选择单位", (box, close) => box.append(...occ.map((o) =>
            el("button", { onclick: () => { close(); openUnit(team, slot, o, change); } }, shortName(names[o.race] || o.race)))));
        }
        selected = slot; redraw();
      } }),
      el("div", { class: "controls" },
        el("button", { onclick: importCode }, "导入代码"),
        el("button", { onclick: exportCode }, "导出代码"),
        el("button", { onclick: () => { if (selected != null) change(S.removeAt(sideOf(team), selected)); } }, "下阵"),
        el("button", { onclick: () => { if (confirm("清空本方阵容？")) { const keep = sideOf(team);
          change(Object.assign(S.emptySide(), { affix: keep.affix, scene_plugins_off: keep.scene_plugins_off, scene_plugins_add: keep.scene_plugins_add })); } } }, "清空本方"),
        el("button", { onclick: () => { location.hash = "#/sim"; } }, "返回主界面")),
      errors.length ? el("div", { class: "sim-warn" }, errors.join("；")) : null,
      el("div", { class: "muted" }, "点格子选中，再点右侧精灵放入；再点一次已选中的格子打开设置。"));
  }

  function importCode() {
    openModal("导入阵型代码", (box, close) => {
      const ta = el("textarea", { rows: 4, style: "width:100%" });
      box.append(ta, el("div", { class: "controls" }, el("button", { onclick: async () => {
        try { const data = await api.decodeCode(ta.value); const s = sideOf(team);
          change(Object.assign(S.emptySide(), { formation: { ps: data.formation.ps || [], sc: data.formation.sc || {} },
            affix: s.affix, scene_plugins_off: s.scene_plugins_off, scene_plugins_add: s.scene_plugins_add })); close(); }
        catch (err) { showError(box, err); }
      } }, "导入"), el("button", { onclick: close }, "取消")));
    });
  }

  async function exportCode() {
    try {
      const data = await api.encodeCode(sideOf(team).formation);
      openModal("阵型代码", (box, close) => {
        const ta = el("textarea", { rows: 4, style: "width:100%", readonly: true }, data.code);
        box.append(ta, el("div", { class: "sim-warn" }, data.note || "导出代码待游戏验证"),
          el("div", { class: "controls" }, el("button", { onclick: () => { ta.select(); try { document.execCommand("copy"); } catch (e) { /* 手动复制 */ } } }, "复制"),
            el("button", { onclick: close }, "关闭")));
      });
    } catch (err) { fail(err); }
  }

  async function drawRight() {
    if (isPvp() && team === 0) { await renderPvpLeft(right, redraw); return; }
    if (isPvp() && team === 1) { right.replaceChildren(el("div", { class: "muted" }, "敌方阵容来自抓包，请回主界面「从抓包导入对手」。")); return; }
    await createLibrary(right, { onPick: (pet) => {
      if (selected == null) { msg.replaceChildren(el("div", { class: "sim-warn" }, "先点一个格子")); return; }
      try {
        const next = S.placeMain(sideOf(team), selected, pet.race_id);
        setSide(team, next);
        for (let s = 0; s < 9; s++) if (!S.occupantsAt(next, s).length) { selected = s; break; }
        msg.replaceChildren(); drawLeft(); drawMid();
      } catch (err) { fail(err); }
    } });
  }

  function redraw() { drawLeft(); drawMid(); }
  redraw();
  await drawRight();
}
