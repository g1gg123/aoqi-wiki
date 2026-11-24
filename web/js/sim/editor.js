// 布阵器：左栏技能与加成、中间 3×3、右侧精灵库（PVP 我方换成代码导入）
// 拖拽入口：库→阵格（放入/替换）、主精灵→空格（移动）/→另一主精灵格（交换）、独立契约/召唤→空格（保持主人）。
// 英雄技资格、召唤师默认、神使候选都读后端 /api/catalog、/api/summon、/api/carry，前端不维护职业编号表。
import { api } from "../api.js";
import { attrIcon, avatar } from "../assets.js";
import { el, fill, shortName, showError } from "../util.js";
import { banner, maybeStart, onPageManifestReload } from "../avatar-sync.js";
import { mountModelBanner } from "../model-sync.js";
import { AFFIXES, TRIAL_SCENE } from "./consts.js";
import * as S from "./side.js";
import { getLoadWarnings, getState, setSide, sideOf } from "./store.js";
import { renderGrid, renderDropZone, carryOccupants, getDragPayload, longTextSelect as longText, selectedOptionText } from "./grid.js";
import { buildIndex, deferRefreshWhileDragging, ensureMeta, racesOfSide } from "./meta.js";
import { createLibrary, loadCatalog, loadCatalogData } from "./library.js";
import { openModal, openUnit } from "./unit.js";
import { affixEmblem, affixMeta, openAffix } from "./affix.js";
import { renderPvpLeft } from "./pvp.js";
import { createHeroChange, createHeroTracker } from "./hero.js";
import * as LINK from "./link.js";

// 下拉里保留「代码/存档原值」这一项，避免显示成「无」而丢掉原值
function keepCurrent(current, ids, label) {
  if (!current || ids.some((id) => Number(id) === Number(current))) return null;
  return el("option", { value: current, selected: true }, label + "（" + current + "）");
}

// 长文本可点击展开的包装见 grid.js 的 longTextSelect（P05）
const selectedText = selectedOptionText;

export async function render(c, params) {
  const team = params.get("side") === "1" ? 1 : 0;
  const isTrialReplay = params.get("from") === "trial-replay";
  const returnHref = isTrialReplay ? "#/trial-replay" : "#/sim";
  const returnLabel = isTrialReplay ? "← 返回试用回放" : "← 返回主界面";
  const data = await loadCatalogData();
  const catalog = await loadCatalog();
  // 这四个映射都随热重载（onReload）重新赋值：新精灵要能立刻出现在精灵库并拖上阵
  let baseOf = S.baseOfMap(catalog);
  // 去重身份（把官方形态组算同一只）只用于「能不能同时上阵」；PVP 实例匹配仍用 baseOf（皮肤本体）
  let dedupeOf = S.dedupeMap(catalog);
  let names = Object.fromEntries(catalog.map((p) => [p.race_id, p.name]));
  let byRace = Object.fromEntries(catalog.map((p) => [p.race_id, p]));
  // 布阵格元信息（属性／基础职业／全部特殊职业）：图鉴一次装入；皮肤与 PVP 对手这类不在
  // [灵初] 列表里的 race 只补一次（ensureSideMeta），渲染始终同步，拖拽中不换 DOM。
  let metaIndex = buildIndex(catalog);
  let metaSeq = 0;
  async function ensureSideMeta() {
    const my = ++metaSeq;
    const next = await ensureMeta(metaIndex, racesOfSide(sideOf(team)), (miss) => api.catalog({ race: miss.join(",") }));
    const changed = next !== metaIndex;
    if (my === metaSeq) metaIndex = next;
    return my === metaSeq && changed;
  }
  let heroSkills = [], elementSkills = [], selfSkills = [], scenes = [];
  try { heroSkills = (await api.heroSkills()).skills; } catch (e) { /* 留空 */ }
  try {
    const options = await api.elementSkills();
    elementSkills = options.skills;
    selfSkills = options.self_skills || [];
  } catch (e) { /* 留空 */ }
  // 幻元技的技能号集合（后端按官方 TransformSkillConfig 的类型 2 给）：前端只用它判定类型，不写死编号
  const selfSkillIds = new Set(selfSkills.map((s) => Number(s.id)));
  try { scenes = (await api.presets()).scenes; } catch (e) { /* 留空 */ }
  let selected = null;
  let schemeSlot = null;                       // 养成方案面板作用的格号
  const msg = el("div", {});
  const warnBox = el("div", {});
  const syncBar = el("div", {});              // 头像补齐状态一行（同步中 / 刚完成 / 失败）
  const modelSyncBar = el("div", {});         // 新精灵检测/自动建模一行（运行中 / 刚热加载 / 有缺口）
  const left = el("div", { class: "sim-side-panel sim-card" });
  const mid = el("div", { class: "sim-board-panel" });
  const right = el("div", { class: "sim-card sim-library-panel" });
  c.replaceChildren(el("h2", {}, (team === 0 ? "左阵（我方）" : "右阵（敌方）") + " 布阵　",
    el("a", { href: returnHref }, returnLabel)), msg, warnBox, syncBar, modelSyncBar,
    el("div", { class: "sim-editor" }, left, mid, right));

  const scene = () => (isTrialReplay ? { name: TRIAL_SCENE, lineup: null } : (scenes.find((s) => s.name === getState().scene) || { name: TRIAL_SCENE, lineup: null }));
  const isPvp = () => (isTrialReplay ? false : getState().scene !== TRIAL_SCENE);
  const fail = (err) => { msg.replaceChildren(); showError(msg, err); };
  const info = (text) => { msg.replaceChildren(el("div", { class: "notice" }, text)); };
  // 用户选择存在组件状态里：重建界面（drawLeft）不把它重置成首项
  const ui = Object.assign(LINK.createLinkState(), { summonCache: new Map(), carryCache: new Map() });
  const carryResults = new Map();
  const carryKindOf = LINK.carryResolver(carryResults);

  // 候选请求按 race 记忆（缓存的是 Promise）：同一 race 的并发调用只发一次请求，乱序返回也不会互相覆盖；
  // 失败按「接口不可用」记下来（不伪造候选），由 link.js 决定是否还有资格与怎么解释。
  function summonInfo(race) {
    if (!ui.summonCache.has(race)) {
      ui.summonCache.set(race, api.summon(race)
        .catch((err) => ({ contracts: [], error: (err && err.message) || String(err) })));
    }
    return ui.summonCache.get(race);
  }
  function carryInfo(race) {
    if (!ui.carryCache.has(race)) {
      ui.carryCache.set(race, api.carry(race)
        .catch((err) => ({ candidates: [], available: false, reason: (err && err.message) || String(err) }))
        .then((info) => { carryResults.set(race, info); return info; }));
    }
    return ui.carryCache.get(race);
  }

  // ------------------------------------------------------------ 英雄技资格（P03）
  // 候选必须来自后端的权威判定（`/api/hero-candidates`，内部就是 `lineup.hero_candidates`，
  // 从**整个图鉴**算）。以前前端只从 `/api/catalog`（只列 `[灵初]` 记录）推算，非灵初授予者
  // （例如 `[神运]苍鹰掠空·阿瑞斯` 5972 授予的 305972）看不到，于是把合法原值误标成
  // 「原值无资格」（浏览器验收第 4 条）。**取不到时是「未知」，不等于「无资格」**。
  let heroInfo = { key: null, list: [], unqualified: [], loading: false, error: null };   // 最近一次取到的候选
  // 按阵容键缓存（R10，逻辑在 hero.js，Node 自检直接驱动）：乱序返回的旧响应只写回它自己的键
  const heroKey = (side) => {
    const pvp = (side && side.pvp) || {};
    if (isPvp() && typeof pvp.code === "string" && pvp.code) return "code:" + pvp.code;
    return "formation:" + JSON.stringify((side && side.formation) || {});
  };
  const heroTracker = createHeroTracker({
    fetchCandidates: (params) => api.heroCandidates(params),
    keyOf: heroKey,
    paramsOf: (key, side) => (key.indexOf("code:") === 0
      ? { code: key.slice(5) } : { formation: JSON.stringify((side && side.formation) || {}) }),
    currentKey: () => heroKey(sideOf(team)),
    onReady: (entry) => { heroInfo = entry; redraw(); },
  });
  const heroCandidates = (side) => heroTracker.candidates(side);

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
  // target 是格号数字或 DROP_ZONE（下阵区）；鼠标 HTML5 drag 与触屏指针拖拽走**同一个**回调。
  function handleDrop(target, payload) {
    try {
      const result = S.applyDrop(sideOf(team), target, payload,
        { team, pvp: isPvp(), baseOf, identityOf: dedupeOf, carryKindOf,
          nameOf: (race) => shortName(names[race] || race) });
      if (target !== S.DROP_ZONE) selected = target;
      change(result.side);
      info(result.message);
    } catch (err) { fail(err); }
  }

  // 当前已打开的侧栏配置弹窗刷新钩子（异步候选回来或改动阵容后同步刷新弹窗内容）
  let modalRefresh = null;

  function unitAvatar(race, labelText) {
    const meta = metaIndex[String(race)] || null;
    return avatar({
      raceId: race,
      name: shortName((meta && meta.name) || names[race] || labelText || String(race)),
      elementId: meta ? meta.element_id : null,
      size: "large",
    });
  }

  function granterRace(granter, occupants) {
    if (!granter) return null;
    if (granter.race != null) return granter.race;
    const occ = (occupants || []).find((o) => o.slot === granter.slot && !(o.role === "link" && o.kind === "神使"))
      || (occupants || []).find((o) => o.slot === granter.slot);
    return occ ? occ.race : null;
  }

  function railTile({ label, title, race, fallbackText, emptyText, cornerTop, cornerBottom, active, warn, muted, customIcon, onclick }) {
    const frameCls = ["sim-rail-frame"];
    if (active) frameCls.push("active");
    if (warn) frameCls.push("warn");
    if (muted) frameCls.push("empty");
    const content = customIcon
      ? customIcon
      : (race != null
        ? unitAvatar(race, fallbackText)
        : (active
          ? el("span", { class: "sim-rail-active-text" }, fallbackText || label)
          : el("span", { class: "sim-rail-unused" }, emptyText || fallbackText || "未使用")));
    return el("button", {
      type: "button",
      class: "sim-rail-tile" + (active ? " active" : "") + (warn ? " warn" : ""),
      title: title || label,
      onclick,
    },
      el("span", { class: frameCls.join(" ") },
        content,
        cornerTop ? el("span", { class: "sim-rail-corner top" }, cornerTop) : null,
        cornerBottom ? el("span", { class: "sim-rail-corner bottom" }, cornerBottom) : null),
      el("span", { class: "sim-rail-label" }, label));
  }

  function openRailModal(title, renderBody) {
    const body = el("div", { class: "sim-rail-modal-body" });
    let closeFn = () => {};
    const drawModal = () => {
      if (body.isConnected === false) { modalRefresh = null; return; }
      renderBody(body, closeFn);
    };
    modalRefresh = drawModal;
    closeFn = openModal(title, (box, close) => {
      const done = () => { modalRefresh = null; close(); };
      closeFn = done;
      renderBody(body, done);
      box.append(body, el("div", { class: "controls" }, el("button", { onclick: done }, "关闭")));
    });
  }

  function sideContext(side) {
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
    const eleCandidates = S.elementSkillCandidates(side, byRace, elementSkills);
    const curEle = S.elementSkillOf(side, selfSkillIds) || {};
    const curEleId = curEle.skillId;
    const eleCandidateIds = eleCandidates.map((x) => x.id);
    const eleInvalid = !!curEleId && !eleCandidateIds.some((id) => Number(id) === Number(curEleId));
    const phantomHolders = S.transformCasters(side)
      .filter((u) => (byRace[u.race] || {}).self_element_skill != null)
      .map((u) => ({ slot: u.slot, race: u.race, main: u.main, skill: byRace[u.race].self_element_skill }));
    const curSelfSkills = S.selfElementSkillsOf(side, selfSkillIds);
    const orphanSelfSkills = curSelfSkills.filter((cs) => !phantomHolders.some((h) => h.slot === cs.casterSlot));
    return {
      mains, occupants, psychics, hero, curHero, heroIds, heroKnown, heroInvalid,
      eleCandidates, curEle, curEleId, eleCandidateIds, eleInvalid,
      phantomHolders, curSelfSkills, orphanSelfSkills,
    };
  }

  function openPsychicModal() {
    openRailModal("通灵技", (body, close) => {
      const side = sideOf(team);
      const { psychics } = sideContext(side);
      const curPsychic = S.psychicOf(side);
      const psychicsSelect = el("select", {
        onchange: (e) => { change(S.setPsychic(sideOf(team), e.target.value || null)); drawModalOrClose(); },
      },
        el("option", { value: "" }, "不指定"),
        psychics.map((o) => {
          const sid = byRace[o.race].psychic_skill;
          return el("option", { value: sid, selected: Number(curPsychic) === Number(sid) }, shortName(names[o.race]) + "（" + sid + "）");
        }),
        keepCurrent(curPsychic, psychics.map((o) => byRace[o.race].psychic_skill), "代码原值"));
      function drawModalOrClose() { if (modalRefresh) modalRefresh(); }

      const cards = el("div", { class: "sim-skill-cards" },
        el("button", {
          type: "button",
          class: "sim-skill-card" + (!curPsychic ? " active" : ""),
          onclick: () => { change(S.setPsychic(sideOf(team), null)); close(); },
        },
          el("span", { class: "sim-skill-card-empty" }, "无"),
          el("span", { class: "sim-skill-card-body" },
            el("b", {}, "不指定"),
            el("span", { class: "muted" }, "不启用通灵技"))),
        psychics.map((o) => {
          const sid = byRace[o.race].psychic_skill;
          const active = Number(curPsychic) === Number(sid);
          return el("button", {
            type: "button",
            class: "sim-skill-card" + (active ? " active" : ""),
            onclick: () => { change(S.setPsychic(sideOf(team), sid)); close(); },
          },
            unitAvatar(o.race),
            el("span", { class: "sim-skill-card-body" },
              el("b", {}, shortName(names[o.race] || o.race)),
              el("span", { class: "muted" }, (o.slot + 1) + " 号格　技能 " + sid)));
        }));

      fill(body,
        cards,
        !psychics.length ? el("div", { class: "muted" }, "本方上阵单位里没有通灵师。") : null,
        el("div", { class: "sim-modal-select-row" }, el("span", { class: "muted" }, "下拉选择："), longText(psychicsSelect, selectedText(psychicsSelect))));
    });
  }

  function openHeroModal() {
    openRailModal("英雄技", (body, close) => {
      const side = sideOf(team);
      const { occupants, hero, curHero, heroIds, heroKnown, heroInvalid } = sideContext(side);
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
            : "本方主精灵或独立契约/召唤精灵里没有「超级英雄职业成分 + 非零英雄技」的授予者，英雄技不可选。"));
      const heroWarn = heroInvalid ? el("div", { class: "sim-warn" },
        "存档/代码里的英雄技 " + curHero + " 不属于当前上阵授予者（原值无资格），可以保留查看，但运行会被后端拒绝；请改选或清空。") : null;

      const cards = el("div", { class: "sim-skill-cards" },
        el("button", {
          type: "button",
          class: "sim-skill-card" + (!curHero ? " active" : ""),
          disabled: !hero.list.length && !curHero,
          onclick: () => { change(S.setHero(sideOf(team), null)); close(); },
        },
          el("span", { class: "sim-skill-card-empty" }, "无"),
          el("span", { class: "sim-skill-card-body" },
            el("b", {}, "无英雄技"),
            el("span", { class: "muted" }, "清空当前英雄技"))),
        hero.list.map((x) => {
          const active = Number(curHero) === Number(x.id);
          const g0 = x.granters && x.granters[0];
          const g0Race = granterRace(g0, occupants);
          const skillName = x.name || (heroSkills.find((s) => Number(s.id) === Number(x.id)) || {}).name || ("英雄技 " + x.id);
          return el("button", {
            type: "button",
            class: "sim-skill-card" + (active ? " active" : ""),
            onclick: () => { change(S.setHero(sideOf(team), x.id)); close(); },
          },
            g0Race != null ? unitAvatar(g0Race, g0 && g0.name) : el("span", { class: "sim-skill-card-empty" }, "英"),
            el("span", { class: "sim-skill-card-body" },
              el("b", {}, skillName),
              el("span", { class: "muted" }, "授予者：" + x.granters.map((g) => (g.slot + 1) + " 号格 " + shortName(g.name)).join("、"))));
        }));

      fill(body,
        heroWarn,
        cards,
        heroReason,
        el("div", { class: "sim-modal-select-row" }, el("span", { class: "muted" }, "下拉选择："), longText(heroSelect, selectedText(heroSelect))));
    });
  }

  function openLinkModal() {
    openRailModal("契约 / 召唤 / 神使", (body) => {
      const side = sideOf(team);
      const { mains, occupants } = sideContext(side);
      const linked = occupants.filter((o) => o.role === "link");
      const curPreview = linked.length ? el("div", { class: "sim-skill-cards" },
        linked.map((u) => el("div", { class: "sim-skill-card active" },
          unitAvatar(u.race),
          el("div", { class: "sim-skill-card-body" },
            el("b", {}, shortName(names[u.race] || u.race)),
            el("span", { class: "muted" }, (u.slot + 1) + " 号格　" + (u.kind || "关联")
              + (u.ownerSlot != null ? "（主人 " + (u.ownerSlot + 1) + " 号格）" : "")))))) : null;
      fill(body,
        curPreview,
        mains.length ? linkBoxFor(side) : el("div", { class: "muted" }, "先放主精灵"));
    });
  }

  function openElementModal() {
    openRailModal("元能技", (body) => {
      const side = sideOf(team);
      const { mains, occupants, eleCandidates, curEle, curEleId, eleCandidateIds, eleInvalid } = sideContext(side);
      const eleSelect = el("select", {
        // 没有候选时禁用下拉，但只要当前有值就必须可用以供改选或清空
        disabled: !eleCandidates.length && !curEleId,
        onchange: (e) => {
          const val = e.target.value || null;
          const targetSlot = curEle.targetSlot != null ? curEle.targetSlot : (mains.length ? mains[0].p : 0);
          changeTransform(S.setElementSkill(sideOf(team), val, targetSlot, selfSkillIds), "element", targetSlot);
        },
      },
        el("option", { value: "" }, "无"),
        eleCandidates.map((s) => el("option", { value: s.id, selected: Number(curEleId) === Number(s.id) },
          s.name + (s.modeled ? "" : (s.unmodeled_reason ? "（未完全建模：" + s.unmodeled_reason + "）" : "（部分建模）"))
          + "（授予者：" + s.granters.map((g) => (g.slot + 1) + " 号格 " + shortName(g.name)).join("、")
          + (s.granters.length > 1 ? " 等 " + s.granters.length + " 只" : "") + "）")),
        eleInvalid ? keepCurrent(curEleId, eleCandidateIds, "原值无资格") : null);

      const eleReason = eleCandidates.length ? null
        : el("div", { class: "muted" }, "本方上阵主精灵与契约/召唤精灵里没有元素师/赋能师，元能技不可选。");
      const eleWarn = eleInvalid ? el("div", { class: "sim-warn" },
        "元能技 " + curEleId + " 不属于当前上阵的元素师（原值无资格），运行会被后端拒绝；请改选或清空。") : null;
      const occupiedSlots = [...new Set(occupants.map((o) => o.slot))];
      const eleTargetSelect = curEleId ? el("select", {
        onchange: (e) => changeTransform(
          S.setElementSkillTarget(sideOf(team), Number(e.target.value), selfSkillIds), "element",
          Number(e.target.value)),
      },
        occupiedSlots.map((slot) => el("option", { value: slot, selected: curEle.targetSlot === slot }, "目标 " + (slot + 1) + " 号格"))) : null;

      const skillCards = el("div", { class: "sim-skill-cards" },
        el("button", {
          type: "button",
          class: "sim-skill-card" + (!curEleId ? " active" : ""),
          disabled: !eleCandidates.length && !curEleId,
          onclick: () => {
            const targetSlot = curEle.targetSlot != null ? curEle.targetSlot : (mains.length ? mains[0].p : 0);
            changeTransform(S.setElementSkill(sideOf(team), null, targetSlot, selfSkillIds), "element", targetSlot);
          },
        },
          el("span", { class: "sim-skill-card-empty" }, "无"),
          el("span", { class: "sim-skill-card-body" },
            el("b", {}, "无元能技"),
            el("span", { class: "muted" }, "清空当前元能技"))),
        eleCandidates.map((s) => {
          const active = Number(curEleId) === Number(s.id);
          const g0 = s.granters[0];
          return el("button", {
            type: "button",
            class: "sim-skill-card" + (active ? " active" : ""),
            onclick: () => {
              const targetSlot = curEle.targetSlot != null ? curEle.targetSlot : (mains.length ? mains[0].p : 0);
              changeTransform(S.setElementSkill(sideOf(team), s.id, targetSlot, selfSkillIds), "element", targetSlot);
            },
          },
            g0 ? unitAvatar(g0.race, g0.name) : el("span", { class: "sim-skill-card-empty" }, "元"),
            el("span", { class: "sim-skill-card-body" },
              el("b", {}, s.name, " ", s.element_name ? attrIcon(s.element, s.element_name, { size: 16 }) : null),
              el("span", { class: "muted" },
                (s.element_name ? "目标变为 " + s.element_name + "　" : "赋能技　")
                + "授予者：" + s.granters.map((g) => (g.slot + 1) + " 号格 " + shortName(g.name)).join("、")
                + (s.modeled ? "" : (s.unmodeled_reason ? "（" + s.unmodeled_reason + "）" : "（部分建模）")))));
        }));

      const targetSection = curEleId ? el("div", {},
        el("h4", {}, "选择作用目标格"),
        el("div", { class: "sim-skill-cards" },
          occupiedSlots.map((slot) => {
            const occ0 = occupants.find((o) => o.slot === slot);
            const active = curEle.targetSlot === slot;
            return el("button", {
              type: "button",
              class: "sim-skill-card" + (active ? " active" : ""),
              onclick: () => changeTransform(S.setElementSkillTarget(sideOf(team), slot, selfSkillIds), "element", slot),
            },
              occ0 ? unitAvatar(occ0.race) : el("span", { class: "sim-skill-card-empty" }, String(slot + 1)),
              el("span", { class: "sim-skill-card-body" },
                el("b", {}, (slot + 1) + " 号格 " + (occ0 ? shortName(names[occ0.race] || occ0.race) : "")),
                el("span", { class: "muted" }, occ0 && occ0.role === "link" ? (occ0.kind || "关联精灵") : "主精灵")));
          })),
        el("div", { class: "sim-modal-select-row" }, el("span", { class: "muted" }, "目标格下拉："), eleTargetSelect)) : null;

      fill(body,
        eleWarn,
        skillCards,
        eleReason,
        targetSection,
        el("div", { class: "sim-modal-select-row" }, el("span", { class: "muted" }, "下拉选择："), longText(eleSelect, selectedText(eleSelect))));
    });
  }

  function openPhantomModal() {
    openRailModal("幻元技", (body) => {
      const side = sideOf(team);
      const { phantomHolders, curSelfSkills, orphanSelfSkills } = sideContext(side);
      const applySelfAttr = (skillId, slot, rawVal, casterLabel) => {
        if (rawVal === "" || rawVal === null || rawVal === undefined) {
          changeTransform(S.setSelfElementSkill(sideOf(team), null, slot, 0, selfSkillIds), "self", slot);
        } else {
          const curSide = sideOf(team);
          const existingOther = S.selfElementSkillsOf(curSide, selfSkillIds).filter((cs) => Number(cs.casterSlot) !== Number(slot));
          if (existingOther.length > 0) {
            const otherSlotsStr = existingOther.map((x) => (x.casterSlot + 1) + " 号格").join("、");
            info("一阵只能有一个幻元技生效：已改为 " + (slot + 1) + " 号格 " + casterLabel + "，清掉了 " + otherSlotsStr + " 的选择。");
          }
          changeTransform(S.setSelfElementSkill(curSide, skillId, slot, Number(rawVal), selfSkillIds), "self", slot);
        }
      };

      const phantomRows = [];
      for (const holder of phantomHolders) {
        const seg = curSelfSkills.find((cs) => cs.casterSlot === holder.slot);
        const skillDef = selfSkills.find((s) => Number(s.id) === Number(holder.skill));
        const attrs = (skillDef && skillDef.attributes) || [];
        const casterLabel = shortName(names[holder.race] || holder.race);
        const attrSelect = el("select", {
          onchange: (e) => applySelfAttr(holder.skill, holder.slot, e.target.value, casterLabel),
        },
          el("option", { value: "", selected: !seg }, "不变换"),
          attrs.map((a) => el("option", {
            value: a.index,
            selected: seg != null && Number(seg.index) === Number(a.index),
          }, (a.name || ("属性 " + a.element)) + (a.name ? "" : "（未知）"))),
          seg && !attrs.some((a) => Number(a.index) === Number(seg.index))
            ? el("option", { value: String(seg.index), selected: true }, "代码原值下标 " + seg.index) : null);

        const attrChips = el("div", { class: "sim-attr-chips" },
          el("button", {
            type: "button",
            class: "sim-attr-chip" + (!seg ? " active" : ""),
            onclick: () => applySelfAttr(holder.skill, holder.slot, "", casterLabel),
          }, "不变换"),
          attrs.map((a) => {
            const active = seg != null && Number(seg.index) === Number(a.index);
            return el("button", {
              type: "button",
              class: "sim-attr-chip" + (active ? " active" : ""),
              onclick: () => applySelfAttr(holder.skill, holder.slot, a.index, casterLabel),
            }, attrIcon(a.element, a.name, { size: 18 }), (a.name || ("属性 " + a.element)) + (a.name ? "" : "（未知）"));
          }));

        phantomRows.push(el("div", { class: "sim-phantom-card" },
          el("div", { class: "sim-phantom-head" },
            unitAvatar(holder.race, casterLabel),
            el("div", { class: "sim-skill-card-body" },
              el("b", {}, (holder.slot + 1) + " 号格 " + casterLabel + (holder.main ? "" : "（契约兽）")),
              el("span", { class: "muted" }, (skillDef && skillDef.name) || ("幻元技 " + holder.skill))),
            attrSelect),
          attrChips));
      }

      for (const orphan of orphanSelfSkills) {
        const orphanSkillDef = selfSkills.find((s) => Number(s.id) === Number(orphan.skillId));
        const orphanAttrs = (orphanSkillDef && orphanSkillDef.attributes) || [];
        const orphanSelect = el("select", {
          onchange: (e) => applySelfAttr(orphan.skillId, orphan.casterSlot, e.target.value, String(orphan.skillId)),
        },
          el("option", { value: "" }, "不变换"),
          orphanAttrs.map((a) => el("option", {
            value: a.index,
            selected: Number(orphan.index) === Number(a.index),
          }, (a.name || ("属性 " + a.element)) + (a.name ? "" : "（未知）"))),
          orphanAttrs.some((a) => Number(a.index) === Number(orphan.index)) ? null
            : el("option", { value: String(orphan.index), selected: true }, "代码原值下标 " + orphan.index));

        phantomRows.push(el("div", { class: "sim-field-row" },
          el("span", { class: "sim-warn" }, "代码原值 " + orphan.skillId + "（" + (orphan.casterSlot + 1) + " 号格）："),
          orphanSelect));
      }

      const phantomReason = phantomRows.length ? null
        : el("div", { class: "muted" }, "本方没有幻元师（上阵主精灵里没有持有幻元技的精灵）。");
      const phantomNote = el("div", { class: "muted" }, "一阵只能有一个幻元技生效");
      const phantomWarn = curSelfSkills.length > 1 ? el("div", { class: "sim-warn" },
        "现有 " + curSelfSkills.length + " 条幻元技，一阵只能有一个生效，运行会被后端拒绝；请只保留一个。") : null;

      fill(body,
        phantomNote,
        phantomWarn,
        phantomRows.length ? phantomRows : phantomReason);
    });
  }

  // ------------------------------------------------------------ 左栏（官方头像图标式竖排）
  function drawLeft() {
    const side = sideOf(team);
    const {
      mains, occupants, psychics, hero, curHero, heroKnown, heroInvalid,
      eleCandidates, curEle, curEleId, eleInvalid,
      phantomHolders, curSelfSkills,
    } = sideContext(side);

    // 1. 通灵技
    const curPsychic = S.psychicOf(side);
    const matchedPsychic = curPsychic
      ? psychics.find((o) => Number(byRace[o.race].psychic_skill) === Number(curPsychic))
      : null;
    const psychicTile = railTile({
      label: "通灵技",
      race: matchedPsychic ? matchedPsychic.race : null,
      fallbackText: curPsychic ? "原值" : null,
      emptyText: "未使用",
      active: !!curPsychic,
      warn: !!curPsychic && !matchedPsychic,
      muted: !curPsychic && !psychics.length,
      cornerBottom: matchedPsychic ? (matchedPsychic.slot + 1) + "格" : (curPsychic ? String(curPsychic) : null),
      title: curPsychic
        ? ("通灵技：" + (matchedPsychic ? shortName(names[matchedPsychic.race] || matchedPsychic.race) + "（" + curPsychic + "）" : "代码原值 " + curPsychic))
        : (psychics.length ? "通灵技：未使用（点击选择）" : "通灵技：本阵无通灵师"),
      onclick: openPsychicModal,
    });

    // 2. 英雄技
    const matchedHero = curHero ? hero.list.find((x) => Number(x.id) === Number(curHero)) : null;
    const heroGranter = matchedHero && matchedHero.granters && matchedHero.granters[0];
    const heroGranterRace = granterRace(heroGranter, occupants);
    const heroSkillName = (matchedHero && matchedHero.name)
      || (heroSkills.find((s) => Number(s.id) === Number(curHero)) || {}).name
      || (curHero ? "英雄技 " + curHero : null);
    const heroTile = railTile({
      label: "英雄技",
      race: heroGranterRace,
      fallbackText: curHero ? (heroInvalid ? "无资格" : (heroKnown ? String(curHero) : "校验中")) : null,
      emptyText: "未使用",
      active: !!curHero,
      warn: heroInvalid,
      muted: !curHero && !hero.list.length,
      cornerBottom: matchedHero && matchedHero.granters.length > 1
        ? "×" + matchedHero.granters.length
        : (heroGranter ? (heroGranter.slot + 1) + "格" : null),
      title: curHero
        ? ("英雄技：" + heroSkillName + (heroInvalid ? "（原值无资格）"
          : (matchedHero ? "（授予者：" + matchedHero.granters.map((g) => (g.slot + 1) + " 号格 " + shortName(g.name)).join("、") + "）" : "")))
        : (hero.list.length ? "英雄技：未使用（点击选择）" : "英雄技：暂无可用授予者"),
      onclick: openHeroModal,
    });

    // 3. 契约兽（契约 / 召唤 / 神使）
    const linkedUnits = occupants.filter((o) => o.role === "link");
    const firstLink = linkedUnits[0] || null;
    const linkTile = railTile({
      label: "契约兽",
      race: firstLink ? firstLink.race : null,
      emptyText: "未使用",
      active: linkedUnits.length > 0,
      muted: !linkedUnits.length && !mains.length,
      cornerBottom: linkedUnits.length > 1
        ? "×" + linkedUnits.length
        : (firstLink ? (firstLink.kind || "关联") : null),
      title: linkedUnits.length
        ? ("契约 / 召唤 / 神使：" + linkedUnits.map((u) => (u.slot + 1) + " 号格 "
          + shortName(names[u.race] || u.race) + (u.kind ? "（" + u.kind + "）" : "")).join("、"))
        : (mains.length ? "契约 / 召唤 / 神使：未使用（点击设定）" : "契约 / 召唤 / 神使：先放主精灵"),
      onclick: openLinkModal,
    });

    // 4. 元能技
    const matchedEle = curEleId ? eleCandidates.find((x) => Number(x.id) === Number(curEleId)) : null;
    const eleDef = curEleId ? elementSkills.find((s) => Number(s.id) === Number(curEleId)) : null;
    const eleGranter = matchedEle && matchedEle.granters && matchedEle.granters[0];
    const eleTile = railTile({
      label: "元能技",
      race: eleGranter ? eleGranter.race : null,
      fallbackText: curEleId ? (eleInvalid ? "无资格" : String(curEleId)) : null,
      emptyText: "未使用",
      active: !!curEleId,
      warn: eleInvalid,
      muted: !curEleId && !eleCandidates.length,
      cornerTop: eleDef && eleDef.element_name ? attrIcon(eleDef.element, eleDef.element_name, { size: 18 }) : null,
      cornerBottom: curEleId && curEle.targetSlot != null ? "→" + (curEle.targetSlot + 1) + "格" : null,
      title: curEleId
        ? ("元能技：" + ((matchedEle && matchedEle.name) || (eleDef && eleDef.name) || curEleId)
          + (eleInvalid ? "（原值无资格）" : "")
          + (curEle.targetSlot != null ? "（目标 " + (curEle.targetSlot + 1) + " 号格"
            + (eleDef && eleDef.element_name ? " → " + eleDef.element_name : "") + "）" : ""))
        : (eleCandidates.length ? "元能技：未使用（点击选择）" : "元能技：本方无元素师/赋能师"),
      onclick: openElementModal,
    });

    // 5. 幻元技
    const firstSelf = curSelfSkills[0] || S.selfElementSkillOf(side, selfSkillIds) || null;
    const selfCaster = firstSelf
      ? (occupants.find((o) => o.slot === firstSelf.casterSlot && o.role === "main")
        || occupants.find((o) => o.slot === firstSelf.casterSlot))
      : null;
    const selfDef = firstSelf ? selfSkills.find((s) => Number(s.id) === Number(firstSelf.skillId)) : null;
    const selfAttr = selfDef && firstSelf
      ? ((selfDef.attributes || []).find((a) => Number(a.index) === Number(firstSelf.index)) || null)
      : null;
    const phantomTile = railTile({
      label: "幻元技",
      race: selfCaster ? selfCaster.race : null,
      fallbackText: firstSelf ? String(firstSelf.skillId) : null,
      emptyText: "未使用",
      active: curSelfSkills.length > 0,
      warn: curSelfSkills.length > 1 || (!!firstSelf && !selfCaster),
      muted: !curSelfSkills.length && !phantomHolders.length,
      cornerTop: selfAttr && selfAttr.name ? attrIcon(selfAttr.element, selfAttr.name, { size: 18 }) : null,
      cornerBottom: curSelfSkills.length > 1
        ? "×" + curSelfSkills.length
        : (firstSelf && firstSelf.casterSlot != null ? (firstSelf.casterSlot + 1) + "格" : null),
      title: firstSelf
        ? ("幻元技：" + (firstSelf.casterSlot != null ? (firstSelf.casterSlot + 1) + " 号格 " : "")
          + (selfCaster ? shortName(names[selfCaster.race] || selfCaster.race) : firstSelf.skillId)
          + (selfAttr && selfAttr.name ? " → " + selfAttr.name : "")
          + (curSelfSkills.length > 1 ? "（现有 " + curSelfSkills.length + " 条，一阵只能生效 1 条）" : ""))
        : (phantomHolders.length ? "幻元技：未使用（点击选择）" : "幻元技：本方没有幻元师"),
      onclick: openPhantomModal,
    });

    // 6. 加成
    const affixId = Number(side.affix || 0);
    const affixInfo = affixMeta(affixId);
    const hasPlugins = (side.scene_plugins_off || []).length > 0 || (side.scene_plugins_add || []).length > 0;
    const affixOn = affixId > 0 || hasPlugins;
    const affixTile = railTile({
      label: "加成",
      customIcon: affixOn ? affixEmblem(affixId, { withSwap: true }) : null,
      emptyText: "未使用",
      active: affixOn,
      muted: !affixOn,
      cornerTop: affixId > 0
        ? el("span", { class: "sim-rail-affix-tag" }, affixInfo.short)
        : (hasPlugins ? el("span", { class: "sim-rail-affix-tag" }, "规则") : null),
      title: "加成：" + (AFFIXES[affixId] || "无加成")
        + ((side.scene_plugins_off || []).length ? "；关闭插件 " + side.scene_plugins_off.length + " 项" : "")
        + ((side.scene_plugins_add || []).length ? "；追加插件 " + side.scene_plugins_add.length + " 项" : ""),
      onclick: () => openAffix(team, redraw),
    });

    // 7. 养成方案
    const targetSchemeSlot = schemeSlot != null ? schemeSlot : selected;
    const schemeOcc = targetSchemeSlot == null ? null : S.occupantsAt(side, targetSchemeSlot).find((o) => o.role === "main");
    const schemeSt = schemeOcc ? S.schemeState(side, schemeOcc.key) : null;
    const schemeTile = railTile({
      label: "养成方案",
      race: schemeOcc ? schemeOcc.race : null,
      emptyText: "选格",
      active: !!schemeOcc,
      muted: !schemeOcc,
      cornerBottom: schemeSt ? "方案" + (schemeSt.index + 1) : null,
      title: schemeOcc
        ? ("养成方案：" + (targetSchemeSlot + 1) + " 号格 " + shortName(names[schemeOcc.race] || schemeOcc.race)
          + "（" + schemeSt.names[schemeSt.index] + "）")
        : "养成方案：先点击一个有主精灵的格子，再打开方案 1–6",
      onclick: () => {
        const slot = schemeSlot != null ? schemeSlot : selected;
        const occ = slot == null ? [] : S.occupantsAt(sideOf(team), slot);
        if (!occ.some((o) => o.role === "main")) { fail(new Error("先点一个有主精灵的格子，再打开养成方案")); return; }
        openSchemes(slot);
      },
    });

    fill(left,
      psychicTile,
      heroTile,
      linkTile,
      eleTile,
      phantomTile,
      affixTile,
      schemeTile);
  }

  // 契约/召唤/神使：主人候选按 P10/P11 规则排序，选择保存在 ui 里，重建界面不重置
  function linkBoxFor(side) {
    const box = el("div", { class: "sim-link" });
    mountLinkBox(box, {
      state: ui, side, names, byRace, baseOf, identityOf: dedupeOf, carryKindOf, team, pvp: isPvp(),
      load: { carry: carryInfo, summon: summonInfo },
      onChange: (next) => change(next), onInfo: info, onFail: fail,
    }).catch(fail);
    return box;
  }

  // ------------------------------------------------------------ 中栏
  function drawMid() {
    const side = sideOf(team);
    const errors = S.lineupErrors(side, scene().lineup,
      { baseOf, identityOf: dedupeOf, carryKindOf, team, pvp: isPvp() });
    errors.push(...LINK.carryWarnings(side, carryKindOf));
    const diag = S.diagnoseSide(side);
    const c = S.counts(side);
    const elementOverrides = S.elementOverridesOf(side, selfSkillIds, elementSkills, selfSkills);
    const highlights = S.gridHighlights(side, selfSkillIds);
    fill(mid,
      renderGrid(team, side, {
        size: "large",
        selected,
        names: Object.assign({}, names, (side.pvp && side.pvp.names) || {}),
        meta: metaIndex,
        elementOverrides,
        highlights,
        onDropTarget: (target, payload) => handleDrop(target, payload),
        onCell: async (slot) => {
          const occ = await carryOccupants(side, slot);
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
      renderDropZone({ onDropTarget: (target, payload) => handleDrop(target, payload) }),
      el("div", { class: "muted" }, "已上阵 " + c.occupied + "/" + S.occupancyLimit({ team, pvp: isPvp() }) + " 个独立占格单位（主精灵 " + c.mains
        + " ＋ 独立契约/召唤 " + c.links + "；同格神使 " + c.servants + " 只不计）　九格都可自由布置"),
      el("div", { class: "sim-legend" },
        el("span", { class: "sim-legend-item" }, el("span", { class: "sim-legend-swatch summon" }), "契约/召唤精灵"),
        el("span", { class: "sim-legend-item" }, el("span", { class: "sim-legend-swatch effect" }), "元能技/幻元技生效目标")),
      el("div", { class: "controls" },
        el("button", { onclick: importCode }, "导入代码"),
        el("button", { onclick: exportCode }, "导出代码"),
        el("button", { onclick: () => { if (selected != null) doRemove(selected); } }, "下阵"),
        el("button", { onclick: () => { if (confirm("清空本方阵容？")) { const keep = sideOf(team);
          change(Object.assign(S.emptySide(), { affix: keep.affix, scene_plugins_off: keep.scene_plugins_off, scene_plugins_add: keep.scene_plugins_add })); } } }, "清空本方"),
        el("button", { onclick: () => { location.hash = returnHref; } }, isTrialReplay ? "返回试用回放" : "返回主界面")),
      errors.length ? el("div", { class: "sim-warn" }, errors.join("；")) : null,
      diag.length ? el("div", { class: "sim-warn" }, "存档诊断：" + diag.join("；")) : null,
      el("div", { class: "muted" }, "点格子选中，再点右侧精灵放入；再点一次已选中的格子打开设置。也可以拖动：库里的精灵拖到空格是放入、拖到已有主精灵的格是替换；拖动格内的精灵到空格＝移动、到另一主精灵格＝交换、到「拖到这里下阵」＝下阵（格子里任意位置都能起拖，抓着单位名或格子空白拖都可以；单独拖关联精灵那一行只解除它自己）。神使与它的同一本体可以一起上阵（神使与主人同格）。"));
  }

  function doRemove(slot) {
    const before = S.elementSkillOf(sideOf(team), selfSkillIds);
    const occ = S.occupantsAt(sideOf(team), slot);
    if (!occ.length) { fail(new Error((slot + 1) + " 号格没有单位")); return; }
    const next = S.removeAt(sideOf(team), slot);
    const after = S.elementSkillOf(next, selfSkillIds);
    change(next);
    if (before && before.skillId && before.targetSlot === slot && (!after || after.targetSlot !== before.targetSlot)) {
      info("下阵后元能技的目标格已失效，已一并清除该目标引用。");
    }
  }

  // 英雄技：只在「改之前是合法的、改完不再有授予者」时清除并提示（下阵/替换最后一名授予者）。
  // 导入代码/旧存档里本来就没资格的原值保留下来，界面显示「原值无资格」供修正，不静默删掉。
  // R10：阵容立即原子保存；旧响应不能清掉之后重新上阵得到的合法英雄技，也不能把阵容改回旧状态（hero.js）。
  // 元能技：改前合法、改后失去最后一名授予者时清除并提示；原值无资格不自动清除。
  const change = createHeroChange({
    tracker: heroTracker,
    getSide: () => sideOf(team),
    setSide: (s) => {
      const prev = sideOf(team);
      const cleaned = S.cleanInvalidElementSkill(s, prev, byRace, selfSkillIds);
      if (cleaned.cleared) {
        info("元能技 " + cleaned.clearedSkillId + " 已失效：没有上阵的元素师再授予这个技能，已清除该选择。");
        s = cleaned.side;
      }
      setSide(team, s);
    },
    heroOf: S.heroOf,
    setHero: S.setHero,
    redraw: () => redraw(),
    info: (msg) => info(msg),
  });

  // 转换技互斥（规格 2026-10-12 第 4 节）：同一只精灵不能同时被元素技改属性又用幻元技改属性。
  // 客户端是「后设置的清掉前一个」，这里也按同一口径：写入后若两者指向同一格，清掉同格的另一条并中文提示。
  // `kind` 指明本次改的是哪一条（"element" 元素技/赋能技、"self" 幻元技），`slot` 是它的格
  // （元素技=目标格，幻元技=施放者格）。后端仍会独立拒绝非法组合。
  function changeTransform(next, kind, slot) {
    if (next && slot != null) {
      if (kind === "element") {
        const selfList = S.selfElementSkillsOf(next, selfSkillIds);
        const selfCur = selfList.find((x) => Number(x.casterSlot) === Number(slot));
        if (selfCur) {
          const cleaned = S.setSelfElementSkill(next, null, slot, 0, selfSkillIds);
          info("同一精灵不能同时被元素技与幻元技改属性：已清掉该格的幻元技条目。");
          change(cleaned);
          return;
        }
      } else if (kind === "self") {
        const selfList = S.selfElementSkillsOf(next, selfSkillIds);
        const hasSelfAtSlot = selfList.some((x) => Number(x.casterSlot) === Number(slot));
        const eleCur = S.elementSkillOf(next, selfSkillIds);
        if (hasSelfAtSlot && eleCur && eleCur.skillId && Number(eleCur.targetSlot) === Number(slot)) {
          const cleaned = S.setElementSkill(next, null, null, selfSkillIds);
          info("同一精灵不能同时被元素技与幻元技改属性：已清掉元能技（元素技）条目。");
          change(cleaned);
          return;
        }
      }
    }
    change(next);
  }

  function importCode() {
    openModal("导入阵型代码", (box, close) => {
      const ta = el("textarea", { rows: 4, class: "wide" });
      box.append(ta, el("div", { class: "muted" }, "阵型代码只包含官方字段；自定义养成方案与面板覆盖不随代码导入，重新导入后需要重新设置。"),
        el("div", { class: "controls" }, el("button", { onclick: async () => {
          try { const data = await api.decodeCode(ta.value); const s = sideOf(team);
            // 阵型代码里的 `a` 是阵型加成档位：导入时必须一起带过来（`formation.a` + `affix` 同步），
            // 否则首页显示「无加成」、运行 left_spec.affix=0（浏览器验收第 5 项）。
            // 代码显式写 a=0 就是「无加成」（R09），不能退回旧档位；代码没写 a 才沿用当前档位。
            const codeAffix = data.formation.a;
            const hasCodeAffix = Number.isInteger(codeAffix) && codeAffix >= 0 && codeAffix <= 9;
            const affix = hasCodeAffix ? codeAffix : s.affix;
            const formation = Object.assign({}, data.formation,
              { ps: data.formation.ps || [], sc: data.formation.sc || {} }, hasCodeAffix || affix ? { a: affix } : {});
            change(Object.assign(S.emptySide(), { formation: formation, affix: affix,
              scene_plugins_off: s.scene_plugins_off, scene_plugins_add: s.scene_plugins_add, pvp: s.pvp }));
            close(); }
          catch (err) { showError(box, err); }
        } }, "导入"), el("button", { onclick: close }, "取消")));
    });
  }

  async function exportCode() {
    try {
      const side = sideOf(team);
      // 传 affix：导出码里的 `a` 要跟「阵型加成」档位一致（`formation.a` 只在导入代码时写入）
      const data = await api.encodeCode(side.formation, side.affix);
      // game_code 是游戏能导入的官方算法版本；warnings 是规范化与自检提示（灰字列出）
      const code = data.game_code || data.code || "";
      const warnings = data.game_warnings || [];
      openModal("阵型代码", (box, close) => {
        const ta = el("textarea", { rows: 4, class: "wide", readonly: true }, code);
        // 原生 append 会把 null 插成文字「null」：没有提示时不放这一行
        box.append(ta);
        if (warnings.length) box.append(el("div", { class: "muted" }, "提示：" + warnings.join("；")));
        box.append(
          el("div", { class: "sim-warn" }, data.note || "导出代码待游戏验证"),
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

  // 精灵库句柄：头像补齐后只需 `refresh()`（只重画列表，不动筛选与页码——`st` 在 createLibrary 闭包里）
  let libHandle = null;
  // 热重载后重拉到的图鉴（新精灵插件 / 新图鉴记录）：重建精灵库时直接用它，绕过模块级缓存
  let catalogFresh = null;

  async function drawRight() {
    if (isPvp() && team === 0) { await renderPvpLeft(right, redraw, { handleDrop, baseOf }); return; }
    if (isPvp() && team === 1) { right.replaceChildren(el("div", { class: "muted" }, "敌方阵容来自抓包或排行榜守阵，请回主界面「从抓包导入对手」/「从排行榜导入」。")); return; }
    libHandle = await createLibrary(right, {
      team,
      groups: data.groups,
      catalog: catalogFresh || undefined,
      onDropTarget: handleDrop,
      onPick: (pet) => {
        const target = selected == null ? nextEmpty(sideOf(team)) : selected;
        if (target == null) { fail(new Error("先点一个格子（或把精灵拖到格子上）")); return; }
        try {
          const next = S.placeFromLibrary(sideOf(team), target, pet.race_id,
            { baseOf, identityOf: dedupeOf, carryKindOf, team, pvp: isPvp() });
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

  const refreshMid = deferRefreshWhileDragging(
    () => !!getDragPayload() || document.body.classList.contains("sim-dragging"), drawMid);
  function redraw() {
    drawWarnings(); drawLeft(); drawMid();
    if (modalRefresh) modalRefresh();
    // 元信息补齐是**异步一次**的：拿到后再重画中栏；期间格子照常可拖（不打断拖拽、不换落点 DOM）
    ensureSideMeta().then((fresh) => { if (fresh) { drawLeft(); refreshMid(); } }).catch(() => {});
    const pending = sideOf(team).formation.ps.filter((e) => e.a && Number(e.ar) === 2 && !carryResults.has(e.r));
    if (pending.length) Promise.all(pending.map((e) => carryInfo(e.r))).then(() => { drawLeft(); refreshMid(); });
  }
  redraw();
  await drawRight();

  // 头像补齐完成 → 清单重新加载 → 九宫格就地重画 + 精灵库只刷列表（筛选/页码不变，不刷新页面）
  onPageManifestReload(c, () => {
    redraw();
    if (libHandle && typeof libHandle.refresh === "function") libHandle.refresh();
  });
  // 新精灵检测/自动建模：首次拉一次状态，任务在跑就每 3 秒跟进度；切页面（hashchange）自动清理定时器。
  // 热重载生效后重拉一次图鉴并重建精灵库（新精灵不用整页刷新就能拖上阵）。
  mountModelBanner(modelSyncBar, {
    onReload: async () => {
      try {
        const fresh = await api.catalog();
        if (fresh && Array.isArray(fresh.pets)) {
          // 名称 / 本体 / 去重身份 / 元信息一起换掉，精灵库与九宫格都按新图鉴显示
          catalogFresh = fresh;
          baseOf = S.baseOfMap(fresh.pets);
          dedupeOf = S.dedupeMap(fresh.pets);
          names = Object.fromEntries(fresh.pets.map((p) => [p.race_id, p.name]));
          byRace = Object.fromEntries(fresh.pets.map((p) => [p.race_id, p]));
          metaIndex = buildIndex(fresh.pets);
        }
      } catch (err) {
        catalogFresh = null;                       // 拉不到就退回旧图鉴，不影响已有布局
      }
      try {
        await drawRight();
        redraw();
        info("新精灵插件已热加载：图鉴与精灵库已就地刷新");
      } catch (err) {
        // 重建失败保持原界面（提示条仍写着已热加载，用户可手动刷新）
      }
    },
  });
  // 打开布阵页时自动查一次「有没有新精灵没有头像」：满足条件才起一次后台补齐（失败不弹错）
  let lastStatus = null;
  maybeStart({
    onTick: (job) => { banner(syncBar, Object.assign({}, lastStatus || {}, { job })); },
    onDone: (info) => {
      const current = info.status || Object.assign({}, lastStatus || {}, { job: info.job });
      lastStatus = current;
      const gap = current && current.gap ? current.gap : null;
      banner(syncBar, current, gap ? { done: gap } : {});
      if (typeof setTimeout === "function") {
        setTimeout(() => { if (syncBar.isConnected !== false) fill(syncBar); }, 8000);
      }
    },
  }).catch(() => {});
}

// ---------------------------------------------------------------- 关联选择器
// 逻辑（资格、名称回退、候选可用性、过期保护）全在 link.js 的 buildLinkView 里；这里只把视图模型
// 画成 DOM，并把「设定/解除」交回 change()。注入式参数让 Node 自检（web/js/sim/link.selftest.mjs）
// 能真实执行这段渲染与状态逻辑。
export async function mountLinkBox(box, opts) {
  const o = opts || {};
  const ui = o.state;
  const isServant = () => ui.entry === LINK.ENTRY_SERVANT;
  const at = (text) => { if (o.onInfo) o.onInfo(text); };
  const bad = (err) => { if (o.onFail) o.onFail(err); };
  // 重画（换入口/换主人）是「再来一次」：不 await，但先把「设定」禁用，别让用户点到旧快照
  let setButton = null;
  const again = () => { if (setButton) setButton.disabled = true; mountLinkBox(box, o).catch(bad); };
  const vm = await LINK.buildLinkView(ui, { side: o.side, names: o.names, byRace: o.byRace, load: o.load });
  if (!vm) return;                                     // 过期结果：不改状态、不覆盖新界面
  if (vm.mainless) { fill(box, el("div", { class: "muted" }, "先放主精灵")); return; }

  const ownerRow = el("div", {}, "主人：", el("select", { onchange: (e) => {
    ui.owner = Number(e.target.value); ui.ownerTouched = true; ui.race = null; again();
  } },
    vm.owners.length ? vm.owners.map((t) => el("option", { value: t.slot, selected: t.slot === ui.owner },
      (t.slot + 1) + " 号 " + shortName(t.name) + ownerSuffix(t, isServant())))
      : el("option", { value: "" }, isServant() ? "没有可当主人的主体" : "没有合法主人")));
  // 两个主入口：「契约 / 召唤」合并（候选只请求一次 /api/summon）、「神使」（携带入口，含天觉召唤与书灵）
  const entryRow = el("div", { class: "controls" }, LINK.ENTRIES.map((k) => el("label", {},
    el("input", { type: "radio", name: "linkkind" + o.team, checked: ui.entry === k,
      onchange: () => { ui.entry = k; ui.race = null; ui.target = null; again(); } }), k)));

  const raceSelect = el("select", { onchange: (e) => { ui.race = e.target.value === "" ? null : Number(e.target.value); } },
    el("option", { value: "" }, vm.options.length ? "选择精灵…" : (vm.optionsNote || "没有可选精灵")),
    vm.options.map((x) => el("option", { value: x.race, selected: Number(ui.race) === Number(x.race),
      disabled: !x.usable, title: x.title || "" }, x.label)));
  const targetSelect = isServant() ? null
    : el("select", { onchange: (e) => { ui.target = e.target.value === "" ? null : Number(e.target.value); } },
      el("option", { value: "" }, "放到哪个空格…"),
      vm.empty.map((s) => el("option", { value: s, selected: ui.target === s }, (s + 1) + " 号格")));

  setButton = el("button", { disabled: !vm.canSet, onclick: () => {
    // 界面正在重画（换主人/换入口）时旧按钮上的选择已经失效：明确提示，不提交旧主人/旧候选
    if (vm.owner !== ui.owner || vm.entry !== ui.entry) {
      bad(new Error("选择刚变化，候选还没刷新完，请稍候再点「设定」")); return;
    }
    if (!ui.race) { bad(new Error("先选择精灵")); return; }
    try {
      // 写盘用**这次渲染的快照**（vm 就是画在屏幕上的那一份）：换主人/换入口的异步重画还没回来时，
      // 也不会把旧主人或旧入口的种类提交出去。种类：合并入口新建是契约（省略 ar），
      // 已有 ar=1 的召唤继续保留召唤；神使入口写 ar=2。
      const kind = LINK.kindToWrite(vm.entry, vm.current);
      o.onChange(S.setLink(o.side, vm.owner, ui.race, kind, ui.target,
        { baseOf: o.baseOf, identityOf: o.identityOf, carryKindOf: vm.carryKindOf, team: o.team, pvp: o.pvp }));
      at("已设定" + kind + "：" + (vm.owner + 1) + " 号格");
    } catch (err) { bad(err); }
  } }, "设定");

  fill(box,
    ownerRow, entryRow,
    vm.optionsNote ? el("div", { class: "muted" }, vm.optionsNote) : null,
    el("div", { class: "controls" }, longText(raceSelect)),
    targetSelect,
    el("div", { class: "controls" },
      setButton,
      vm.current ? el("button", { onclick: () => o.onChange(S.clearLink(o.side, vm.current.ownerSlot)) }, "解除") : null),
    el("div", { class: "muted" }, vm.currentText));
}

// 主人下拉的补充说明：携带入口标出该主人有哪些携带种类，契约/召唤入口沿用 P10 的排序标记
function ownerSuffix(t, isServant) {
  if (isServant) return t.kinds.length ? "（" + t.kinds.join("、") + "）" : "";
  return (t.isSummoner ? "（神召唤师）" : "") + (t.rank === 1 ? "（其他有官方关系）" : "");
}
