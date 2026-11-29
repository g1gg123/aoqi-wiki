// PVP：我方阵型代码 + 背包；敌方从抓包里的「查看对手」消息导入。
// 左阵要能设 0–9 阵型加成、增删场景插件、逐单位增减养成战斗插件，并把实例选择记进 pvp.instance_choice。
// P01：这些设置都存在 side 里（affix / scene_plugins_off / scene_plugins_add / extras / pvp），随阵容存档与 localStorage 保留。
import { api } from "../api.js";
import { el, fill, fmt, shortName, showError } from "../util.js";
import { AFFIXES, ELEMENTS } from "./consts.js";
import { elementOverridesOf, gridHighlights, normalizeSide, setInstanceChoice, togglePlugin, unknownPlugins, unitList } from "./side.js";
import { getState, setSide, sideOf } from "./store.js";
import { openModal } from "./unit.js";
import { makeDraggable, renderGrid, longTextSelect } from "./grid.js";
import { loadCatalog } from "./library.js";
import { buildIndex } from "./meta.js";

const pluginLabel = (p) => (p && p.name ? p.name + "（" + p.id + "）" : (p ? p.id : ""));
const pluginTitle = (p) => (p && p.effect ? p.effect : "");
const pluginText = (p, id) => (p ? pluginLabel(p) : id + "（插件库里没有）");

// 对手幻元技摘要（后端按 `cf.tsd` 的 type 2 段解析出的 `extra.self_elements` / `extra.self_element`）。
// 只显示后端给的事实；拿不到精灵名时不猜，返回 null 由 `el` 滤掉。
function selfElementLine(opponent) {
  const extra = (opponent && opponent.extra) || {};
  let list = extra.self_elements;
  if (!Array.isArray(list) || !list.length) {
    list = extra.self_element ? [extra.self_element] : [];
  }
  if (!list.length) return null;
  const parts = list.map((info) => {
    const element = ELEMENTS[String(info.element)] || ("属性 " + info.element);
    return "幻元：" + element + "　技能 " + info.skill_id
      + "　下标 " + info.index + "　精灵实例 " + info.instance_id;
  });
  return el("div", { class: "muted" }, parts.join("；"));
}

// 面板内的只读数据缓存（跨重绘复用，避免每次交互都重新拉一遍）
const cache = { scenes: null, plugins: {}, roster: null, catalog: null, preview: new Map() };

async function scenesOnce() {
  if (!cache.scenes) {
    try { cache.scenes = (await api.presets()).scenes || []; } catch (e) { cache.scenes = []; }
  }
  return cache.scenes;
}
async function pluginsOnce(kind) {
  if (!cache.plugins[kind]) {
    try { cache.plugins[kind] = (await api.plugins(kind)).plugins || []; } catch (e) { cache.plugins[kind] = []; }
  }
  return cache.plugins[kind];
}
async function rosterOnce() {
  if (!cache.roster) {
    try { cache.roster = (await api.roster()).pets || []; } catch (e) { cache.roster = []; }
  }
  return cache.roster;
}
// 自动装配的插件按**本次 PVP 场景 + 手选实例**预览（R11：以前只传 raceId，拿到的是模板 5 的插件清单，
// 与运行用的背包实例不同源）；实例与场景都进缓存键，换实例后重新取。
async function previewOnce(u, side) {
  const table = (side.pvp || {}).instance_choice || {};
  const choice = table[String(u.race)];
  const instance = choice === undefined || choice === null || choice === "" ? null : Number(choice);
  const scene = getState().scene;
  const key = [u.race, u.slot, u.role || "main", scene, instance].join("|");
  if (!cache.preview.has(key)) {
    try {
      cache.preview.set(key, await api.unitPreview(Object.assign(
        { race_id: u.race, team: 0, slot: u.slot, role: u.role || "main", scene },
        instance === null ? {} : { instance_id: instance })));
    } catch (err) { cache.preview.set(key, { plugins: [], unmodeled: [], error: (err && err.message) || String(err) }); }
  }
  return cache.preview.get(key);
}

export async function renderPvpLeft(container, onDone, opts) {
  const o = opts || {};
  const team = 0;
  const names = Object.fromEntries((await loadCatalog().catch(() => [])).map((p) => [p.race_id, p.name]));
  const scenePlugins = (await scenesOnce()).find((s) => s.name === getState().scene);
  const preset = scenePlugins ? (scenePlugins.plugins || {})[String(team)] || [] : [];
  const sceneLib = await pluginsOnce("场景");
  const growthLib = await pluginsOnce("养成");
  const roster = await rosterOnce();
  const sceneById = Object.fromEntries(sceneLib.map((p) => [p.id, p]));
  const growthById = Object.fromEntries(growthLib.map((p) => [p.id, p]));
  // 本体归组：图鉴（灵初本体）之外再并入背包接口给的 base_race_id（皮肤实例，复验 R11）
  const catalogBase = o.baseOf || ((r) => r);
  const rosterBase = {};
  for (const p of await rosterOnce()) if (Number.isInteger(p.base_race_id)) rosterBase[p.race_id] = p.base_race_id;
  const baseOf = (r) => (Number.isInteger(rosterBase[r]) ? rosterBase[r] : catalogBase(r));

  const msg = el("div", {});
  const body = el("div", { class: "sim-pvp" });
  container.replaceChildren(el("h4", {}, "我方：阵型代码 + 背包"), msg, body);
  const fail = (err) => { msg.replaceChildren(); showError(msg, err); };
  const info = (text) => { msg.replaceChildren(el("div", { class: "notice" }, text)); };
  const refresh = () => { if (onDone) onDone(); renderPvpLeft(container, onDone, opts); };
  const commit = (next, text) => { setSide(team, next); if (text) info(text); refresh(); };

  // 静默上报「我方当前出战阵型」：服务端只落一个 data/pvp_benchmarks/.active_attack_code.json，
  // live 采集新战报时用它和战报 own_team 的出战主精灵逐格核验，一致才自动绑定（失败不影响编辑）。
  async function reportActiveCode(code) {
    const text = String(code || "").trim();
    if (!text) return;
    try { await api.reportActiveAttackCode({ code: text, source: "sim-editor" }); }
    catch (err) { /* 静默失败：不影响导入体验，也不谎称已上报 */ }
  }

  // ---------------------------------------------------------------- 阵型代码
  const cur0 = sideOf(team);
  const ta = el("textarea", { rows: 4, class: "wide", placeholder: "粘贴我方阵型代码（AQ…LEGEND）" }, (cur0.pvp && cur0.pvp.code) || "");
  body.append(el("div", {}, ta, el("div", { class: "controls" },
    el("button", { onclick: async () => {
      try {
        const data = await api.decodeCode(ta.value);
        // 阵型代码里的 `a` 是阵型加成档位：导入时把 formation.a 与 affix 一起带过来
        const codeAffix = Number(data.formation.a);
        const affix = codeAffix >= 1 && codeAffix <= 9 ? codeAffix : sideOf(0).affix;
        setSide(0, normalizeSide(Object.assign({}, sideOf(0),
          { formation: Object.assign({}, data.formation, affix ? { a: affix } : {}), affix: affix,
            extras: {}, pvp: Object.assign({}, sideOf(0).pvp, { code: ta.value.trim(), instance_choice: {} }) })));
        info("已导入我方阵型代码（含代码里的阵型加成；自定义养成方案与面板覆盖不随代码恢复）。");
        reportActiveCode(ta.value);
        refresh();
      } catch (err) { showError(msg, err); }
    } }, "导入"),
    el("button", { onclick: () => {
      setSide(0, normalizeSide(Object.assign({}, sideOf(0), { pvp: Object.assign({}, sideOf(0).pvp, { code: ta.value.trim() }) })));
      info("已保存代码文本。"); refresh();
    } }, "只保存文本"))),
    el("div", { class: "muted" }, "阵型代码只含官方字段；阵型加成（代码里的 a）随导入恢复，"
      + "场景插件、单位插件与实例选择仍存在项目存档里，导出代码不含它们。"));

  // ---------------------------------------------------------------- 阵型加成 0–9
  const cur = sideOf(team);
  body.append(el("div", {}, el("b", {}, "阵型加成（PVP 我方）"),
    el("select", { onchange: (e) => {
      const level = Number(e.target.value);
      const side = sideOf(team);
      // 阵型加成同时写进 formation.a：阵型代码里这一档就是 `a`，不写会出现
      // 「界面显示有加成、导出的代码却丢了」（浏览器验收第 5 条的反向）。
      commit(Object.assign({}, side, { affix: level, formation: Object.assign({}, side.formation, { a: level }) }),
        "阵型加成已保存：" + AFFIXES[level]);
    } },
      AFFIXES.map((name, i) => el("option", { value: i, selected: Number(cur.affix || 0) === i }, (i === 0 ? "" : i + "、") + name)))));

  // ---------------------------------------------------------------- 场景插件
  (() => {
    const off = cur.scene_plugins_off || [];
    const add = cur.scene_plugins_add || [];
    const missing = unknownPlugins(off.concat(add), sceneLib);
    const notInScene = off.filter((id) => !preset.includes(id));
    body.append(el("div", {}, el("b", {}, "场景规则（" + getState().scene + "）"),
      preset.length ? el("div", { class: "sim-chips" }, preset.map((pid) => {
        const p = sceneById[pid];
        return el("label", { class: "sim-chip" + (off.includes(pid) ? "" : " on"), title: pluginTitle(p) },
          el("input", { type: "checkbox", checked: !off.includes(pid), onchange: (e) => {
            const next = off.filter((x) => x !== pid);
            if (!e.target.checked) next.push(pid);
            commit(Object.assign({}, sideOf(team), { scene_plugins_off: next }), "场景插件已保存");
          } }), pluginText(p, pid));
      })) : el("div", { class: "muted" }, "当前场景没有预设插件"),
      notInScene.length ? el("div", { class: "sim-warn" },
        "关闭列表里这些 ID 不属于当前场景的预设：" + notInScene.join("、") + "。原值保留，不会应用到其他项（切回原场景仍生效）。") : null,
      missing.length ? el("div", { class: "sim-warn" },
        "已不存在的插件（保留原值，不悄悄应用到其他项）：" + missing.join("、")) : null,
      el("div", { class: "controls" },
        longTextSelect(el("select", { onchange: (e) => {
          const v = e.target.value;
          if (!v) return;
          commit(Object.assign({}, sideOf(team), { scene_plugins_add: add.filter((x) => x !== v).concat([v]),
            scene_plugins_off: off.filter((x) => x !== v) }), "已追加场景插件：" + v);
        } }, el("option", { value: "" }, sceneLib.length ? "追加场景插件…" : "（没有可追加的场景插件）"),
          sceneLib.filter((p) => !add.includes(p.id)).map((p) => el("option", { value: p.id, title: pluginTitle(p) }, pluginLabel(p)))), undefined),
        add.length ? el("button", { onclick: () => commit(Object.assign({}, sideOf(team), { scene_plugins_add: [] }), "已清空追加的场景插件") }, "清空追加") : null),
      add.length ? el("div", { class: "muted" }, "追加中：" + add.map((id) => pluginText(sceneById[id], id)).join("；")) : null));
  })();

  // ---------------------------------------------------------------- 逐单位养成战斗插件
  (async () => {
    const units = unitList(sideOf(team));
    const box = el("div", {}, el("b", {}, "单位养成战斗插件"),
      el("div", { class: "muted" }, "勾选＝去掉自动装配的插件；下拉＝额外添加。选项显示名称与效果（悬停看完整说明）。"));
    if (!units.length) { box.append(el("div", { class: "muted" }, "先导入阵型代码，或把背包精灵拖到阵格。")); body.append(box); return; }
    const rows = el("div", { class: "sim-unit-plugin-list" });
    for (const u of units) {
      const extra = (sideOf(team).extras || {})[u.key] || {};
      const removed = extra.plugins_remove || [];
      const added = extra.plugins_add || [];
      const preview = await previewOnce(u, sideOf(team));
      const auto = (preview.plugins || []).filter((pid) => growthById[pid]);
      const known = new Set(growthLib.map((p) => p.id));
      const missing = unknownPlugins(added.concat(removed), growthLib);
      rows.append(el("div", { class: "sim-unit-plugins" },
        el("b", {}, (u.slot + 1) + " 号格 " + shortName(names[u.race] || u.race) + (u.kind ? "（" + u.kind + "）" : "")),
        preview.error ? el("div", { class: "sim-warn" }, "读不到自动装配插件：" + preview.error) : null,
        auto.length ? el("div", { class: "sim-chips" }, auto.map((pid) => {
          const p = growthById[pid];
          return el("label", { class: "sim-chip" + (removed.includes(pid) ? "" : " on"), title: pluginTitle(p) },
            el("input", { type: "checkbox", checked: !removed.includes(pid), onchange: () => {
              commit(togglePlugin(sideOf(team), u.key, pid, "remove"), "已" + (removed.includes(pid) ? "恢复" : "去掉") + "自动装配插件：" + pluginLabel(p));
            } }), pluginLabel(p));
        })) : el("div", { class: "muted" }, "没有自动装配的养成插件"),
        added.length ? el("div", { class: "muted" }, "额外添加：" + added.map((pid) => pluginText(growthById[pid], pid)).join("；")) : null,
        missing.length ? el("div", { class: "sim-warn" }, "已不存在的插件（保留原值）：" + missing.join("、")) : null,
        el("div", { class: "controls" },
          added.map((pid) => el("button", { onclick: () => commit(togglePlugin(sideOf(team), u.key, pid, "add"), "已移除：" + pid) }, "× " + pid)),
          longTextSelect(el("select", { onchange: (e) => {
            const v = e.target.value;
            if (v) commit(togglePlugin(sideOf(team), u.key, v, "add"), "已为 " + (u.slot + 1) + " 号格添加插件：" + v);
          } }, el("option", { value: "" }, "添加养成插件…"),
            growthLib.filter((p) => !added.includes(p.id) && !(preview.plugins || []).includes(p.id))
              .map((p) => el("option", { value: p.id, title: pluginTitle(p) }, pluginLabel(p)))), undefined)),
        (preview.unmodeled || []).length ? el("div", { class: "muted" }, "未建模：" + preview.unmodeled.join("、")) : null,
        !known.size ? el("div", { class: "sim-warn" }, "养成插件库为空（/api/plugins?kind=养成 读不到），暂不能追加插件。") : null));
    }
    box.append(rows);
    body.append(box);
  })();

  // ---------------------------------------------------------------- PVP 实例选择
  (() => {
    const mains = sideOf(team).formation.ps.slice().sort((a, b) => a.p - b.p);
    if (!mains.length) return;
    const byBase = new Map();
    for (const p of roster) {
      const base = baseOf(p.race_id);
      if (!byBase.has(base)) byBase.set(base, []);
      byBase.get(base).push(p);
    }
    const table = (sideOf(team).pvp || {}).instance_choice || {};
    const rows = mains.map((e) => {
      const list = (byBase.get(baseOf(e.r)) || []).slice().sort((a, b) => (b.power_max || 0) - (a.power_max || 0));
      const curId = table[String(baseOf(e.r))];
      let picker;
      if (list.length <= 1) {
        picker = el("span", { class: "muted" }, list.length ? "背包里只有 1 只，默认用它" : "背包里没有这只（面板按模板 5 计算）");
      } else {
        const select = el("select", { onchange: (ev) => commit(setInstanceChoice(sideOf(team), e.r, ev.target.value ? Number(ev.target.value) : null, baseOf), "已选择实例") },
          el("option", { value: "" }, "默认（战斗力最高）"),
          list.map((p) => el("option", { value: p.instance_id, selected: Number(curId) === Number(p.instance_id) },
            "实例 " + p.instance_id + "　战斗力 " + fmt(p.power_max))));
        picker = select;
      }
      return el("div", { class: "controls" }, (e.p + 1) + " 号格 " + shortName(names[e.r] || e.r) + "：", picker);
    });
    body.append(el("div", {}, el("b", {}, "PVP 实例选择"),
      el("div", { class: "muted" }, "同一本体在背包里有多只时指定本次实验用哪一只；键是本体，随单位与存档保留。"), rows));
  })();

  // ---------------------------------------------------------------- 背包
  (() => {
    if (!roster.length) { body.append(el("div", {}, el("b", {}, "背包"), el("div", { class: "muted" }, "读不到 output/roster.json（服务端按程序目录读取）"))); return; }
    const search = el("input", { type: "search", class: "wide", placeholder: "搜索背包精灵" });
    const list = el("div", { class: "sim-lib-list" });
    const drawList = () => {
      const text = search.value.trim();
      const rows = roster.filter((p) => !text || String(p.name || "").includes(text)).slice(0, 60);
      fill(list, rows.map((p) => {
        const row = el("div", { class: "sim-lib-item", title: String(p.instance_id), onclick: () => {
          const onField = sideOf(team).formation.ps.find((e) => baseOf(e.r) === baseOf(p.race_id));
          if (!onField) { info(shortName(p.name) + " 还没有上阵；先把它拖到阵格。"); return; }
          commit(setInstanceChoice(sideOf(team), onField.r, p.instance_id, baseOf),
            "已把 " + (onField.p + 1) + " 号格 " + shortName(p.name) + " 指定为实例 " + p.instance_id);
        } },
          el("div", { class: "item-name" }, el("span", { class: "sim-drag-handle", title: "按住这里拖到阵格" }, "⣿"), shortName(p.name)),
          el("div", { class: "muted" }, "实例 " + p.instance_id + "　战斗力 " + fmt(p.power_max)));
        // 阵型代码里的 r 是本体：皮肤实例拖上阵时放本体号，实例选择记在本体键下（复验 R11）
        if (o.handleDrop) makeDraggable(row, { kind: "library", team, pet: { race_id: baseOf(p.race_id), instance_id: p.instance_id, name: p.name }, label: shortName(p.name) },
          { onDropTarget: o.handleDrop, touchHandle: ".sim-drag-handle" });
        return row;
      }));
      if (!rows.length) list.append(el("div", { class: "muted" }, "没有匹配的背包精灵"));
    };
    search.addEventListener("input", drawList);
    drawList();
    body.append(el("div", {}, el("b", {}, "背包（共 " + roster.length + " 只）"),
      el("div", { class: "muted" }, "点击＝指定为对应上阵本体的实例；拖动可放到阵格（拖到已有主精灵格＝替换）。"), search, list));
  })();
}

export function openOpponentImport(onDone) {
  openModal("从抓包导入对手", async (box, close) => {
    const listBox = el("div", {});
    const port = el("input", { type: "number", value: 8001, style: "width:90px" });
    const select = el("select", {});
    box.append(el("div", { class: "controls" }, "抓包：", longTextSelect(select), "　游戏端口：", port,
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
        const catalog = await loadCatalog();
        const names = Object.fromEntries(catalog.map((p) => [p.race_id, p.name]));
        const metaIndex = buildIndex(catalog);
        let elementSkills = [], selfSkills = [];
        try {
          const options = await api.elementSkills();
          elementSkills = options.skills || [];
          selfSkills = options.self_skills || [];
        } catch (e) { /* 留空 */ }
        const selfSkillIds = new Set(selfSkills.map((s) => Number(s.id)));
        const opps = (await api.opponents(select.value, port.value)).opponents;
        listBox.replaceChildren(...opps.map((o) => {
          const oppSide = normalizeSide({ formation: o.formation });
          const elementOverrides = elementOverridesOf(oppSide, selfSkillIds, elementSkills, selfSkills);
          const highlights = gridHighlights(oppSide, selfSkillIds);
          return el("div", { class: "sim-card" },
            el("div", {}, el("b", {}, o.name || "（无名）"), "　UID " + o.uid + (o.warnings.length ? "　警告 " + o.warnings.length + " 条" : "")),
            // 对手幻元技摘要（`cf.tsd` 的幻元技段）：显示成「幻元：神草（技能号）」
            selfElementLine(o),
            renderGrid(1, oppSide, {
              size: "small",
              names: Object.assign({}, names, o.names || {}),
              meta: metaIndex,
              elementOverrides,
              highlights,
            }),
            el("button", { onclick: () => {
              setSide(1, normalizeSide({ formation: o.formation, affix: (o.extra || {}).affix || 0,
                pvp: { pcap: select.value, uid: o.uid, port: Number(port.value) || 8001, names: o.names || {} } }));
              close(); if (onDone) onDone();
            } }, "使用这个对手"));
        }));
      } catch (err) { listBox.replaceChildren(); showError(listBox, err); }
    }
  });
}
