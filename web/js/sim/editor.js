// 布阵器：左栏技能与加成、中间 3×3、右侧精灵库（PVP 我方换成代码导入）
// 拖拽入口：库→阵格（放入/替换）、主精灵→空格（移动）/→另一主精灵格（交换）、独立契约/召唤→空格（保持主人）。
// 英雄技资格、召唤师默认、神使候选都读后端 /api/catalog、/api/summon、/api/carry，前端不维护职业编号表。
import { api } from "../api.js";
import { el, fill, shortName, showError } from "../util.js";
import { AFFIXES, TRIAL_SCENE } from "./consts.js";
import * as S from "./side.js";
import { getLoadWarnings, getState, setSide, sideOf } from "./store.js";
import { renderGrid, longTextSelect as longText, selectedOptionText } from "./grid.js";
import { createLibrary, loadCatalog, loadCatalogData } from "./library.js";
import { openModal, openUnit } from "./unit.js";
import { openAffix } from "./affix.js";
import { renderPvpLeft } from "./pvp.js";

// 下拉里保留「代码/存档原值」这一项，避免显示成「无」而丢掉原值
function keepCurrent(current, ids, label) {
  if (!current || ids.some((id) => Number(id) === Number(current))) return null;
  return el("option", { value: current, selected: true }, label + "（" + current + "）");
}

// 长文本可点击展开的包装见 grid.js 的 longTextSelect（P05）
const selectedText = selectedOptionText;

export async function render(c, params) {
  const team = params.get("side") === "1" ? 1 : 0;
  const data = await loadCatalogData();
  const catalog = await loadCatalog();
  const baseOf = S.baseOfMap(catalog);
  const names = Object.fromEntries(catalog.map((p) => [p.race_id, p.name]));
  const byRace = Object.fromEntries(catalog.map((p) => [p.race_id, p]));
  let heroSkills = [], elementSkills = [], scenes = [];
  try { heroSkills = (await api.heroSkills()).skills; } catch (e) { /* 留空 */ }
  try { elementSkills = (await api.elementSkills()).skills; } catch (e) { /* 留空 */ }
  try { scenes = (await api.presets()).scenes; } catch (e) { /* 留空 */ }
  let selected = null;
  let schemeSlot = null;                       // 养成方案面板作用的格号
  const msg = el("div", {});
  const warnBox = el("div", {});
  const left = el("div", { class: "sim-side-panel sim-card" });
  const mid = el("div", {});
  const right = el("div", { class: "sim-card" });
  c.replaceChildren(el("h2", {}, (team === 0 ? "左阵（我方）" : "右阵（敌方）") + " 布阵　",
    el("a", { href: "#/sim" }, "← 返回主界面")), msg, warnBox, el("div", { class: "sim-editor" }, left, mid, right));

  const scene = () => scenes.find((s) => s.name === getState().scene) || { name: TRIAL_SCENE, lineup: null };
  const isPvp = () => getState().scene !== TRIAL_SCENE;
  const fail = (err) => { msg.replaceChildren(); showError(msg, err); };
  const info = (text) => { msg.replaceChildren(el("div", { class: "notice" }, text)); };
  // 用户选择存在组件状态里：重建界面（drawLeft）不把它重置成首项
  const ui = { owner: null, ownerTouched: false, kind: "契约", race: null, target: null, summonCache: new Map(), carryCache: new Map() };

  async function summonInfo(race) {
    if (!ui.summonCache.has(race)) {
      try { ui.summonCache.set(race, await api.summon(race)); }
      catch (err) { ui.summonCache.set(race, { contracts: [], error: (err && err.message) || String(err) }); }
    }
    return ui.summonCache.get(race);
  }
  async function carryInfo(race) {
    if (!ui.carryCache.has(race)) {
      try { ui.carryCache.set(race, await api.carry(race)); }
      catch (err) { ui.carryCache.set(race, { candidates: [], available: false, reason: (err && err.message) || String(err) }); }
    }
    return ui.carryCache.get(race);
  }

  // ------------------------------------------------------------ 英雄技资格（P03）
  // 候选必须来自后端的权威判定（`/api/hero-candidates`，内部就是 `lineup.hero_candidates`，
  // 从**整个图鉴**算）。以前前端只从 `/api/catalog`（只列 `[灵初]` 记录）推算，非灵初授予者
  // （例如 `[神运]苍鹰掠空·阿瑞斯` 5972 授予的 305972）看不到，于是把合法原值误标成
  // 「原值无资格」（浏览器验收第 4 条）。**取不到时是「未知」，不等于「无资格」**。
  let heroInfo = { key: null, list: [], unqualified: [], loading: false, error: null };
  const heroKey = (side) => {
    const pvp = (side && side.pvp) || {};
    if (isPvp() && typeof pvp.code === "string" && pvp.code) return "code:" + pvp.code;
    return "formation:" + JSON.stringify((side && side.formation) || {});
  };
  async function refreshHero(side) {
    const key = heroKey(side);
    if (heroInfo.key === key && (heroInfo.loading || !heroInfo.error)) return heroInfo;
    heroInfo = { key, list: [], unqualified: [], loading: true, error: null };
    const params = key.indexOf("code:") === 0
      ? { code: key.slice(5) }
      : { formation: JSON.stringify((side && side.formation) || {}) };
    try {
      const data = await api.heroCandidates(params);
      heroInfo = { key, list: data.list || [], unqualified: data.unqualified || [], loading: false, error: null };
    } catch (err) {
      heroInfo = { key, list: [], unqualified: [], loading: false, error: (err && err.message) || String(err) };
    }
    if (heroKey(sideOf(team)) === key) redraw();
    return heroInfo;
  }
  function heroCandidates(side) {
    const key = heroKey(side);
    if (heroInfo.key !== key) {
      refreshHero(side);                                   // 后台取权威候选，拿到后自动重绘
      return { list: [], loading: true, error: null };     // 未知 ≠ 无资格
    }
    return { list: heroInfo.list, loading: heroInfo.loading, error: heroInfo.error };
  }

  // ------------------------------------------------------------ 六套养成方案（P08 前端入口）
  async function openSchemes(slot) {
    const side = sideOf(team);
    const occ = S.occupantsAt(side, slot).find((o) => o.role === "main");
    if (!occ) { fail(new Error((slot + 1) + " 号格没有主精灵")); return; }
    const key = occ.key;
    const unitName = shortName(names[occ.race] || occ.race);
    let progression = null;
    try { progression = await api.progression(occ.race); } catch (err) { progression = { error: (err && err.message) || String(err) }; }
    openModal("养成方案（" + (slot + 1) + " 号格 " + unitName + "）", (box, close) => {
      let pick = null;
      const body = el("div", {});
      const draw = () => {
        const st = S.schemeState(sideOf(team), key);
        const active = st.schemes[st.index];
        fill(body,
          el("div", { class: "muted" }, "选中的方案立即用于面板预览与运行；方案内容在「精灵设置」里编辑（星神/星轮/元魂等）。"),
          ...st.schemes.map((sc, i) => el("label", { class: "sim-scheme" + (i === st.index ? " on" : "") },
            el("input", { type: "radio", name: "scheme", checked: i === st.index, onchange: () => { setSide(team, S.setSchemeIndex(sideOf(team), key, i)); info("已切到" + st.names[i]); draw(); } }),
            el("b", {}, st.names[i]),
            el("span", { class: "muted" }, "　" + (sc ? "已保存：" + schemeSummary(sc) : "空（沿用基础来源）")))),
          el("div", { class: "controls" },
            el("button", { onclick: () => { const t = window.prompt("重命名方案，当前名称：", st.names[st.index]); if (t !== null) { setSide(team, S.renameScheme(sideOf(team), key, st.index, t)); draw(); } } }, "重命名当前方案"),
            el("button", { onclick: () => { const n = window.prompt("把当前方案复制到第几套（1–6）？", String(st.index + 1)); const i = parseInt(n, 10) - 1; if (!Number.isInteger(i)) return; try { setSide(team, S.copyScheme(sideOf(team), key, st.index, i)); info("已复制到第 " + (i + 1) + " 套"); draw(); } catch (err) { fail(err); } } }, "复制到…"),
            el("button", { onclick: () => { if (window.confirm("清空当前方案，恢复「沿用基础来源」？")) { setSide(team, S.clearScheme(sideOf(team), key, st.index)); draw(); } } }, "清空当前方案")),
          el("h4", {}, "当前方案内容"),
          el("div", { class: "muted" }, active ? schemeSummary(active, true) : "空：沿用试用模板 5 / PVP 背包的基础来源。"),
          el("h4", {}, "官方预设入口"),
          presetBox(key, draw, progression, occ.race));
      };
      draw();
      box.append(body, el("div", { class: "controls" }, el("button", { onclick: close }, "关闭")));
    });
  }

  // 官方预设入口（P08）：字段用后端实际返回的 available/reason/name/template_id/contains；
  // 预设自带 scheme/codes 就直接套用，否则试 /api/progression?template= 取编码；都没有就说明原因，不猜数值。
  function presetBox(key, draw, progression, race) {
    const presets = progression && Array.isArray(progression.presets) ? progression.presets : [];
    if (progression && progression.error) return el("div", { class: "sim-warn" }, "读不到官方养成预设（/api/progression）：" + progression.error);
    if (!presets.length) return el("div", { class: "muted" }, "后端没有给出官方预设（需要 /api/progression 的 presets；配置缺失时按规格降级，不凭截图凑数值）。");
    const apply = async (p, name) => {
      let scheme = p.scheme || p.progression || p.codes || null;
      if (!scheme) {
        try {
          const detail = await api.progression(race, { template: p.template_id });
          const one = (detail && detail.preset) || detail || {};
          scheme = one.scheme || one.codes || one.progression || null;
        } catch (err) { /* 后端没有这个入口时按「没有编码」处理 */ }
      }
      if (!scheme) {
        const why = p.scheme_reason || p.reason || "后端没有给出它的养成编码（/api/progression 未返回 scheme）";
        info("官方预设「" + name + "」暂时不能套用：" + why
          + "；前端不凭截图凑数值，可在「精灵设置」的养成编辑里手工配置。");
        return;
      }
      const st = S.schemeState(sideOf(team), key);
      setSide(team, S.writeScheme(sideOf(team), key, st.index, scheme));
      info("已套用官方预设：" + name);
      draw();
    };
    return el("div", {}, presets.map((p) => {
      const name = p.name || ("项目模板 " + (p.template_id !== undefined ? p.template_id : "?"));
      const enabled = p.available !== false && p.enabled !== false;
      const note = enabled
        ? (p.contains ? "官方配方：" + p.contains : "可套用（套用时若后端没给编码会说明原因）")
        : ((p.reason || "没有官方映射证据") + "（已禁用）");
      return el("div", { class: "sim-preset" },
        el("button", { disabled: !enabled, title: p.reason || p.contains || "",
          onclick: () => { apply(p, name).catch(fail); } }, name),
        el("span", { class: "muted" }, "　" + (p.template_id !== undefined ? "模板 " + p.template_id + "　" : "") + note));
    }));
  }

  function schemeSummary(s, verbose) {
    const parts = [];
    if (s.stargod) parts.push("星神 " + s.stargod.filter(Boolean).length + " 项");
    if (s.astrolabe) parts.push("星轮 " + s.astrolabe.length + " 段");
    if (s.badge) parts.push("元魂 " + s.badge.filter(Boolean).length + " 项");
    if (s.sacred !== undefined && s.sacred !== null) parts.push("源兽神觉已配置");
    const extra = Object.keys(s).filter((k) => !["stargod", "astrolabe", "badge", "sacred"].includes(k));
    if (verbose && extra.length) parts.push("其他字段：" + extra.join("、"));
    return parts.length ? parts.join("；") : "（空）";
  }

  // ------------------------------------------------------------ 拖拽落点（P02）
  // 落点规则全在 side.js 的纯函数 applyDrop 里（好测、与自检页共用），这里只负责显示结果或中文原因。
  function handleDrop(targetTeam, slot, payload) {
    try {
      const result = S.applyDrop(sideOf(targetTeam), slot, payload,
        { team: targetTeam, baseOf, nameOf: (race) => shortName(names[race] || race) });
      selected = slot;
      change(result.side);
      info(result.message);
    } catch (err) { fail(err); }
  }

  // ------------------------------------------------------------ 左栏
  function drawLeft() {
    const side = sideOf(team);
    const mains = side.formation.ps.slice().sort((a, b) => a.p - b.p);
    const occupants = [];
    for (let slot = 0; slot < 9; slot++) S.occupantsAt(side, slot).forEach((o) => occupants.push(Object.assign({ slot }, o)));
    const psychics = occupants.filter((o) => (byRace[o.race] || {}).psychic_skill);
    const hero = heroCandidates(side);
    const curHero = S.heroOf(side);
    const heroIds = hero.list.map((x) => x.id);
    // 候选还在取或取失败时是「未知」，不能判成「无资格」（否则非灵初授予者会被误标）
    const heroKnown = !hero.loading && !hero.error;
    const heroInvalid = !!curHero && heroKnown && !heroIds.some((id) => Number(id) === Number(curHero));
    const ele = S.elementSkillOf(side) || {};

    const heroSelect = el("select", {
      // 没有候选时禁用下拉，但**只要当前有值就必须可用**：否则导入/旧存档里的无资格原值
      // 无处修正（Codex 验收 F13）。此时下拉里只有「无」+「原值无资格」，改选或清空都能走通。
      disabled: !hero.list.length && !curHero,
      onchange: (e) => { change(S.setHero(sideOf(team), e.target.value || null)); },
    },
      el("option", { value: "" }, "无"),
      hero.list.map((x) => el("option", { value: x.id, selected: Number(curHero) === Number(x.id) },
        x.name || (heroSkills.find((s) => Number(s.id) === Number(x.id)) || {}).name || ("英雄技 " + x.id),
        "（授予者：" + x.granters.map((g) => (g.slot + 1) + " 号格 " + shortName(g.name)).join("、")
        + (x.granters.length > 1 ? " 等 " + x.granters.length + " 只" : "") + "）")),
      heroInvalid || (curHero && !heroKnown) ? keepCurrent(curHero, heroIds, "原值无资格") : null);

    const heroReason = hero.list.length ? null
      : el("div", { class: "muted" }, hero.loading
        ? "正在向后端询问本方的英雄技候选（按整个图鉴判定资格）…"
        : (hero.error
          ? "英雄技候选接口不可用（" + hero.error + "），无法判定资格：既不能声称合法，也不按「无资格」处理。"
          : "本方上阵主精灵里没有「超级英雄职业成分 + 非零英雄技」的授予者，英雄技不可选。"));
    const heroWarn = heroInvalid ? el("div", { class: "sim-warn" },
      "存档/代码里的英雄技 " + curHero + " 不属于当前上阵授予者（原值无资格），可以保留查看，但运行会被后端拒绝；请改选或清空。") : null;

    const psychicsSelect = el("select", { onchange: (e) => change(S.setPsychic(sideOf(team), e.target.value || null)) },
      el("option", { value: "" }, "不指定"),
      psychics.map((o) => { const sid = byRace[o.race].psychic_skill;
        return el("option", { value: sid, selected: S.psychicOf(side) === sid }, shortName(names[o.race]) + "（" + sid + "）"); }),
      keepCurrent(S.psychicOf(side), psychics.map((o) => byRace[o.race].psychic_skill), "代码原值"));

    const eleSelect = el("select", {
      disabled: !mains.length,                       // 元能技要指定本方目标格，没有主精灵时先禁用
      onchange: (e) => change(S.setElementSkill(sideOf(team), e.target.value || null,
        ele.targetSlot != null ? ele.targetSlot : mains[0].p)),
    },
      el("option", { value: "" }, "无"),
      elementSkills.map((s) => el("option", { value: s.id, selected: ele.skillId === s.id }, s.name + (s.modeled ? "" : "（部分建模）"))),
      keepCurrent(ele.skillId, elementSkills.map((s) => s.id), "代码原值"));
    const eleReason = mains.length ? null : el("div", { class: "muted" }, "先上阵主精灵才能选元能技（需要指定目标格）。");

    fill(left,
      el("div", {}, el("b", {}, "通灵技"), longText(psychicsSelect, selectedText(psychicsSelect))),
      el("div", {}, el("b", {}, "英雄技"), longText(heroSelect, selectedText(heroSelect)), heroReason, heroWarn),
      el("div", {}, el("b", {}, "契约兽 / 召唤兽 / 神使"), mains.length ? linkBoxFor(side, mains) : el("div", { class: "muted" }, "先放主精灵")),
      el("div", {}, el("b", {}, "元能技"), longText(eleSelect, selectedText(eleSelect)), eleReason,
        ele.skillId ? el("select", { onchange: (e) => change(S.setElementSkillTarget(sideOf(team), Number(e.target.value))) },
          [...new Set(occupants.map((o) => o.slot))].map((slot) => el("option", { value: slot, selected: ele.targetSlot === slot }, "目标 " + (slot + 1) + " 号格"))) : null),
      el("div", { class: "muted" }, el("b", {}, "幻元技"), "　第一版不做"),
      el("div", {}, el("b", {}, "加成"), "　" + AFFIXES[side.affix || 0] + "　", el("button", { onclick: () => openAffix(team, redraw) }, "设置")),
      el("div", {}, el("b", {}, "养成方案"),
        el("button", { onclick: () => {
          const slot = schemeSlot != null ? schemeSlot : selected;
          const occ = slot == null ? [] : S.occupantsAt(side, slot);
          if (!occ.some((o) => o.role === "main")) { fail(new Error("先点一个有主精灵的格子，再打开养成方案")); return; }
          openSchemes(slot);
        } }, "打开方案 1–6"),
        el("span", { class: "muted" }, "　" + (schemeSlot != null ? (schemeSlot + 1) + " 号格" : "（先点格子）"))));
  }

  // 契约/召唤/神使：主人候选按 P10/P11 规则排序，选择保存在 ui 里，重建界面不重置
  function linkBoxFor(side, mains) {
    const box = el("div", {});
    drawLink(box, side, mains);
    return box;
  }

  async function drawLink(box, sideInput, mainsInput) {
    const side = sideOf(team);
    const mains = side.formation.ps.slice().sort((a, b) => a.p - b.p);
    if (!mains.length) { fill(box, el("div", { class: "muted" }, "先放主精灵")); return; }
    const isCarry = ui.kind === "神使";
    const table = [];
    for (const e of mains) {
      const p = byRace[e.r] || {};
      const info = isCarry ? await carryInfo(e.r) : await summonInfo(e.r);
      const hasRelation = isCarry ? (info.candidates || []).length > 0 : (info.contracts || []).length > 0;
      const isSummoner = (((p.job_groups || {})["特殊"]) || []).includes("神召唤师");
      // 职业召唤师 + 官方关系排最前；其他确有官方关系的特殊主体随后；其余不列为合法主人。
      // 后端给了 summoner_rank（0/1/null）就直接采信，缺字段时按 job_groups + 召唤关系回退。
      const rankRaw = info.summoner_rank;
      const rank = isCarry ? (hasRelation ? 0 : 1)
        : (typeof rankRaw === "number" ? rankRaw : (isSummoner && hasRelation ? 0 : (hasRelation ? 1 : 2)));
      table.push({ slot: e.p, race: e.r, name: names[e.r] || e.r, rank, hasRelation, isSummoner,
        reason: isCarry ? (info.available === false ? (info.reason || "携带表不可用") : (hasRelation ? "" : "没有官方可携带的神使"))
          : (hasRelation ? "" : (info.error ? ("读取召唤表失败：" + info.error) : "没有官方召唤关系")) });
    }
    const eligible = table.filter((t) => t.rank < 2).sort((a, b) => a.rank - b.rank || a.slot - b.slot);
    // 用户手动选过的主人才保留（仍合法时）；没手动选过就按当前模式的最佳候选重新默认，
    // 这样切换契约/召唤/神使会刷新候选与默认主人，而不是沿用上一个模式的默认值。
    const best = eligible.length ? eligible[0].slot : null;
    const keep = eligible.some((t) => t.slot === ui.owner) ? ui.owner : null;
    const owner = ui.ownerTouched && keep != null ? keep : best;
    if (owner !== ui.owner) ui.owner = owner;
    const chosen = table.find((t) => t.slot === ui.owner) || null;

    const ownerRow = el("div", {}, "主人：", el("select", { onchange: (e) => {
      ui.owner = Number(e.target.value); ui.ownerTouched = true; ui.race = null; drawLink(box, side, mains);
    } },
      eligible.length ? eligible.map((t) => el("option", { value: t.slot, selected: t.slot === ui.owner },
        (t.slot + 1) + " 号 " + shortName(t.name) + (t.isSummoner ? "（神召唤师）" : "") + (t.rank === 1 ? "（其他有官方关系）" : "")))
        : el("option", { value: "" }, isCarry ? "没有可当主人的主体" : "没有合法主人")));
    const kindRow = el("div", { class: "controls" }, ["契约", "召唤", "神使"].map((k) => el("label", {},
      el("input", { type: "radio", name: "linkkind" + team, checked: ui.kind === k,
        onchange: () => { ui.kind = k; ui.race = null; drawLink(box, side, mains); } }), k)));

    let options = [];
    let optionsNote = "";
    if (!eligible.length) {
      optionsNote = isCarry ? "本方没有可携带神使的主人（需要官方携带关系）" : "本方没有具备官方召唤关系的主人；请先上阵召唤师或与契约精灵有官方关系的主体";
    } else if (chosen) {
      if (isCarry) {
        const info = await carryInfo(chosen.race);
        options = (info.candidates || []).map((c) => ({
          race: (Array.isArray(c.races) && c.races.length ? c.races[0] : c.base_race_id),
          label: (c.label || names[c.base_race_id] || c.base_race_id) + (c.kind ? "（" + c.kind + "）" : ""),
          disabled: c.buildable === false, reason: c.reason || "",
        }));
        optionsNote = info.available === false
          ? (info.reason || "官方携带表不可用")
          : (options.length ? "" : (info.reason || (shortName(chosen.name) + " 没有官方可携带的神使")));
      } else {
        const info = await summonInfo(chosen.race);
        options = (info.contracts || []).map((o) => ({
          race: o.race_id, label: shortName(o.name || o.race_id) + (o.coeff ? "（系数 " + o.coeff + "）" : ""), disabled: false, reason: "",
        }));
        optionsNote = info.error ? ("读取召唤表失败：" + info.error)
          : (options.length ? "" : (info.reason || (shortName(chosen.name) + " 没有官方召唤关系")));
      }
    }
    if (!options.some((o) => o.race === ui.race)) ui.race = null;
    const cur = chosen && ui.owner != null ? mains.find((e) => e.p === ui.owner) : null;
    const currentText = cur && cur.a
      ? "当前：" + shortName(names[cur.a.r] || cur.a.r) + "（" + (cur.ar === 1 ? "召唤" : cur.ar === 2 ? "神使" : "契约") + "，" + (cur.a.p + 1) + " 号格）"
      : "当前：无";
    const empty = [];
    for (let slot = 0; slot < 9; slot++) if (!S.occupantsAt(side, slot).length) empty.push(slot);
    const raceSelect = el("select", { onchange: (e) => { ui.race = Number(e.target.value) || null; } },
      el("option", { value: "" }, options.length ? "选择精灵…" : (optionsNote || "没有可选精灵")),
      options.map((o) => el("option", { value: o.race, selected: Number(ui.race) === Number(o.race), disabled: o.disabled },
        o.label + (o.disabled ? "（不可用：" + (o.reason || "缺模板/面板") + "）" : ""))));
    const targetSelect = ui.kind === "神使" ? null : el("select", { onchange: (e) => { ui.target = Number(e.target.value); } },
      el("option", { value: "" }, "放到哪个空格…"), empty.map((s) => el("option", { value: s, selected: ui.target === s }, (s + 1) + " 号格")));

    fill(box,
      ownerRow, kindRow,
      optionsNote ? el("div", { class: "muted" }, optionsNote) : null,
      el("div", { class: "controls" }, longText(raceSelect, selectedText(raceSelect))),
      targetSelect,
      el("div", { class: "controls" },
        el("button", { onclick: () => {
          if (!ui.race) { fail(new Error("先选择精灵")); return; }
          try {
            const next = S.setLink(sideOf(team), ui.owner, ui.race, ui.kind, ui.target, { baseOf });
            change(next);
            info("已设定" + ui.kind + "：" + (ui.owner + 1) + " 号格");
          } catch (err) { fail(err); }
        } }, "设定"),
        cur && cur.a ? el("button", { onclick: () => change(S.clearLink(sideOf(team), cur.p)) }, "解除") : null),
      el("div", { class: "muted" }, currentText));
  }

  // ------------------------------------------------------------ 中栏
  function drawMid() {
    const side = sideOf(team);
    const errors = S.lineupErrors(side, scene().lineup, { baseOf });
    const diag = S.diagnoseSide(side);
    fill(mid,
      renderGrid(team, side, {
        size: "large",
        selected,
        names: Object.assign({}, names, (side.pvp && side.pvp.names) || {}),
        onDropTo: (slot, payload) => handleDrop(team, slot, payload),
        onCell: (slot) => {
          const occ = S.occupantsAt(side, slot);
          if (occ.some((o) => o.role === "main")) schemeSlot = slot;      // 养成方案面板跟着最近点过的主精灵格
          if (selected === slot && occ.length) {
            if (occ.length === 1) openUnit(team, slot, occ[0], change);
            else openModal("选择单位", (box2, close) => box2.append(...occ.map((o) =>
              el("button", { onclick: () => { close(); openUnit(team, slot, o, change); } },
                shortName(names[o.race] || o.race) + (o.kind ? "（" + o.kind + "）" : "")))));
          }
          selected = slot; redraw();
        },
      }),
      el("div", { class: "controls" },
        el("button", { onclick: importCode }, "导入代码"),
        el("button", { onclick: exportCode }, "导出代码"),
        el("button", { onclick: () => { if (selected != null) doRemove(selected); } }, "下阵"),
        el("button", { onclick: () => { if (confirm("清空本方阵容？")) { const keep = sideOf(team);
          change(Object.assign(S.emptySide(), { affix: keep.affix, scene_plugins_off: keep.scene_plugins_off, scene_plugins_add: keep.scene_plugins_add })); } } }, "清空本方"),
        el("button", { onclick: () => { location.hash = "#/sim"; } }, "返回主界面")),
      errors.length ? el("div", { class: "sim-warn" }, errors.join("；")) : null,
      diag.length ? el("div", { class: "sim-warn" }, "存档诊断：" + diag.join("；")) : null,
      el("div", { class: "muted" }, "点格子选中，再点右侧精灵放入；再点一次已选中的格子打开设置。也可以把库里的精灵拖到格子上：拖到空格是放入，拖到已有主精灵的格是替换；拖动格内的精灵到空格＝移动，到另一主精灵格＝交换。"));
  }

  function doRemove(slot) {
    const before = S.elementSkillOf(sideOf(team));
    const occ = S.occupantsAt(sideOf(team), slot);
    if (!occ.length) { fail(new Error((slot + 1) + " 号格没有单位")); return; }
    const next = S.removeAt(sideOf(team), slot);
    const after = S.elementSkillOf(next);
    change(next);
    if (before && before.skillId && before.targetSlot === slot && (!after || after.targetSlot !== before.targetSlot)) {
      info("下阵后元能技的目标格已失效，已一并清除该目标引用。");
    }
  }

  async function change(side) {
    // 英雄技：只在「改之前是合法的、改完不再有授予者」时清除并提示（下阵/替换最后一名授予者）。
    // 导入代码/旧存档里本来就没资格的原值保留下来，界面显示「原值无资格」供修正，不静默删掉。
    // 判定必须用**后端的权威候选**（非灵初授予者也在内），所以先等一下候选刷新。
    const prevSide = sideOf(team);
    const prevHero = S.heroOf(prevSide);
    const prevInfo = heroInfo.key === heroKey(prevSide) ? heroInfo : await refreshHero(prevSide);
    const prevOk = !!prevHero && !prevInfo.loading && !prevInfo.error
      && prevInfo.list.some((h) => Number(h.id) === Number(prevHero));
    setSide(team, side);
    const cur = S.heroOf(side);
    if (cur && prevOk) {
      const nextInfo = heroInfo.key === heroKey(side) ? heroInfo : await refreshHero(side);
      if (!nextInfo.loading && !nextInfo.error && !nextInfo.list.some((h) => Number(h.id) === Number(cur))) {
        setSide(team, S.setHero(sideOf(team), null));
        info("英雄技 " + cur + " 已失效：没有上阵的超级英雄再授予这个技能，已清除该选择。");
      }
    }
    refreshHero(sideOf(team));       // 阵容变了，候选也要重算
    redraw();
  }

  function importCode() {
    openModal("导入阵型代码", (box, close) => {
      const ta = el("textarea", { rows: 4, class: "wide" });
      box.append(ta, el("div", { class: "muted" }, "阵型代码只包含官方字段；自定义养成方案与面板覆盖不随代码导入，重新导入后需要重新设置。"),
        el("div", { class: "controls" }, el("button", { onclick: async () => {
          try { const data = await api.decodeCode(ta.value); const s = sideOf(team);
            // 阵型代码里的 `a` 是阵型加成档位：导入时必须一起带过来（`formation.a` + `affix` 同步），
            // 否则首页显示「无加成」、运行 left_spec.affix=0（浏览器验收第 5 项）。
            const codeAffix = Number(data.formation.a);
            const affix = codeAffix >= 1 && codeAffix <= 9 ? codeAffix : s.affix;
            const formation = Object.assign({}, data.formation,
              { ps: data.formation.ps || [], sc: data.formation.sc || {} }, affix ? { a: affix } : {});
            change(Object.assign(S.emptySide(), { formation: formation, affix: affix,
              scene_plugins_off: s.scene_plugins_off, scene_plugins_add: s.scene_plugins_add, pvp: s.pvp }));
            close(); }
          catch (err) { showError(box, err); }
        } }, "导入"), el("button", { onclick: close }, "取消")));
    });
  }

  async function exportCode() {
    try {
      const data = await api.encodeCode(sideOf(team).formation);
      openModal("阵型代码", (box, close) => {
        const ta = el("textarea", { rows: 4, class: "wide", readonly: true }, data.code);
        box.append(ta, el("div", { class: "sim-warn" }, data.note || "导出代码待游戏验证"),
          el("div", { class: "muted" }, "代码不含：自定义养成方案（方案 1–6）、面板覆盖、插件增减、PVP 实例选择。"),
          el("div", { class: "controls" }, el("button", { onclick: () => { ta.select(); try { document.execCommand("copy"); } catch (e) { /* 手动复制 */ } } }, "复制"),
            el("button", { onclick: close }, "关闭")));
      });
    } catch (err) { fail(err); }
  }

  function drawWarnings() {
    const warnings = getLoadWarnings();
    fill(warnBox, warnings.length ? el("div", { class: "sim-warn" }, "本地存档诊断：" + warnings.join("；")) : null);
  }

  async function drawRight() {
    if (isPvp() && team === 0) { await renderPvpLeft(right, redraw, { handleDrop: (slot, payload) => handleDrop(0, slot, payload), baseOf }); return; }
    if (isPvp() && team === 1) { right.replaceChildren(el("div", { class: "muted" }, "敌方阵容来自抓包，请回主界面「从抓包导入对手」。")); return; }
    await createLibrary(right, {
      team,
      groups: data.groups,
      onDropTo: (slot, payload) => handleDrop(team, slot, payload),
      onPick: (pet) => {
        const target = selected == null ? nextEmpty(sideOf(team)) : selected;
        if (target == null) { fail(new Error("先点一个格子（或把精灵拖到格子上）")); return; }
        try {
          const next = S.placeFromLibrary(sideOf(team), target, pet.race_id, { baseOf });
          // 必须走 change()：库点击也是「替换主精灵」的一种，绕过它就不会触发失效英雄技的清理与提示（F13）
          change(next);
          selected = nextEmpty(sideOf(team));
          info("已把 " + shortName(pet.name || pet.race_id) + " 放到 " + (target + 1) + " 号格");
        } catch (err) { fail(err); }
      },
    });
  }

  function nextEmpty(side) {
    for (let s = 0; s < 9; s++) if (!S.occupantsAt(side, s).length) return s;
    return null;
  }

  function redraw() { drawWarnings(); drawLeft(); drawMid(); }
  redraw();
  await drawRight();
}
