// 精灵设置面板：官方式面板（P07）、强化／抵抗有效值与手工覆盖（P06）、六套养成方案与槽位（P08）、
// 异步一致性（V19）。数据来源优先读 /api/unit-preview 的完整上下文响应与 /api/progression；
// 接口缺字段或未接线时一律显示「未知」+ 中文原因，绝不用假 0 或猜测值顶替。
import { ApiError, api } from "../api.js";
import { el, fill, fmt, shortName } from "../util.js";
import { missingDetail, splitTerms, termDetail } from "./terms.js";
import {
  ELEMENTS, PANEL_ATTACK_KEYS, PANEL_DEFENSE_KEYS, PANEL_POWER_KEYS, PANEL_RATE_KEYS, WB_RANGES,
  WHITEBOARD_RACE, attackKindOf, intText, jobLabelPlain, percentText, setOverrideField,
} from "./consts.js";
import {
  SCHEME_COUNT, clearLink, clearScheme, copyScheme, occupantsAt, removeAt, renameScheme, schemeState,
  setExtra, setForm, setSchemeIndex, togglePlugin, writeScheme,
} from "./side.js";
import { getState, sideOf } from "./store.js";
import { withPreservedScroll } from "./scroll.js";
import {
  STAR_LIMIT, basesAt, canTwinkle, clearStars, equipmentPanelNote, litOnlyText, quotaDetail, quotaFrom,
  quotaText, removeStarAt, segmentsOf, setStarAt, starCandidates, starsAt, toggleActiveAt,
} from "./quota.js";

const PANEL_STAT_KEYS = PANEL_ATTACK_KEYS.concat(PANEL_DEFENSE_KEYS);
const WB_HP_BASE = 5544;                     // 白板开战生命 = 设定值 + 5544（实测 3632～5608 浮动）
// 万变星神 → 只能变成的官方颜色（79 万变金星 → 金，80 万变红星 → 红；后端 scheme.WANDER_TARGET_COLORS 同口径）
const WANDER_COLORS = { 79: "金", 80: "红" };
const isWanderId = (id) => Object.prototype.hasOwnProperty.call(WANDER_COLORS, Number(id));
// 槽值 → { origin: 选择框里的星神（万变时是 79/80）, target: 万变目标或 null }。
// 后端回填用官方编码口径（id = 生效目标、star_id = 原万变星神），这里认出来源编号再显示，不丢 79/80。
export function wanderParts(value) {
  if (!value) return { origin: null, target: null };
  const id = Number(value.id), star = Number(value.star_id || 0);
  if (isWanderId(star) && star !== id) return { origin: star, target: id };
  if (isWanderId(id)) return { origin: id, target: star && star !== id ? star : null };
  return { origin: id, target: null };
}
// 万变来源可选的目标：同颜色、不是万变本身、且在可选白名单内（selectable !== false）
export function wanderTargets(origin, entries) {
  const want = WANDER_COLORS[Number(origin)];
  if (!want) return [];
  return (entries || []).filter((e) => !isWanderId(e.id) && e.color === want && e.selectable !== false);
}

// 星神是否在可选白名单内：后端没给 selectable 字段时按 true 处理
export function isSelectableStargod(item) {
  return !item || item.selectable === undefined || item.selectable === null || item.selectable === true;
}

// 星神颜色选项：先选颜色，再选具体星神
export const STARGOD_COLOR_OPTIONS = [
  { value: "", label: "选择星神颜色…" },
  { value: "红", label: "红色星神" },
  { value: "金", label: "金色星神" },
  { value: "紫", label: "紫色星神" },
  { value: "all", label: "全部颜色" },
];

// 供 stargodPicker 生成下拉条目（纯函数，方便单测与复用）
export function buildStargodOptions(pool, allEntries, value, parts, colorFilter) {
  let selectablePool = (pool || []).filter((e) => isSelectableStargod(e));
  if (colorFilter && colorFilter !== "all") {
    selectablePool = selectablePool.filter((e) => (e.color || "未分类") === colorFilter);
  }
  const options = selectablePool.map((e) => ({
    value: e.id,
    selected: Boolean(value && Number(parts && parts.origin) === Number(e.id)),
    label: (e.name || ("编号 " + e.id)) + "（" + e.id + "）　"
      + (e.color || "未分类") + (e.lingchu === false ? "　灵初前" : "") + (e.plugin ? "　" + e.plugin : ""),
  }));
  // 已装备的条目即使不在可选列表里或被筛选条件挡掉也要保留，避免「确认」误改成别的星神
  if (value && parts && !selectablePool.some((e) => Number(e.id) === Number(parts.origin))) {
    const item = (allEntries || []).find((e) => Number(e.id) === Number(parts.origin))
      || { id: parts.origin, name: "当前装备" };
    const itemColor = item.color || "未分类";
    const matchesColor = !colorFilter || colorFilter === "all" || itemColor === colorFilter;
    if (matchesColor) {
      const notSelectable = item.selectable === false;
      const note = notSelectable ? "，原值（不在可选列表）" : "，当前装备，不在筛选结果里";
      options.unshift({
        value: parts.origin,
        selected: true,
        label: (item.name || ("编号 " + parts.origin)) + "（" + parts.origin + note + "）",
      });
    }
  }
  return options;
}

export function openModal(title, build, opts) {
  const box = el("div", { class: "sim-modal" });
  if (opts && opts.width) box.style.width = opts.width;
  const back = el("div", { class: "sim-modal-back", onclick: (e) => { if (e.target === back) close(); } }, box);
  function close() { back.remove(); }
  box.append(el("h3", {}, title));
  build(box, close);
  document.body.append(back);
  return close;
}

// ---------------------------------------------------------------- 技能词条说明框（规格 2026-10-19 第 2 节）
//
// 同一时间只开一个：说明框插在**技能段落**里（面板关掉时随面板一起消失），能定位就绝对定位到词条下方，
// 面板太窄或拿不到位置时退化成插在词条后的块。document 级监听只在框打开时挂着，关闭（点框外／Esc／✕）
// 立即移除；面板被关掉导致框脱离文档时，下一次点击也会顺手清掉，不留旧监听。
let termPop = null;

function closeTermPop() {
  if (!termPop) return;
  const current = termPop;
  termPop = null;
  if (current.unbind) current.unbind();
  if (current.node && current.node.remove) current.node.remove();
}

function bindTermPopDismiss(anchor, node) {
  const onDocClick = (e) => {
    // 面板被关掉（节点已脱离文档）时自清，避免监听残留
    if (node.isConnected === false) { closeTermPop(); return; }
    if (node.contains(e.target)) return;
    if (anchor && anchor.isConnected !== false && anchor.contains(e.target)) return;
    closeTermPop();
  };
  const onKey = (e) => { if (e.key === "Escape") closeTermPop(); };
  document.addEventListener("click", onDocClick, true);
  document.addEventListener("keydown", onKey, true);
  return () => {
    document.removeEventListener("click", onDocClick, true);
    document.removeEventListener("keydown", onKey, true);
  };
}

// 锚点位置（相对技能段落容器）；拿不到或容器太窄时返回 null → 退化成块
function termPopSpot(anchor, container) {
  const live = anchor && anchor.isConnected !== false && anchor.getBoundingClientRect ? anchor : null;
  const ref = live || (termPop && termPop.node);
  if (!ref || !ref.getBoundingClientRect || !container.getBoundingClientRect) return null;
  const box = container.getBoundingClientRect();
  if (!box.width || box.width < 300) return null;
  const rect = ref.getBoundingClientRect();
  const width = Math.min(420, Math.max(240, box.width - 16));
  return { width, boxHeight: box.height, anchorTop: rect.top - box.top,
           left: Math.min(Math.max(0, rect.left - box.left), Math.max(0, box.width - width - 8)),
           top: rect.bottom - box.top + 6 };
}

function applyTermPopSpot(node, container, spot) {
  if (!spot || !node.style) return;                       // 不定位：按 CSS 的块级显示
  container.style.position = "relative";
  node.style.position = "absolute";
  node.style.width = spot.width + "px";
  node.style.left = spot.left + "px";
  const height = node.offsetHeight || 0;
  // 面板下方放不下就翻到词条上方，仍限制在面板内
  node.style.top = (height && spot.top + height > spot.boxHeight
    ? Math.max(0, spot.anchorTop - height - 6) : spot.top) + "px";
}

// 原文 → 片段节点：known 词条可点开说明，未知词条虚下划线且不可点
function termFragments(text, terms, missing, container, trail) {
  const fragments = splitTerms(text, terms, missing);
  if (!fragments.length) return [String(text === null || text === undefined ? "" : text)];
  return fragments.map((f) => {
    if (f.kind !== "term") return f.text;
    // 官方表没有说明、但别的词条说明引用了它：仍可点开，说明框列出「出现在」哪些词条
    const referable = !f.known && !!missingDetail(f.written, terms);
    if (!f.known && !referable) {
      return el("span", { class: "term missing", title: "官方词条表里没有它的说明" }, f.text);
    }
    const open = (e) => openTermPop(e.currentTarget, f.written, terms, container, trail);
    return el("span", {
      class: f.known ? "term" : "term missing",
      role: "button", tabindex: "0",
      title: f.known ? "查看词条说明" : "官方没有单独说明，点开查看它出现在哪些词条里",
      onclick: open,
      onkeydown: (e) => {
        if (e.key === "Enter" || e.key === " " || e.key === "Spacebar") {
          e.preventDefault();
          open(e);
        }
      },
    }, f.text);
  });
}

// 打开说明框；`trail` 是上一层写法（用于「← 返回」，框内替换内容）
function openTermPop(anchor, written, terms, container, trail) {
  const detail = termDetail(written, terms) || missingDetail(written, terms);
  if (!detail || !container) return;
  // 先量位置：关掉旧框后，框内锚点会一起消失
  const spot = termPopSpot(anchor, container);
  closeTermPop();
  const history = Array.isArray(trail) ? trail.slice() : [];
  const node = el("div", { class: "term-pop" },
    el("div", { class: "term-pop-head" },
      el("b", {}, detail.title),
      detail.typeLabel ? el("span", { class: "term-pop-tag" }, detail.typeLabel) : null,
      el("span", { class: "term-pop-src" }, detail.sourceLabel),
      el("button", { class: "term-pop-close", type: "button", title: "关闭说明",
                     onclick: () => closeTermPop() }, "✕")),
    el("div", { class: "term-pop-desc", style: "white-space:pre-wrap" },
      termFragments(detail.desc, terms, [], container, history.concat([written]))),
    history.length ? el("div", { class: "term-pop-foot" },
      el("button", { class: "term-pop-back", type: "button",
                     onclick: () => openTermPop(anchor, history[history.length - 1], terms, container,
                                                history.slice(0, -1)) }, "← 返回")) : null);
  container.append(node);
  termPop = { node, unbind: bindTermPopDismiss(anchor, node) };
  applyTermPopSpot(node, container, spot);
}

// 保持既有签名：editor.js / pvp.js 的调用不变（需要额外参数时都有默认值）
export function openUnit(team, slot, occ, onChange) {
  closeTermPop();                       // 重开面板时不残留上一次的词条说明框
  const isWb = occ.race === WHITEBOARD_RACE;
  const roleName = occ.role === "main" ? "主精灵" : (occ.kind || "关联精灵");
  const isServant = occ.role === "link" && Number(occ.entry && occ.entry.ar) === 2;
  const key = occ.key || (occ.role === "main" ? "p" + slot : "a" + slot);
  openModal((isWb ? "白板精英" : "精灵设置") + "（" + (slot + 1) + " 号格，" + roleName + "）", (box, close) => {
    const body = el("div", {});
    box.append(body, el("div", { class: "controls" },
      el("button", { onclick: () => {
        const side = sideOf(team);
        // 神使与主人同格：解除神使不能把主人一起下阵
        onChange(isServant ? clearLink(side, occ.ownerSlot == null ? slot : occ.ownerSlot) : removeAt(side, slot));
        close();
      } }, occ.role === "main" ? "下阵" : "解除"),
      el("button", { onclick: close }, "关闭")));
    // 切换形态后 raceId 变了：关掉旧面板、按新形态重开，面板/技能/预览整份刷新
    const reopen = () => {
      closeTermPop();                   // 切形态重开也不留旧说明框与监听
      const next = occupantsAt(sideOf(team), slot)
        .find((o) => (o.key || (o.role === "main" ? "p" + slot : "a" + slot)) === key);
      close();
      if (next) openUnit(team, slot, next, onChange);
    };
    if (isWb) drawWhiteboard(body, team, key, onChange);
    else drawSpirit(body, team, slot, occ, key, onChange, reopen);
  }, { width: "min(940px, 96vw)" });
}

// ---------------------------------------------------------------- 小工具

const muted = (text, title) => el("div", { class: "muted", title: title || null }, text);
const row = (label, value) => el("tr", {}, el("td", {}, label), el("td", {}, value));
// 未知值必须带原因：不显示假 0
const unknown = (reason) => el("span", { class: "muted", title: reason || null }, "未知" + (reason ? "（" + reason + "）" : ""));
const tag = (text, title) => el("span", { class: "badge", title: title || null }, text);
const isPlain = (v) => !!v && typeof v === "object" && !Array.isArray(v);

function asList(v) {
  if (Array.isArray(v)) return v;
  if (isPlain(v)) return Object.values(v).flat();
  return [];
}
function numOr() {
  for (const v of arguments) {
    if (Number.isInteger(v)) return v;
    if (typeof v === "string" && /^\d+$/.test(v)) return Number(v);
    if (Array.isArray(v)) return v.length;
  }
  return 0;
}
function levelsOf(entry) {
  const out = asList((entry && entry.levels) || null).map(Number).filter((x) => Number.isFinite(x));
  if (!out.length && entry && Number.isFinite(Number(entry.level))) out.push(Number(entry.level));
  return out.sort((a, b) => a - b);
}
function padList(list, count) {
  const out = [];
  for (let i = 0; i < count; i++) {
    const item = Array.isArray(list) ? list[i] : null;
    out.push(item === undefined ? null : item);
  }
  return out;
}
function qs(params) {
  const parts = [];
  for (const [k, v] of Object.entries(params || {})) {
    if (v === null || v === undefined || v === "") continue;
    const text = Array.isArray(v) ? v.join(",") : (typeof v === "object" ? JSON.stringify(v) : String(v));
    if (text === "") continue;
    parts.push(encodeURIComponent(k) + "=" + encodeURIComponent(text));
  }
  return parts.length ? "?" + parts.join("&") : "";
}
// 支持取消的取数：快速切换单位／方案时忽略过期响应（序号 + AbortController 双保险）
async function fetchJSON(path, signal) {
  const res = await fetch(path, { cache: "no-store", signal });
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON 响应 */ }
  if (!res.ok) throw new ApiError((data && data.error) || ("请求失败：HTTP " + res.status), res.status, data && data.details);
  return data;
}

let catalogPromise = null;
function loadPets() {
  if (!catalogPromise) {
    catalogPromise = api.catalog().then((d) => d.pets || []).catch((err) => { catalogPromise = null; throw err; });
  }
  return catalogPromise;
}

// 后端 unknown_reasons 的键名（power／power_max 等）与本界面标签的对应
const REASON_ALIAS = { "战斗力": "power", "极限战斗力": "power_max", "天赋": "talent" };
function reasonOf(preview, key, fallback) {
  const table = (preview && (preview.unknown_reasons || preview.reasons)) || {};
  return table[key] || (REASON_ALIAS[key] ? table[REASON_ALIAS[key]] : null) || fallback;
}
// 技能文字里的 <font>／<br> 只做显示清洗，不改内容
function plainText(text) {
  return String(text === null || text === undefined ? "" : text)
    .replace(/<br\s*\/?>/gi, "\n")
    .replace(/<[^>]*>/g, "")
    .replace(/&nbsp;/g, " ")
    .replace(/&lt;/g, "<").replace(/&gt;/g, ">").replace(/&amp;/g, "&");
}
function sourceOf(preview, key) {
  const sources = preview && preview.override_sources;
  if (sources && sources[key]) return sources[key];
  const panelSource = preview && preview.panel_source;
  if (isPlain(panelSource) && panelSource[key]) return panelSource[key];
  if (typeof panelSource === "string" && panelSource) return panelSource;
  return null;
}
// 面板字段 → 显示：比例乘 100（内部 0.6 → 60%），定值显示整数，未知给原因
function statText(key, value, reason) {
  if (value === null || value === undefined || typeof value !== "number" || !Number.isFinite(value)) {
    return unknown(reason || "接口没有返回 " + key);
  }
  if (PANEL_RATE_KEYS.includes(key)) {
    return el("span", { title: "内部值 " + value + "（比例，显示为百分数）" }, percentText(value));
  }
  return el("span", { title: "内部值 " + value }, fmt(value));
}

// ---------------------------------------------------------------- P06 覆盖行

function overrideRow(team, key, field, info, commitOverride) {
  const extra = () => sideOf(team).extras[key] || {};
  const current = () => extra().panel_override || {};
  const has = () => Object.prototype.hasOwnProperty.call(current(), field);
  const input = el("input", { type: "number", min: 0, step: 1, style: "width:110px",
    placeholder: info.effective === null || info.effective === undefined ? "（未知）" : String(info.effective),
    value: has() ? String(current()[field]) : "" });
  const msg = el("span", { class: "muted" });
  const commit = () => {
    const result = setOverrideField(current(), field, input.value);
    if (!result.ok) {                       // 拒绝布尔／负数／非整数／NaN／Infinity／错误字段
      msg.className = "error";
      msg.textContent = result.reason;
      input.value = has() ? String(current()[field]) : "";
      return;
    }
    msg.className = "muted";
    msg.textContent = result.cleared ? "已清除覆盖，恢复计算值" : "已覆盖为 " + result.value;
    commitOverride(setExtra(sideOf(team), key, {
      panel_override: Object.keys(result.override).length ? result.override : undefined,
    }));
  };
  input.addEventListener("change", commit);
  const valueNode = info.effective === null || info.effective === undefined
    ? unknown(info.reason || "预览接口没有返回有效的" + field)
    : el("span", {}, el("b", {}, intText(info.effective)), el("span", { class: "muted" }, "（" + (info.source || "来源未知") + "）"));
  return el("div", { style: "border:1px solid var(--line);padding:6px;margin:6px 0" },
    el("div", {}, el("b", {}, field), "：", valueNode,
      info.overridden ? tag("手工覆盖", "值来自 extras." + key + ".panel_override") : null),
    el("div", { class: "muted" }, info.overridden && info.base !== null && info.base !== undefined
      ? "计算值 " + intText(info.base) + "（" + (info.baseSource || "基础来源") + "）→ 覆盖后 " + intText(info.effective)
      : "覆盖直接替换计算值，不会在计算值上再叠加"),
    el("div", { class: "controls" }, input,
      el("button", { title: "清除覆盖，恢复计算值（不是填 0）", onclick: () => { input.value = ""; commit(); } }, "清除覆盖"),
      msg, el("span", { class: "muted" }, "留空＝清除覆盖；只接受有限非负整数（0 允许）")));
}

// ---------------------------------------------------------------- 白板精英

function drawWhiteboard(body, team, key, onChange) {
  const extra = () => sideOf(team).extras[key] || {};
  const values = () => Object.assign({ "生命": 10000000, "超物攻": 100000, "超魔攻": 100000, "超物防": 100000,
    "超魔防": 100000, element: "27", attack_kind: "魔" }, extra().whiteboard || {});
  const commit = (patch) => {
    onChange(setExtra(sideOf(team), key, { whiteboard: Object.assign(values(), patch || {}) }));
    draw();
  };
  function draw() {
    const cfg = values();
    const hp = Number(cfg["生命"]) || 0;
    const override = extra().panel_override || {};
    const powerRows = PANEL_POWER_KEYS.map((k) => {
      const has = Object.prototype.hasOwnProperty.call(override, k);
      return overrideRow(team, key, k, {
        base: 0, baseSource: "白板面板（后端按 0 计）",
        effective: has ? override[k] : 0,
        source: has ? "手工覆盖" : "白板面板（后端按 0 计）",
        overridden: has, reason: null,
      }, (next) => { onChange(next); draw(); });
    });
    const sliders = Object.keys(WB_RANGES).map((k) => {
      const num = el("input", { type: "number", min: WB_RANGES[k][0], max: WB_RANGES[k][1],
        step: k === "生命" ? 1000000 : 10000, value: cfg[k], style: "width:130px" });
      num.addEventListener("change", (e) => {
        const n = Math.min(WB_RANGES[k][1], Math.max(WB_RANGES[k][0], Math.round(Number(e.target.value) || 0)));
        commit({ [k]: n });
      });
      const rng = el("input", { type: "range", min: WB_RANGES[k][0], max: WB_RANGES[k][1],
        step: k === "生命" ? 1000000 : 10000, value: cfg[k] });
      rng.addEventListener("input", (e) => commit({ [k]: Number(e.target.value) }));
      return row(k, el("span", {}, rng, " ", num));
    });
    withPreservedScroll(body, () => fill(body,
      el("h4", {}, "身份与基础"),
      el("table", {},
        row("名称", "白板精英（[灵初]御界次元·龙尊，" + WHITEBOARD_RACE + "）"),
        row("职业", el("span", {}, "魔法", el("span", { class: "muted" }, "（内部 job 32；白板不吃养成模板）"))),
        row("属性", el("select", { onchange: (e) => commit({ element: e.target.value }) },
          Object.entries(ELEMENTS).map(([k, v]) => el("option", { value: k, selected: String(cfg.element) === k }, v)))),
        row("生命", el("span", {}, el("b", {}, fmt(hp)), el("span", { class: "muted" }, "（白板设定值；后端面板「生命」记 0，只作基础生命用）"))),
        row("开战生命", el("span", {}, el("b", {}, fmt(hp + WB_HP_BASE)), el("span", { class: "muted" },
          "（设定值 + " + WB_HP_BASE + "；实测浮动 3632～5608，英雄技定值另加）"))),
        row("速度", el("span", {}, "0", el("span", { class: "muted" }, "（后端白板面板固定为 0；全阵速度按同一口径把它计为 0）"))),
        row("战斗力／极限战斗力", unknown("白板没有背包战斗力记录，图鉴也没有该字段（power／power_max）")),
        row("天赋", unknown("白板不吃养成模板，没有天赋档位"))),
      el("h4", {}, "属性指标"),
      el("table", {}, sliders,
        PANEL_RATE_KEYS.map((k) => row(k, el("span", {}, "0%", el("span", { class: "muted" }, "（白板面板未设置，引擎按 0 计）"))))),
      el("h4", {}, "强化之力／抵抗之力（P06 有效值与覆盖）"),
      muted("白板面板里这两项后端按 0 计（不是「未知假 0」：后端白板面板明确写 0）；可在下面手工覆盖。"),
      ...powerRows));
  }
  draw();
}

// ---------------------------------------------------------------- 精灵面板

async function drawSpirit(body, team, slot, occ, key, onChange, reopen) {
  const state = { loading: true, error: null, preview: null, prog: null, progError: null, pets: null,
    library: [], msg: null };
  let seq = 0;
  let aborter = null;

  const sideNow = () => sideOf(team);
  const extraNow = () => sideNow().extras[key] || {};
  // PVP 我方手选的背包实例（R11）：键是本体 raceId（阵型里的 r）；预览、「从当前装备另存」与运行读同一个实例
  const instanceNow = () => {
    const side = sideNow();
    const table = team === 0 && side.pvp && side.pvp.instance_choice ? side.pvp.instance_choice : null;
    const v = table ? table[String(occ.race)] : undefined;
    return v === undefined || v === null || v === "" ? null : Number(v);
  };

  async function load(reason) {
    const my = ++seq;
    if (aborter) aborter.abort();
    aborter = new AbortController();
    const signal = aborter.signal;
    state.loading = true;
    // 加载开始时立刻丢掉上一份预览：切换方案/单位后，旧快照属于**别的**方案或单位，
    // 留着会被「从当前装备另存」按新索引写进新方案（Codex 验收 F14）。
    // 另外记住这份请求对应的上下文，回填时再核对一次，防止任何路径拿到过期快照。
    state.preview = null;
    state.previewKey = key;
    state.previewScheme = null;
    state.previewInstance = instanceNow();
    if (reason) state.msg = reason;
    render();
    const side = sideNow();
    const extra = side.extras[key] || {};
    const st = schemeState(side, key);
    state.previewScheme = st.index;
    const pets = await loadPets().catch(() => []);
    if (my !== seq) return;                        // 过期响应：忽略，不覆盖新选择
    const petRow = pets.find((p) => p.race_id === occ.race) || null;
    state.pets = pets;
    let preview = null;
    try {
      preview = await fetchJSON("/api/unit-preview" + qs(Object.assign({
        race_id: occ.race, team, slot, role: occ.role || "main",
        base_race_id: petRow && petRow.base_race_id, scene: getState().scene,
        extras: JSON.stringify(extra), scheme: st.index,
        side: JSON.stringify(sideOf(team)), owner_slot: occ.ownerSlot,
      }, state.previewInstance === null ? {} : { instance_id: state.previewInstance })), signal);
    } catch (err) {
      if (err && err.name === "AbortError") return;
      if (my !== seq) return;
      state.loading = false;
      state.preview = null;
      state.error = err.message || String(err);
      render();
      return;
    }
    if (my !== seq) return;
    let prog = null, progError = null;
    try { prog = await api.progression(occ.race); } catch (err) { prog = null; progError = err.message || String(err); }
    if (my !== seq) return;
    state.preview = preview;
    state.prog = prog;
    state.progError = progError;
    state.loading = false;
    state.error = null;
    render();
  }

  /** 预览快照是否**属于当前上下文**：方案索引与格号都对得上才允许依赖它写入。 */
  function previewFor(schemeIndex) {
    if (state.loading || !state.preview || !state.preview.scheme) return null;
    if (state.previewKey !== key) return null;
    if (Number(state.previewScheme) !== Number(schemeIndex)) return null;
    if (state.previewInstance !== instanceNow()) return null;      // 实例换过：旧快照是另一只的装备
    return state.preview;
  }

  function editScheme(part, value) {
    const side = sideNow();
    const st = schemeState(side, key);
    const cur = Object.assign({}, st.schemes[st.index] || {});
    if (value === null) delete cur[part]; else cur[part] = value;
    onChange(writeScheme(side, key, st.index, cur));
    load("方案已更新，正在刷新预览…");
  }

  function render() {
    const side = sideNow();
    const st = schemeState(side, key);
    const extra = side.extras[key] || {};
    const preview = state.preview;
    const petRow = (state.pets || []).find((p) => p.race_id === occ.race) || null;
    const panel = (preview && preview.panel) || null;
    const overridden = (preview && (preview.overridden || preview.panel)) || null;
    const override = extra.panel_override || {};
    const table = entryTable(state.prog);
    withPreservedScroll(body, () => fill(body,
      headBlock(preview, petRow, extra),
      preview && preview.carry_note ? muted(preview.carry_note) : null,
      preview && preview.book_effects && preview.book_effects.length ? muted("书灵效果：" + preview.book_effects.join("；")) : null,
      state.loading ? muted("正在加载面板（/api/unit-preview + /api/progression）…") : null,
      state.error ? el("div", { class: "error" }, "面板加载失败：" + state.error
        + "　（方案与覆盖仍可编辑保存，但预览值不可信）") : null,
      preview && preview.valid === false ? el("div", { class: "sim-warn" },
        "配置超限／草稿状态：" + ((preview.errors || []).join("；") || "接口标记为无效配置")
        + "。这份配置**不是可运行配置**：面板显示为「配置超限，仅供查看」，运行会被后端拒绝；"
        + "请在天迹星轮卡片里把闪耀取消到 " + ((preview.astrolabe_quota || {}).limit || STAR_LIMIT)
        + " 颗以内（取消闪耀不会卸下星灵）。") : null,
      state.msg ? muted(state.msg) : null,
      sectionIdentity(preview, petRow, panel, overridden, reopen),
      sectionStats(preview, panel, overridden, override),
      sectionGrowth(st, preview, table),
      sectionSkills(preview, petRow),
      sectionPlugins(preview, extra)));
  }

  function headBlock(preview, petRow, extra) {
    const name = (preview && preview.name) || (petRow && petRow.name) || ("raceId " + occ.race);
    const override = extra.panel_override || {};
    const overrideKeys = Object.keys(override);
    const panelSource = preview && preview.panel_source;
    const source = typeof panelSource === "string" ? panelSource
      : (isPlain(panelSource) ? Object.entries(panelSource).map(([k, v]) => k + "：" + v).join("；") : null);
    const elementName = (preview && preview.element_name) || (petRow && petRow.element_name)
      || ELEMENTS[String((preview && preview.element) || (petRow && petRow.element))] || null;
    const baseJob = (preview && preview.base_job) || (petRow && petRow.base_job) || null;
    const special = (preview && preview.special_names) || (petRow && petRow.special_names) || null;
    const specialText = special && special.length ? special.join(" · ")
      : ((preview && preview.job_known !== undefined ? preview.job_known : petRow && petRow.job_known) === false
        ? "未知" : "无");
    return el("div", {},
      el("div", {}, el("b", {}, shortName(name)), "　raceId " + occ.race + "　" + (occ.role === "main" ? "主精灵" : (occ.kind || "关联精灵"))
        + "　格号 " + (slot + 1) + "　extras 键 " + key,
        overrideKeys.length ? tag("手工覆盖", "extras." + key + ".panel_override：" + overrideKeys.join("、")) : null),
      el("div", { class: "sim-unit-meta" }, "属性：" + (elementName || "未知")
        + "　基础：" + (baseJob || "未知") + "　特殊：" + specialText),
      el("div", { class: "muted" }, "面板来源：" + (source || (preview && preview.template_key ? "模板 " + preview.template_key
        : "未知（预览接口未返回 panel_source）")) + (preview && preview.template_key ? "　模板键 " + preview.template_key : "")),
      overrideKeys.length ? el("div", { class: "sim-warn" }, "本单位有手工覆盖：" + overrideKeys.map((k) => k + "=" + override[k]).join("、")
        + "（保存在 extras." + key + ".panel_override，随 localStorage 与阵容存档保留）") : null);
  }

  // 面板字段的显示值 = 生效值（overridden：基础来源 → 当前养成方案 → 手工覆盖）；
  // 与基础值不同时补一行「基础 → 生效」并标出来源，避免把基础值当生效值显示（P06/P07/P08）
  function displayValue(key, value) {
    return PANEL_RATE_KEYS.includes(key) ? percentText(value) : fmt(value);
  }
  function panelValue(preview, base, effective, key) {
    const value = effective ? effective[key] : null;
    if (value === null || value === undefined) return unknown(reasonOf(preview, key, "预览接口未返回 " + key));
    const shown = statText(key, value);
    const baseValue = base ? base[key] : null;
    const source = sourceOf(preview, key);
    if (baseValue !== null && baseValue !== undefined && baseValue !== value) {
      return el("span", {}, shown, el("span", { class: "muted" },
        "　（基础 " + displayValue(key, baseValue) + "（模板／背包）→ 生效 " + displayValue(key, value)
        + (source ? "，来源：" + source : "") + "）"));
    }
    return el("span", {}, shown, source ? el("span", { class: "muted" }, "（来源：" + source + "）") : null);
  }

  // 形态（自由切换）：分组来自官方 `MultipleFormPetConfig.FORM_CONF`（catalog 行的 `forms`），
  // 切换只改这一格的 raceId——普攻/超杀/天命/属性/种族值/专属插件都按新 raceId 自动重装。
  // 同组形态的养成槽位与专属归属一致（官方数据核对），所以不动该格 extras（方案/覆盖/插件）。
  function sectionForm(petRow, reopen) {
    const forms = (petRow && Array.isArray(petRow.forms)) ? petRow.forms : [];
    if (forms.length < 2) return null;
    const current = forms.findIndex((f) => Number(f.race_id) === Number(occ.race));
    const picker = el("select", {
      onchange: async (e) => {
        const race = Number(e.target.value);
        try {
          await onChange(setForm(sideNow(), slot, race, key));
          if (reopen) reopen();                       // raceId 变了：按新形态重开面板，整份刷新
        } catch (err) {
          load("切换形态失败：" + (err && err.message ? err.message : err));
        }
      },
    }, forms.map((f) => el("option", { value: f.race_id, selected: Number(f.race_id) === Number(occ.race) },
      (f.label || ("形态 " + f.race_id)) + "（" + f.race_id + "）")));
    return row("形态", el("span", {},
      picker,
      el("span", { class: "muted" },
        "　形态 " + (current < 0 ? "?" : current + 1) + "/" + forms.length
        + "；切换后普攻/超杀/天命/属性/专属插件按该形态的官方数据重装，养成方案与面板覆盖保留"
        + "（同组形态的养成槽位与专属归属一致）。")));
  }

  function sectionIdentity(preview, petRow, base, effective, reopen) {
    const job = (preview && preview.job) || (petRow && petRow.job);
    const attack = (preview && (preview.attack || preview.attack_kind)) || attackKindOf(job);
    const element = (preview && (preview.element !== undefined ? preview.element : null)) || (petRow && petRow.element);
    const elementName = (preview && preview.element_name) || (petRow && petRow.element_name)
      || ELEMENTS[String(element)] || null;
    const baseJob = (preview && preview.base_job) || (petRow && petRow.base_job) || null;
    const specials = (preview && preview.special_names) || (petRow && petRow.special_names) || null;
    const jobKnown = (preview && preview.job_known !== undefined) ? preview.job_known
      : (petRow && petRow.job_known !== undefined ? petRow.job_known : undefined);
    const duals = (preview && preview.dual_groups) || (petRow && petRow.dual_groups) || [];
    const specialText = specials
      ? (specials.length ? specials.join(" · ") : (jobKnown === false ? "未知" : "无"))
      : (job ? "未知（后端未返回职业显示信息）" : "未知");
    const initial = preview && preview.initial;
    const openHp = initial ? (initial.hp !== undefined && initial.hp !== null ? initial.hp : initial.max_hp) : null;
    const baseHp = base ? base["生命"] : null;
    const effHp = effective ? effective["生命"] : null;
    return el("div", {},
      el("h4", {}, "身份与基础"),
      muted("属性与职业按官方配置显示；基础职业与特殊职业分开，双职只作补充标签，不用组合名替代各项特殊职业。"),
      el("table", {},
        sectionForm(petRow, reopen),
        row("职业", job !== undefined && job !== null && job !== ""
          ? el("span", {}, jobLabelPlain(job),
            el("span", { class: "muted" }, "（内部 job " + job + (attack ? "；攻击类型：" + attack : "") + "）"))
          : unknown("预览接口未返回 job，图鉴也没有该记录")),
        row("属性", elementName || unknown(element !== null && element !== undefined && element !== ""
          ? "属性编号 " + element + " 不在已知映射里（不猜名称）" : "预览接口未返回 element")),
        row("基础职业", baseJob || unknown("后端未返回 base_job（职业编号里没有基础职业成分）")),
        row("特殊职业", specialText === "未知"
          ? unknown("job 字段缺失或无法解析，不能猜特殊职业")
          : el("span", {}, specialText,
            duals.length ? el("span", { class: "muted" }, "　双职标签（补充）：" + duals.join("、")) : null)),
        row("生命", effective && effective["生命"] !== undefined && effective["生命"] !== null
          ? el("span", {}, panelValue(preview, base, effective, "生命"),
            effHp !== baseHp && baseHp !== null ? el("span", { class: "muted" }, "　基础生命 " + fmt(baseHp) + "，当前生效 " + fmt(effHp)) : null,
            el("span", { class: "muted" }, "　（面板生命，不含开战加成）"))
          : unknown(reasonOf(preview, "生命", "预览接口未返回面板生命"))),
        row(preview && preview.carry_kind === "天觉召唤" ? "预计召唤生命" : "开战生命", preview && preview.carry_kind === "书灵"
          ? el("span", { class: "muted" }, "不上场，效果提供给主人") : openHp === null || openHp === undefined
          ? unknown(reasonOf(preview, "开战生命", "预览接口未返回 initial（开战值由 lineup.fill_initial 计算）"))
          : el("span", {}, el("b", {}, fmt(openHp)), el("span", { class: "muted" },
            "（开战值" + (initial && initial.vigour !== undefined ? "，气势 " + fmt(initial.vigour) : "") + "；与基础生命分开标注）"))),
        row("速度", panelValue(preview, base, effective, "速度")),
        row("战斗力", preview && preview.power !== undefined && preview.power !== null ? fmt(preview.power)
          : unknown(reasonOf(preview, "战斗力", "没有真实战斗力字段（模板／试用单位没有 power，只有背包记录才有）"))),
        row("极限战斗力", preview && preview.power_max !== undefined && preview.power_max !== null ? fmt(preview.power_max)
          : unknown(reasonOf(preview, "极限战斗力", "没有真实极限战斗力字段（模板／试用单位没有 power_max）"))),
        row("天赋", talentText(preview)),
        row("等级", preview && preview.level !== undefined && preview.level !== null ? fmt(preview.level)
          : unknown("预览接口未返回 level"))));
  }

  function sectionStats(preview, base, effective, override) {
    const reason = (k) => reasonOf(preview, k, "预览接口未返回 " + k);
    const rows = [];
    for (const k of PANEL_STAT_KEYS) {
      const value = effective && effective[k] !== undefined ? effective[k] : (base ? base[k] : null);
      const has = Object.prototype.hasOwnProperty.call(override, k);
      rows.push(row(k, value === undefined || value === null ? unknown(reason(k))
        : el("span", {}, panelValue(preview, base, effective, k),
          has ? el("span", { class: "muted" }, "　覆盖后 " + displayValue(k, override[k])) : null)));
    }
    for (const k of PANEL_RATE_KEYS) {
      const value = effective && effective[k] !== undefined ? effective[k] : (base ? base[k] : null);
      rows.push(row(k, value === undefined || value === null ? unknown(reason(k)) : panelValue(preview, base, effective, k)));
    }
    const powerRows = PANEL_POWER_KEYS.map((k) => {
      const baseValue = base && base[k] !== undefined ? base[k] : null;
      const has = Object.prototype.hasOwnProperty.call(override, k);
      const effectiveValue = has ? override[k] : (effective && effective[k] !== undefined ? effective[k] : baseValue);
      return overrideRow(team, key, k, {
        base: baseValue, baseSource: sourceOf(preview, k) || "基础来源（模板／背包）",
        effective: effectiveValue,
        source: has ? "手工覆盖" : (sourceOf(preview, k) || "基础来源（模板／背包）"),
        overridden: has, reason: has ? null : reason(k),
      }, (next) => { onChange(next); load("覆盖已更新，正在刷新预览…"); });
    });
    return el("div", {},
      el("h4", {}, "属性指标"),
      muted("比例项按百分数显示（内部 0.6 = 60%，不是 0.6%）；强化之力／抵抗之力是定值，单独列出并按整数显示。显示的是当前生效值，与基础值不同时标出「基础 → 生效」与来源。"),
      el("table", {}, rows),
      el("h4", {}, "强化之力／抵抗之力（P06 有效值与覆盖）"),
      muted("有效值顺序：基础来源（模板／背包）→ 当前养成方案 → 手工覆盖；覆盖直接替换，不叠加。"),
      ...powerRows);
  }

  function sectionGrowth(st, preview, table) {
    const slots = slotInfo(state.prog, preview, (state.pets || []).find((p) => p.race_id === occ.race));
    const scheme = st.schemes[st.index];
    // 装配操作**直接放进「当前装备一览」的卡片**（规格 §2）：不再有单独的收起式编辑区块。
    const part = currentPart(st, preview, "stargod", numOr(slots.stargod));
    return el("div", {},
      el("h4", {}, "养成"),
      schemeBar(st, preview, slots),
      muted("当前方案：" + st.names[st.index] + "（第 " + (st.index + 1) + " 套）"
        + (scheme ? "，已自定义" : "，为空方案：沿用基础来源（模板／背包）")),
      equipmentView(preview, table, slots, st));
  }

  function schemeBar(st, preview, slots) {
    const chips = [];
    // 未启用方案里的问题（超限等）是**草稿诊断**：可以保留修正，但不能切换成有效配置
    const drafts = new Set();
    for (const line of (preview && preview.scheme_drafts) || []) {
      const hit = /方案 (\d+)/.exec(String(line));
      if (hit) drafts.add(Number(hit[1]) - 1);
    }
    for (let i = 0; i < SCHEME_COUNT; i++) {
      const draft = drafts.has(i);
      chips.push(el("span", { class: "chip" + (i === st.index ? " active" : "") + (draft ? " draft" : ""),
        title: (st.schemes[i] ? "已自定义" : "空方案（沿用基础来源）")
          + (draft ? "；该方案是草稿（超限等），切换过来会被后端拒绝，需先修正" : ""),
        onclick: () => { onChange(setSchemeIndex(sideNow(), key, i)); load("已切换到方案 " + (i + 1) + "，重新加载预览…"); } },
        (i + 1) + "：" + st.names[i] + (st.schemes[i] ? "" : "（空）") + (draft ? "（草稿）" : "")));
    }
    const nameInput = el("input", { type: "text", value: st.names[st.index], style: "width:150px", placeholder: "方案名称" });
    // 复制目标默认选「下一套」，避免默认指向自己（同槽复制会被拒绝）
    const copyTo = el("select", {}, Array.from({ length: SCHEME_COUNT }, (_, i) =>
      el("option", { value: i, selected: i === (st.index + 1) % SCHEME_COUNT ? "" : null }, "复制到方案 " + (i + 1))));
    return el("div", {},
      el("div", {}, el("b", {}, "方案 1–6（每个上阵单位独立）"), el("div", { class: "chips" }, chips)),
      el("div", { class: "controls" }, nameInput,
        el("button", { onclick: () => {
          onChange(renameScheme(sideNow(), key, st.index, nameInput.value));
          load("已重命名为「" + (nameInput.value.trim() || st.names[st.index]) + "」");
        } }, "重命名"),
        copyTo,
        el("button", { onclick: () => {
          try {
            const target = Number(copyTo.value);
            onChange(copyScheme(sideNow(), key, st.index, target));
            load("已复制到方案 " + (target + 1) + " 并切换过去");
          } catch (err) { state.msg = err.message; render(); }
        } }, "复制"),
        el("button", { title: "把后端回填的当前装备（模板／背包）存成这一套方案",
          disabled: !previewFor(st.index),
          onclick: () => {
            const snap = previewFor(st.index);
            if (!snap || !snap.scheme) {
              state.msg = state.loading
                ? "正在加载预览，请等加载完成后再「从当前装备另存」（避免把别的方案的装备写进来）"
                : (state.previewInstance !== instanceNow()
                  ? "PVP 实例已切换，当前预览是另一只的装备；请关闭后重新打开精灵设置再另存"
                  : "预览不属于当前方案或没有返回 scheme（当前装备结构），无法另存");
              render();
              return;
            }
            onChange(writeScheme(sideNow(), key, st.index, snap.scheme));
            load("已把当前装备另存为方案 " + (st.index + 1));
          } }, "从当前装备另存"),
        el("button", { title: "清空这一套方案，回落到基础来源",
          onclick: () => { onChange(clearScheme(sideNow(), key, st.index)); load("已清空方案 " + (st.index + 1) + "（回落到基础来源）"); } }, "清空本方案")),
      presetRow(st, state.prog, state.progError));
  }

  function presetRow(st, prog, progError) {
    if (progError) {
      return muted("官方预设：后端 /api/progression 不可用（" + progError + "），预设入口禁用；自定义方案链路照常可用。");
    }
    const presets = (prog && prog.presets) || [];
    if (!presets.length) {
      return muted("官方预设：/api/progression 没有返回 presets（没有官方映射证据时不能凭截图凑数值），入口禁用。");
    }
    const select = el("select", {}, presets.map((p, i) => el("option", { value: i,
      disabled: p.available === false ? true : null },
      (p.name || ("项目模板 " + p.template_id)) + (p.template_id ? "（模板 " + p.template_id + "）" : ""))));
    const desc = el("span", { class: "muted" });
    const applyBtn = el("button", { disabled: true }, "应用预设");
    const sync = () => {
      const p = presets[Number(select.value)] || {};
      const reason = p.reason || (p.available === false ? "没有官方配方证据" : null);
      desc.textContent = "　" + (p.name || "") + (p.template_id ? "（模板 " + p.template_id + "）" : "")
        + (p.contains ? "：" + p.contains : "") + (reason ? "　禁用：" + reason : (p.scheme ? "" : "　（后端未返回结构化方案）"));
      applyBtn.disabled = !(p.scheme && p.available !== false);
    };
    select.addEventListener("change", sync);
    sync();
    applyBtn.addEventListener("click", () => {
      const p = presets[Number(select.value)] || {};
      if (!p.scheme) { state.msg = "该预设没有结构化方案，不能应用（需要 /api/progression 的 presets[i].scheme）"; render(); return; }
      let next = writeScheme(sideNow(), key, st.index, p.scheme);
      next = renameScheme(next, key, st.index, p.name || ("项目模板 " + p.template_id));
      onChange(next);
      load("已应用官方预设「" + (p.name || p.template_id) + "」到方案 " + (st.index + 1));
    });
    return el("div", { class: "controls" }, el("b", {}, "官方预设"), select, applyBtn, desc);
  }

  // ------------------------------------------------------------ 当前装备一览（规格 §2：装配操作并入卡片）
  //
  // 每张卡三层：标题（槽位/位置、名称、等级、状态标签）→ 摘要（简短效果与状态标签）→ 展开详情
  // （完整效果、当前计入情况、战斗支持状态、颜色依据、编号与来源），操作区在摘要下方、详情之上。
  // 展开用原生 <details>，键盘与触屏都能用、不依赖 hover；**展开详情不触发任何装备变更**，
  // 每次写入都是一次原子变更（`setPart`/`editScheme`，纯函数在 side.js/quota.js 里）。

  function equipCard(opts) {
    const o = opts || {};
    const head = el("div", { class: "sim-equip-head" },
      o.slot ? el("span", { class: "sim-equip-slot" }, o.slot) : null,
      el("b", { class: "sim-equip-name", title: o.fullName || o.name || "" }, o.name || "未知"),
      o.level !== undefined && o.level !== null ? el("span", { class: "muted" }, o.level + " 级") : null,
      o.status ? el("span", { class: "sim-equip-status" }, o.status) : null);
    const summary = o.summary
      ? el("div", { class: "sim-equip-summary" }, o.summary)
      : el("div", { class: "sim-equip-summary muted" }, "无简短效果（详情里给出配置依据）");
    const details = el("details", { class: "sim-equip-details" },
      el("summary", {}, o.detailsLabel || "查看完整效果"),
      el("div", { class: "sim-equip-full" }, o.details || "接口没有返回该条目的完整效果与来源（不猜）。"));
    return el("div", { class: "sim-equip-card" + (o.empty ? " empty" : "") + (o.over ? " over" : "") },
      head, summary, o.controls || null, details);
  }

  // 卡内展开的操作区：默认收起，展开不写入任何东西（真正的写入只在按钮/复选框上）
  function inCardPanel(label, nodes) {
    return el("details", { class: "sim-equip-details" },
      el("summary", {}, label),
      el("div", { class: "sim-equip-full" }, nodes));
  }

  function itemLines(table, id, extraNotes) {
    const item = (table && table[String(id)]) || {};
    const notes = [];
    for (const n of extraNotes || []) if (n) notes.push(n);
    if (item.active === false) notes.push("当前未生效");
    return { item, notes };
  }

  // 一件装备的详情行：完整效果、计入情况、战斗支持、颜色依据、编号与来源（技术信息只在详情里）
  function equipDetails(item, extra) {
    const lines = [];
    if (item && item.effect) lines.push(el("div", {}, "完整效果：" + item.effect));
    else lines.push(el("div", { class: "muted" }, "接口没有返回该条目的效果文本。"));
    if (item && item.modeled === true) lines.push(el("div", {}, "战斗效果：已建模（有战斗插件）"));
    else if (item && item.modeled === false) {
      lines.push(el("div", {}, "战斗效果未支持" + (item.reason ? "：" + item.reason : "")));
    } else {
      lines.push(el("div", { class: "muted" }, "战斗支持状态：接口未返回（不声称已支持）"));
    }
    lines.push(el("div", { class: "muted" }, equipmentPanelNote(item, state.preview && state.preview.valid)));
    if (item && item.plugin) lines.push(el("div", { class: "muted" }, "插件：" + item.plugin));
    if (item && item.color) {
      lines.push(el("div", {}, "颜色：" + item.color + (item.color_reason ? "（依据：" + item.color_reason + "）" : "")));
    }
    lines.push(el("div", { class: "muted" }, "编号：" + (item && item.id !== undefined ? item.id : "未知")
      + (extra || "")));
    return lines;
  }

  function statusTags(item, extraTags) {
    const tags = [];
    for (const t of extraTags || []) if (t) tags.push(t);
    if (item && item.active === false) tags.push("当前未生效");
    if (item && item.modeled === false) tags.push("战斗效果未支持");
    return tags;
  }

  function equipmentView(preview, table, slots, st) {
    if (!preview) return el("div", {}, el("h4", {}, "当前装备一览"), muted("加载中…"));
    const equip = preview.equipment || null;
    const scheme = preview.scheme || null;
    if (!equip && !scheme) {
      return el("div", {}, el("h4", {}, "当前装备一览"),
        muted("预览接口没有返回 equipment／scheme，无法列出当前装备（不猜、不伪造）。"));
    }
    const q = quotaFrom(preview, state.prog);
    const groups = [];
    // 三组共用的方案槽位结构：星神卡、星轮卡、元魂卡各自按自己的来源回填（不用编辑器外壳）
    const stgCount = numOr(slots.stargod);
    const stgPart = currentPart(st, preview, "stargod", stgCount);
    const astroCount = asList(slots.astrolabe).length;
    const astroPart = currentPart(st, preview, "astrolabe", astroCount);
    const badgeCountSlots = numOr(slots.badge);
    const badgePart = currentPart(st, preview, "badge", badgeCountSlots);

    // ---- 星神：每格一张卡，卡内「更换／卸下」；名称与等级筛选放在分组标题旁（对所有卡生效）
    const stargodSlots = (scheme && Array.isArray(scheme.stargod) && scheme.stargod) || null;
    const stargodFlat = (equip && Array.isArray(equip.stargod) && equip.stargod) || [];
    const stargodCount = stargodSlots ? stargodSlots.length
      : Math.max(stgCount, stargodFlat.length);
    const stargodEntries = asList(state.prog && state.prog.entries && state.prog.entries.stargod);
    const selectableStargods = stargodEntries.filter((e) => e.selectable !== false);
    const stgFilter = el("input", { type: "text", placeholder: "按名称筛选", style: "width:120px" });
    const stgLevelFilter = el("select", {}, el("option", { value: "" }, "全部等级"),
      uniqueLevels(selectableStargods).map((lv) => el("option", { value: lv }, lv + " 级")));
    const stgRebuilders = [];
    const stgRefresh = () => stgRebuilders.forEach((fn) => fn());
    stgFilter.addEventListener("input", stgRefresh);
    stgLevelFilter.addEventListener("change", stgRefresh);
    const stgOptionsFor = () => selectableStargods
      .filter((e) => !stgFilter.value || String(e.name || "").includes(stgFilter.value))
      .filter((e) => !stgLevelFilter.value || levelsOf(e).includes(Number(stgLevelFilter.value)));
    const stargodCards = [];
    for (let i = 0; i < stargodCount; i++) {
      const value = stargodSlots ? stargodSlots[i] : (stargodFlat[i] || null);
      if (!value) {
        stargodCards.push(equipCard({ slot: "格 " + (i + 1), name: "未装备", empty: true,
          summary: el("span", { class: "muted" }, "空槽（编号保留，不压缩重排）"),
          controls: slots.known.stargod
            ? inCardPanel("装备", [stargodPicker(st, i, stgPart, stgOptionsFor, stgRebuilders, table)])
            : null,
          details: el("div", { class: "muted" }, "该星神槽当前为空。") }));
        continue;
      }
      const parts = wanderParts(value);
      const item = (table.stargod || {})[String(parts.target || parts.origin)] || null;
      const name = (item && item.name) || ("编号 " + parts.origin);
      const notes = [];
      if (parts.target) notes.push("万变目标 " + parts.target);
      const tags = statusTags(item, notes);
      stargodCards.push(equipCard({
        slot: "格 " + (i + 1), name, fullName: name, level: value.level,
        status: tags.length ? tags.join("·") : null,
        summary: item && item.effect ? item.effect : null,
        controls: slots.known.stargod
          ? inCardPanel("更换", [stargodPicker(st, i, stgPart, stgOptionsFor, stgRebuilders, table, value)])
          : null,
        detailsLabel: "查看完整效果与依据",
        details: equipDetails(item, "（槽位 " + (i + 1) + (parts.target ? "，万变来源 " + parts.origin : "") + "）"),
      }));
    }
    groups.push(el("div", { class: "sim-equip-group" },
      el("h5", {}, "星神（" + stgCount + " 格）",
        el("span", { class: "muted" }, "　已装 " + stargodFlat.filter(Boolean).length + " 项；每格一张卡，操作在卡内"),
        stgPart.from === "base" ? tag("基础来源", "以下装备来自模板／背包；改动后整套星神槽按本方案装备（替换，不叠加）") : null),
      slots.known.stargod
        ? el("div", { class: "controls" }, "筛选：", stgFilter, stgLevelFilter,
          stgCount ? null : el("span", { class: "muted" }, "该精灵星神槽上限为 0，不能装备星神"))
        : muted("槽位信息不可用：/api/progression 的 slots.stargod 与图鉴 stargod_slot_max_level 都没有返回，编辑入口禁用（不按截图硬编码格数）。"),
      el("details", { class: "sim-equip-details" }, el("summary", {}, "颜色与分类说明"),
        muted(colorNote(stargodEntries, state.prog))),
      el("div", { class: "sim-equip-cards" }, stargodCards)));

    // ---- 天迹星轮：标题常显 闪耀 X/3　已装备 Y/位置数；基座固定计入、只为核心以外的星灵位置出卡
    const segments = segmentsOf(astroPart.list ? { astrolabe: astroPart.list } : (scheme || {}));
    const flatAstro = (equip && Array.isArray(equip.astrolabe) && equip.astrolabe) || [];
    const positionCount = Math.max(segments.length, astroCount,
      flatAstro.reduce((m, it) => Math.max(m, (it.position_index || 0) + 1), 0));
    const positions = (state.prog && state.prog.astrolabe_positions) || [];
    const entries = astrolabeEntries(state.prog);
    const astroCards = [];
    for (let i = 0; i < positionCount; i++) {
      const posName = positionName(slots, i);
      const pos = positions.find((p) => Number(p.index) === Number(i)) || null;
      const editable = pos ? pos.editable !== false : true;
      const isCore = (pos && pos.slot_role === "核心") || (i === 0 && !pos);
      if (isCore) continue;                       // 核心不是星灵位置，也不再单独出「未装备星灵」卡
      const bases = basesAt(segments, i, q);
      const stars = starsAt(segments, i, q);
      const baseText = bases.length
        ? bases.map((it) => ((table.astrolabe || {})[String(it.id)] || {}).name || ("编号 " + it.id)).join("、")
        : "无基座记录";
      const cand = starCandidates(positions, i, entries, segments, q);
      const cardSlot = posName + "（位置 " + (i + 1) + "）";
      if (!stars.length) {
        astroCards.push(equipCard({ slot: cardSlot, name: "未装备", empty: true,
          summary: el("span", { class: "muted" }, "基座：" + baseText
            + "　装上默认点亮、不闪耀（不受闪耀上限限制）"),
          controls: editable
            ? inCardPanel("装上", [astrolabePicker(st, i, astroPart, entries, cand, q, baseText, pos)])
            : null,
          detailsLabel: "查看位置说明",
          details: el("div", { class: "muted" }, "该位置当前没有星灵（基座保留）。每位置最多 1 颗星灵、跨位置不得重复；"
            + "接口未返回该位置许可集合时不能越界装备。") }));
        continue;
      }
      for (const star of stars) {
        const eq = flatAstro.find((x) => Number(x.position_index) === i && Number(x.id) === Number(star.id)) || null;
        const item = eq || (table.astrolabe || {})[String(star.id)] || null;
        // 未闪耀时「点亮计入什么」取官方条目的 `basic`：普通星灵 +2%、专属星灵 +5%
        // （装备条目 `equipment.astrolabe` 不带 basic，所以按 id 从 /api/progression 条目里取）
        const meta = (table.astrolabe || {})[String(star.id)] || null;
        const litNote = litOnlyText(meta);
        const name = (item && item.name) || ("编号 " + star.id);
        const tags = [];
        tags.push(star.twinkled ? "闪耀" : (star.lit === false ? "未点亮" : "未闪耀（" + litNote + "）"));
        if (item && item.exclusive === true) tags.push("专属星灵");
        for (const t of statusTags(eq, [])) tags.push(t);
        const can = canTwinkle(q, star);
        const twinkleBox = el("input", { type: "checkbox", checked: !!star.twinkled,
          disabled: !can.ok && !star.twinkled,
          title: can.ok ? "闪耀：星灵效果计入面板（闪耀必须点亮）"
            : can.reason });
        twinkleBox.addEventListener("change", (e) => {
          if (!can.ok && e.target.checked) {
            state.msg = can.reason;
            e.target.checked = false;
            return;
          }
          setPart(st, "astrolabe", toggleActiveAt(segments, i, star.id, e.target.checked));
        });
        astroCards.push(equipCard({
          slot: cardSlot, name, level: null,
          status: tags.length ? tags.join("·") : null,
          summary: (eq && eq.effect) || (item && item.twinkle_desc)
            || (item && item.effect) || null,
          over: !!star.twinkled && !!q && !!q.over,
          controls: el("div", { class: "controls" },
            el("label", {}, twinkleBox, "闪耀"),
            !can.ok && !star.twinkled ? el("span", { class: "muted" }, can.reason) : null,
            editable ? el("button", { title: "取消闪耀不会卸下星灵",
              onclick: () => setPart(st, "astrolabe", removeStarAt(segments, q, i, star.id)) }, "卸下") : null,
            editable ? inCardPanel("更换", [astrolabePicker(st, i, astroPart, entries, cand, q, baseText, pos, true)]) : null),
          detailsLabel: "查看完整效果与依据",
          details: equipDetails(Object.assign({}, item, { active: !!star.twinkled }),
            "（星轮位置 " + (i + 1) + "，基座：" + baseText + "；"
            + (star.twinkled ? "闪耀中，计入 twinkle 效果" : (star.lit === false ? "未点亮，面板不计入" : "未闪耀，" + litNote)) + "）"),
        }));
      }
    }
    // 标题下一行固定说明：基础结构（不是卡片、没有操作），名称与数值取 /api/progression 的
    // `astrolabe_bases` 条目（核心 `astrolabe[0]`、连结 `astrolabe[1]` 的 name/basic），取不到写「未返回」。
    const baseLine = [0, 1].map((did) => {
      const entry = astroEntryOf(state.prog, did);
      if (!entry || !entry.name) return "编号 " + did + " 未返回";
      return entry.name + " " + (entry.basic || "未返回");
    }).join("；");
    groups.push(el("div", { class: "sim-equip-group" },
      el("h5", {}, "天迹星轮　",
        el("span", { class: q && q.over ? "sim-equip-over" : "muted" }, quotaText(q))),
      muted("基础结构（始终计入面板）：" + baseLine),
      muted(quotaDetail(q) + (q && q.over
        ? "　超限草稿：这里完整显示真实装备，可用卡内「闪耀」开关取消到 3 颗以内（取消闪耀不会卸下星灵）。"
        : "　面板与运行按同一份生效配置。")),
      slots.known.astrolabe
        ? el("div", { class: "sim-equip-cards" }, astroCards)
        : muted("位置信息不可用：/api/progression 的 slots.astrolabe 与图鉴 astrolabeDefine 都没有返回，编辑入口禁用（不按截图硬编码格数）。"),
      slots.known.astrolabe && editableAny(positions)
        ? el("div", { class: "controls" },
          el("button", { title: "只清可选星灵，核心／连结基座原样保留（基座由方案自动补齐）",
            onclick: () => setPart(st, "astrolabe", clearStars(segments, q)) }, "卸下全部星灵"))
        : null));

    // ---- 元魂：按真实槽位显示通用与专属，卡内「更换／卸下」+「激活」开关
    const badgeSlots = (scheme && Array.isArray(scheme.badge) && scheme.badge) || null;
    const flatBadge = (equip && Array.isArray(equip.badge) && equip.badge) || [];
    const badgeCount = badgeSlots ? badgeSlots.length : Math.max(badgeCountSlots, flatBadge.length);
    const badgeEntriesList = badgeEntries(state.prog);
    const badgeCards = [];
    for (let i = 0; i < badgeCount; i++) {
      const slotValue = (badgePart.list ? badgePart.list[i] : null) || null;
      const parts = [];
      const picker = () => inCardPanel("更换／装备",
        [badgePicker(st, i, badgePart, badgeEntriesList, table, !slotValue || (!slotValue.id && !slotValue.exclusive_id))]);
      if (slotValue && slotValue.id) {
        const item = (table.badge || {})[String(slotValue.id)] || null;
        parts.push(equipCard({ slot: "槽 " + (i + 1), name: (item && item.name) || ("编号 " + slotValue.id),
          level: slotValue.level, status: statusTags(item, ["通用元魂"]).join("·") || null,
          summary: item && item.effect ? item.effect : null,
          controls: picker(),
          detailsLabel: "查看完整效果与依据",
          details: equipDetails(item, "（元魂槽 " + (i + 1) + "，类别：通用）") }));
      }
      if (slotValue && slotValue.exclusive_id) {
        const item = (table.badge || {})[String(slotValue.exclusive_id)] || null;
        const active = !!slotValue.exclusive_active;
        parts.push(equipCard({ slot: "槽 " + (i + 1), name: (item && item.name) || ("编号 " + slotValue.exclusive_id),
          status: active ? "专属元魂·已激活" : "专属元魂·未激活（属性未计入）",
          summary: item && item.effect ? item.effect : null,
          controls: picker(),
          detailsLabel: "查看完整效果与依据",
          details: equipDetails(Object.assign({}, item, { active }), "（元魂槽 " + (i + 1) + "，类别：专属；"
            + (active ? "激活标记已生效" : "第二段为 0 = 未激活，面板不计入") + "）") }));
      }
      if (!parts.length) {
        const flat = flatBadge.filter((x) => (x.slot === undefined ? false : Number(x.slot) === i + 1));
        if (flat.length) {
          for (const one of flat) {
            const item = (table.badge || {})[String(one.id)] || null;
            parts.push(equipCard({ slot: "槽 " + (i + 1), name: (item && item.name) || one.name || ("编号 " + one.id),
              level: one.level, status: [one.kind, one.exclusive_active === false ? "未激活" : null].filter(Boolean).join("·"),
              summary: item && item.effect ? item.effect : (one.effect || null),
              detailsLabel: "查看完整效果与依据",
              details: equipDetails(item || one, "（元魂槽 " + (i + 1) + "）") }));
          }
        } else {
          parts.push(equipCard({ slot: "槽 " + (i + 1), name: "未装备", empty: true,
            summary: el("span", { class: "muted" }, "空槽（编号保留，不压缩重排）"),
            controls: slots.known.badge ? picker() : null,
            details: el("div", { class: "muted" }, "该元魂槽当前为空。") }));
        }
      }
      badgeCards.push(...parts);
    }
    groups.push(el("div", { class: "sim-equip-group" },
      el("h5", {}, "元魂（" + badgeCountSlots + " 槽）",
        el("span", { class: "muted" }, "　通用与专属分开显示，槽号按真实位置；操作在卡内"),
        badgePart.from === "base" ? tag("基础来源", "改动后整套元魂按本方案装备（替换，不叠加）") : null),
      slots.known.badge
        ? (badgeCountSlots ? null
          : muted("该精灵没有可用的元魂槽（图鉴 recBadgeIdStr 为空）。"))
        : muted("槽位信息不可用：/api/progression 的 slots.badge 与图鉴 recBadgeIdStr 都没有返回，编辑入口禁用。"),
      el("div", { class: "sim-equip-cards" }, badgeCards)));

    // ---- 源兽神觉：单独一张来源卡；名称未知时如实显示，编码等技术信息进入详情
    const sacred = (equip && equip.sacred) || (scheme && scheme.sacred) || null;
    groups.push(el("div", { class: "sim-equip-group" },
      el("h5", {}, "源兽神觉", el("span", { class: "muted" }, "　本轮不开放编辑，沿用当前来源")),
      el("div", { class: "sim-equip-cards" }, [sacredCard(sacred)])));

    return el("div", {}, el("h4", {}, "当前装备一览"),
      muted("分四组显示当前**生效**配置，装配操作就在卡片里（「查看完整效果」展开详情不会装备/卸下/提交；"
        + "改动后整套来源替换、不叠加）。"),
      ...groups);
  }

  /** 星轮位置里是否有可编辑项（决定「卸下全部星灵」按钮是否出现）。 */
  function editableAny(positions) {
    return (positions || []).some((p) => p && p.editable !== false && p.slot_role !== "核心");
  }

  /** /api/progression 的星灵条目：可选条目在 `entries.astrolabe`，核心/连结基座在 `astrolabe_bases`。 */
  function astroEntryOf(prog, id) {
    if (!prog) return null;
    const bases = Array.isArray(prog.astrolabe_bases) ? prog.astrolabe_bases.filter(isPlain) : [];
    const hit = bases.find((e) => Number(e.id) === Number(id));
    if (hit) return hit;
    const raw = prog.entries && prog.entries.astrolabe;
    const list = Array.isArray(raw) ? raw.filter(isPlain) : astrolabeEntries(prog);
    return list.find((e) => Number(e.id) === Number(id)) || null;
  }

  function sacredCard(sacred) {
    if (!sacred) {
      return equipCard({ slot: "来源", name: "未返回", empty: true,
        summary: el("span", { class: "muted" }, "接口未返回源兽神觉（沿用基础来源）"),
        details: el("div", { class: "muted" }, "没有源兽神觉编码：可能是基础来源未配置，或接口未返回。") });
    }
    if (typeof sacred === "string") {
      return equipCard({ slot: "来源", name: "编码 " + sacred,
        summary: "沿用基础来源，本轮不开放编辑",
        detailsLabel: "查看编码与说明",
        details: el("div", {}, "编码：" + sacred, el("div", { class: "muted" },
          "源兽神觉配置只有方案编号与星级／阶数，没有名称表；名称未知时不编造。")) });
    }
    const notes = [];
    if (sacred.star_level !== undefined && sacred.star_level !== null) notes.push("星级 " + sacred.star_level);
    if (sacred.stage_level !== undefined && sacred.stage_level !== null) notes.push("阶数 " + sacred.stage_level);
    const name = sacred.name || "名称未知（配置只有方案编号与星级／阶数）";
    return equipCard({ slot: "来源", name,
      summary: notes.join("；") + "；沿用基础来源，本轮不开放编辑",
      detailsLabel: "查看编码与依据",
      details: el("div", {}, el("div", {}, "编码：" + (sacred.id !== undefined ? sacred.id : JSON.stringify(sacred))),
        el("div", { class: "muted" }, sacred.name ? "" : "源兽神觉配置没有名称表，名称如实标为未知。"),
        el("div", { class: "muted" }, "本轮不开放编辑：编码与星级／阶数按当前方案原样沿用。")) });
  }

  function positionName(slots, i) {
    const item = asList(slots.astrolabe)[i];
    if (!item) return "位置 " + (i + 1);
    return typeof item === "string" ? item : (item.kind || item.name || ("位置 " + (i + 1)));
  }

  // ------------------------------------------------------------ 槽位编辑（P08）

  function currentPart(st, preview, part, count) {
    const active = st.schemes[st.index];
    if (active && active[part] !== undefined && active[part] !== null) {
      return { list: padList(active[part], count), from: "scheme" };
    }
    const base = preview && preview.scheme;
    if (base && base[part] !== undefined && base[part] !== null) {
      return { list: padList(base[part], count), from: "base" };
    }
    return { list: padList([], count), from: "none" };
  }
  function setPart(st, part, list) {
    editScheme(part, list.some((x) => x !== null) ? list : null);
  }

  // ------------------------------------------------------------ 卡内装配控件（规格 §2）
  //
  // 每个「更换／装备／装上」都是卡片内的一个收起面板（`inCardPanel`）：控件与按钮只在面板里，
  // 展开面板本身不写入任何东西；真正的写入都是**一次原子变更**（整份列表一起写回，`setPart`），
  // 让后端按同一份规则复核。星轮候选按该位置的实际许可集合过滤（`starCandidates`）。
  //
  // 排版（第一轮验收修正 3）：选择器区域用 `.sim-equip-picker` **纵向分行**——下拉占满卡宽、
  // 勾选与按钮单独一行、提示与位置许可说明各自成行，避免窄卡里逐字竖排或横向溢出。

  /** 卡内提示：成功/中性用 `.sim-picker-msg`，错误加 `.error` 但保留布局类（不与 .error 的盒子样式混用）。 */
  function pickerNote(text, isError) {
    return el("div", { class: "sim-picker-msg" + (isError ? " error" : " muted") }, text || "");
  }

  function setPickerMsg(node, text) {
    node.className = "sim-picker-msg" + (text ? " error" : " muted");
    node.textContent = text || "";
    return !text;
  }

  function stargodPicker(st, index, part, optionsFor, rebuilders, table, value) {
    const list = part.list;
    const parts = wanderParts(value);
    const allStargods = () => asList(state.prog && state.prog.entries && state.prog.entries.stargod);
    const equippedItem = (value && parts.origin && (allStargods().find((e) => Number(e.id) === Number(parts.origin))
      || (table.stargod || {})[String(parts.origin)])) || null;
    const initialColor = (equippedItem && equippedItem.color) || "";
    let currentColor = initialColor || "";

    const colorSelect = el("select", { class: "sim-stargod-color-select", title: "先选择星神颜色" });
    const select = el("select", { class: "sim-stargod-select", title: "具体选择星神" });

    const fillColorOptions = () => {
      const opts = STARGOD_COLOR_OPTIONS.slice();
      if (initialColor && !opts.some((o) => o.value === initialColor)) {
        opts.splice(opts.length - 1, 0, { value: initialColor, label: initialColor + "星神" });
      }
      fill(colorSelect, opts.map((o) => el("option", {
        value: o.value,
        selected: o.value === currentColor ? true : null,
      }, o.label)));
    };
    fillColorOptions();

    const fillOptions = () => {
      if (!currentColor) {
        select.disabled = true;
        fill(select, el("option", { value: "" }, "请先选择星神颜色…"));
        return;
      }
      select.disabled = false;
      const currentSelectedId = Number(select.value);
      const items = buildStargodOptions(optionsFor(), allStargods(), value, parts, currentColor);
      const colorLabel = currentColor === "红" ? "红色"
        : currentColor === "金" ? "金色"
        : currentColor === "紫" ? "紫色"
        : currentColor === "all" ? "" : currentColor;
      const placeholder = items.length
        ? (colorLabel ? "选择" + colorLabel + "星神…" : "选择星神…")
        : "该颜色下无可选星神";
      const options = items.map((it) => el("option", {
        value: it.value,
        selected: currentSelectedId ? Number(it.value) === currentSelectedId : (it.selected ? true : null),
      }, it.label));
      fill(select, el("option", { value: "" }, options.length ? placeholder : "后端未返回可选星神（/api/progression）"), options);
    };
    rebuilders.push(fillOptions);
    fillOptions();

    const entryOf = () => {
      const selId = Number(select.value);
      if (!selId) return null;
      return allStargods().find((e) => Number(e.id) === selId)
        || optionsFor().find((e) => Number(e.id) === selId)
        || (table.stargod || {})[String(selId)]
        || null;
    };
    const levelSelect = el("select", {});
    const wanderSelect = el("select", {});
    // 等级按**生效星神**：万变选了目标时取目标的等级表（后端按目标校验等级）
    const fillLevels = () => {
      const selId = Number(select.value);
      if (!selId) {
        fill(levelSelect, el("option", { value: "" }, "无等级表"));
        return;
      }
      const target = isWanderId(selId) && wanderSelect.value
        ? allStargods().find((e) => Number(e.id) === Number(wanderSelect.value)) : null;
      const levels = levelsOf(target || entryOf());
      fill(levelSelect, levels.length
        ? levels.map((lv) => el("option", { value: lv, selected: value && Number(value.level) === lv }, lv + " 级"))
        : el("option", { value: "" }, "无等级表"));
    };
    const sync = () => {
      const entry = entryOf();
      const wander = Boolean(entry && isWanderId(entry.id));
      const colour = wander ? WANDER_COLORS[Number(entry.id)] : null;
      const targets = wander ? wanderTargets(entry.id, allStargods()) : [];
      if (wander && parts.target && !targets.some((e) => Number(e.id) === Number(parts.target))) {
        const item = allStargods().find((e) => Number(e.id) === Number(parts.target)) || { id: parts.target, name: "目标星神" };
        const notSel = item.selectable === false;
        targets.unshift(Object.assign({}, item, { _unlistedNote: notSel ? "，原值（不在可选列表）" : "，不在候选列表" }));
      }
      fill(wanderSelect, el("option", { value: "" }, wander
        ? "万变目标（" + colour + "星，未选 = 无效果）" : "万变目标（非万变星神）"),
        targets.map((e) => el("option", { value: e.id,
          selected: Number(parts.origin) === Number(entry && entry.id) && Number(parts.target) === Number(e.id) },
          (e.name || ("编号 " + e.id)) + "（" + e.id + (e._unlistedNote || "") + "）")));
      wanderSelect.disabled = !wander;
      fillLevels();
    };

    colorSelect.addEventListener("change", () => {
      currentColor = colorSelect.value;
      select.value = "";
      fillOptions();
      sync();
      refresh();
    });
    select.addEventListener("change", sync);
    wanderSelect.addEventListener("change", fillLevels);
    sync();

    const msg = pickerNote("");
    const btn = el("button", {}, value ? "确认更换" : "装备");
    // 选了万变星神时，生效条目是「万变目标」那一条（等级表也按它取）
    const targetOf = (id) => (isWanderId(id) && Number(wanderSelect.value)
      ? allStargods().find((e) => Number(e.id) === Number(wanderSelect.value)) : null);
    const refresh = () => {
      const id = Number(select.value);
      btn.disabled = !id;
      if (!id) {
        setPickerMsg(msg, "");
        return;
      }
      setPickerMsg(msg, "");
      // 没有等级表的条目（碎片/星元类）装上会被后端拒绝：先把原因说清楚
      const entry = targetOf(id) || entryOf() || {};
      if (!levelsOf(entry).length) {
        setPickerMsg(msg, "「" + (entry.name || ("编号 " + id)) + "」没有等级表（碎片/星元类），不能装备；"
          + "可选带等级的星神。");
      }
    };
    select.addEventListener("change", refresh);
    select.addEventListener("input", refresh);
    wanderSelect.addEventListener("change", refresh);
    refresh();
    btn.addEventListener("click", () => {
      const id = Number(select.value);
      if (!id) { setPickerMsg(msg, "先选择星神"); return; }
      const target = targetOf(id);
      const entry = target || entryOf() || {};
      const levels = levelsOf(entry);
      if (!levels.length) {
        // 碎片/星元这类没有等级表的条目不能装备：写进方案会被后端拒绝
        // （「星神槽 1：小碎片 没有 0 级」），这里先拦住并说明。
        setPickerMsg(msg, "「" + (entry.name || ("编号 " + id)) + "」没有等级表（碎片/星元类），不能装备；"
          + "可选带等级的星神。");
        return;
      }
      const level = Number(levelSelect.value) || levels[levels.length - 1];
      const next = list.slice();
      next[index] = { id, level };
      // 万变槽保留来源编号（79/80）作 id、目标写 star_id；后端归一成「目标:等级:原星神」并按颜色校验
      if (isWanderId(id) && Number(wanderSelect.value)) next[index].star_id = Number(wanderSelect.value);
      setPickerMsg(msg, "");
      setPart(st, "stargod", next);
    });
    return el("div", { class: "sim-equip-picker" },
      colorSelect,
      select,
      el("div", { class: "sim-picker-row" }, levelSelect, wanderSelect),
      el("div", { class: "sim-picker-row" }, btn,
        value ? el("button", { onclick: () => { const next = list.slice(); next[index] = null; setPart(st, "stargod", next); } }, "卸下") : null),
      msg);
  }

  function astrolabePicker(st, index, part, entries, cand, q, baseText, pos, replace) {
    const segments = segmentsOf(part.list ? { astrolabe: part.list } : {});
    const stars = starsAt(segments, index, q);
    // 装备数量不设上限：空位置装入只看「有候选」；已装备位置替换不增加数量（规格 §2.3）。
    const canWrite = cand.free.length > 0;
    const select = el("select", { disabled: !canWrite },
      el("option", { value: "" }, cand.free.length ? "选择星灵…" : (cand.reason || "没有可用候选")),
      cand.free.map((e) => el("option", { value: e.id },
        (e.name || ("编号 " + e.id)) + "（" + e.id + "）"
        + (e.exclusive ? "　专属" : "") + (e.modeled === true ? "　有战斗插件" : ""))));
    const twinkleBox = el("input", { type: "checkbox" });
    const canFirst = canTwinkle(q || null, null);
    twinkleBox.disabled = !canFirst.ok;
    const msg = pickerNote("");
    const btn = el("button", { title: canWrite ? "" : (cand.reason || "没有可用候选") },
      replace ? "确认更换" : "装上");
    // 选好星灵后提示消失、按钮可用：不能只依赖 `change`（键盘/程序化改动都要刷新）
    const refresh = () => {
      const id = Number(select.value);
      btn.disabled = !(canWrite && id && !stars.some((it) => Number(it.id) === id));
      if (id) setPickerMsg(msg, "");
    };
    select.addEventListener("change", refresh);
    select.addEventListener("input", refresh);
    refresh();
    btn.addEventListener("click", () => {
      const id = Number(select.value);
      if (!id) { setPickerMsg(msg, "先选择星灵"); return; }
      if (stars.some((it) => Number(it.id) === id)) { setPickerMsg(msg, "该位置已经装了这颗星灵"); return; }
      const pick = cand.free.find((e) => Number(e.id) === id);
      if (!pick) { setPickerMsg(msg, "该星灵不在本位置的许可集合里（不提供越界装备）"); return; }
      if (twinkleBox.checked && !canFirst.ok) { setPickerMsg(msg, canFirst.reason); return; }
      setPickerMsg(msg, "");
      // 一次原子变更；新星灵默认点亮=1、闪耀=0（勾了「装上并闪耀」才闪耀）
      setPart(st, "astrolabe", setStarAt(segments, q, index, { id, lit: true, twinkle: twinkleBox.checked }));
    });
    return el("div", { class: "sim-equip-picker" },
      select,
      el("div", { class: "sim-picker-row" }, el("label", {}, twinkleBox, "装上并闪耀"), btn),
      canFirst.ok ? null : pickerNote(canFirst.reason),
      pickerNote("位置许可：" + ((pos && pos.note) || "来自后端 astrolabe_positions") + "；基座：" + baseText),
      msg);
  }

  function badgePicker(st, index, part, entries, table, emptySlot) {
    const list = part.list;
    const value = list[index];
    const generic = entries.filter((e) => (e.kind || "通用") !== "专属");
    const exclusive = entries.filter((e) => e.kind === "专属");
    const label = (e) => (e.name || ("编号 " + e.id)) + "（" + e.id + "）"
      + (e.lingchu === false ? "　灵初前" : "") + (e.plugin ? "　" + e.plugin : "");
    const gsel = el("select", {}, el("option", { value: "" }, generic.length ? "通用元魂…" : "后端未返回通用元魂"),
      generic.map((e) => el("option", { value: e.id, selected: value && Number(value.id) === Number(e.id) }, label(e))));
    const lsel = el("select", {});
    const sync = () => {
      const entry = generic.find((e) => Number(e.id) === Number(gsel.value))
        || (value ? generic.find((e) => Number(e.id) === Number(value.id)) : null);
      const levels = levelsOf(entry);
      fill(lsel, levels.length ? levels.map((lv) => el("option", { value: lv, selected: value && Number(value.level) === lv }, lv + " 级"))
        : el("option", { value: "" }, "无等级表"));
    };
    sync();
    const esel = el("select", {}, el("option", { value: "" }, exclusive.length ? "专属元魂…" : "后端未返回专属元魂"),
      exclusive.map((e) => el("option", { value: e.id, selected: value && Number(value.exclusive_id) === Number(e.id) }, label(e))));
    const act = el("input", { type: "checkbox", checked: !!(value && value.exclusive_active) });
    const msg = pickerNote("");
    const set = (next) => { const copy = list.slice(); copy[index] = next; setPart(st, "badge", copy); };
    const btn = el("button", {}, emptySlot ? "装备" : "确认更换");
    // 改动后刷新提示：选好了就把旧提示清掉（不只看 change，键盘/程序化改动也要刷新）
    const refresh = () => {
      if (Number(gsel.value) || Number(esel.value) || act.checked) setPickerMsg(msg, "");
      sync();
    };
    gsel.addEventListener("change", refresh);
    gsel.addEventListener("input", refresh);
    esel.addEventListener("change", refresh);
    btn.addEventListener("click", () => {
      const genericId = Number(gsel.value) || 0;
      if (genericId) {
        const entry = generic.find((e) => Number(e.id) === genericId);
        const levels = levelsOf(entry);
        if (!levels.length) {
          setPickerMsg(msg, "「" + ((entry && entry.name) || ("编号 " + genericId))
            + "」没有等级表，不能作为通用元魂装备。");
          return;
        }
      }
      const item = { id: genericId, level: Number(lsel.value) || 0,
        exclusive_id: Number(esel.value) || 0, exclusive_active: act.checked };
      if (!item.id && !item.exclusive_id) { setPickerMsg(msg, "至少选择通用或专属元魂"); return; }
      setPickerMsg(msg, "");
      set(item);
    });
    return el("div", { class: "sim-equip-picker" },
      gsel,
      lsel,
      el("div", { class: "sim-picker-row" }, el("span", { class: "muted" }, "专属元魂"), esel,
        el("label", {}, act, "激活")),
      el("div", { class: "sim-picker-row" }, btn,
        value ? el("button", { onclick: () => set(null) }, "卸下") : null),
      msg);
  }

  // ------------------------------------------------------------ 技能与插件

  function sectionSkills(preview, petRow) {
    const skills = preview && preview.skills;
    // 技能词条表（接口 terms / terms_missing）：缺失、空表或旧接口都退回纯文本显示，不报错
    const terms = (preview && preview.terms) || {};
    const termsMissing = (preview && preview.terms_missing) || [];
    const hasTerms = Object.keys(terms).length > 0;
    const termsReason = reasonOf(preview, "terms", null);
    const box = el("div", {});
    const nodes = [el("h4", {}, "技能")];
    if (!hasTerms && termsReason) nodes.push(muted("技能词条未展开：" + termsReason));
    const addRow = (label, item) => {
      if (!item) { nodes.push(el("div", {}, el("b", {}, label + "："), unknown("预览接口没有返回该技能"))); return; }
      const data = typeof item === "string" || typeof item === "number" ? { id: item } : item;
      const desc = plainText(data.desc || data.text || data.effect);
      nodes.push(el("div", { style: "margin:4px 0" },
        el("b", {}, label + "："), data.name || "（无名）",
        data.id !== undefined && data.id !== null ? el("span", { class: "muted" }, "（技能号 " + data.id + "）") : null,
        data.modeled === false ? tag("战斗效果未支持", data.reason || "该技能条目没有对应插件")
          : data.modeled === true ? tag("已建模", null) : tag("建模状态未知", "接口没有 modeled 字段"),
        desc ? el("div", { class: "muted", style: "white-space:pre-wrap" },
          hasTerms ? termFragments(desc, terms, termsMissing, box, []) : desc)
          : el("div", { class: "muted" }, "技能文字未提供（不猜文案）")));
    };
    if (skills) {
      addRow("普攻", skills.normal);
      addRow("超杀", skills.ultimate || skills.super);
      addRow("天命", skills.legend);
      asList(skills.extras || skills.special).forEach((item, i) =>
        addRow((item && item.kind) || ("专属技能 " + (i + 1)), item));
    } else {
      nodes.push(muted("预览接口没有返回 skills（普攻／超杀／天命／专属技能文字）；下面只用图鉴能确认的编号。"));
      if (petRow && petRow.hero_skill) nodes.push(el("div", {}, el("b", {}, "英雄技："), el("span", { class: "muted" }, "技能号 " + petRow.hero_skill + "（技能文字未提供）")));
      if (petRow && petRow.psychic_skill) nodes.push(el("div", {}, el("b", {}, "通灵技："), el("span", { class: "muted" }, "技能号 " + petRow.psychic_skill + "（技能文字未提供）")));
    }
    return fill(box, nodes);
  }

  function unmodeledText(item) {
    if (typeof item === "string") return item;
    if (!item || typeof item !== "object") return String(item);
    return (item.name || item.id || "未命名") + (item.source ? "（" + item.source + "）" : "")
      + (item.reason ? "：" + item.reason : "");
  }

  function sectionPlugins(preview, extra) {
    const plugins = (preview && preview.plugins) || [];
    const unmodeled = (preview && preview.unmodeled) || [];
    const warnings = (preview && preview.warnings) || [];
    const removed = new Set(extra.plugins_remove || []);
    const added = extra.plugins_add || [];
    const known = state.library || [];
    return el("div", {},
      el("h4", {}, "战斗插件（自动装配的养成插件；勾选＝去掉）"),
      preview ? (plugins.length ? plugins.map((pid) => el("label", { style: "display:block" },
        el("input", { type: "checkbox", checked: removed.has(pid), onchange: () => {
          onChange(togglePlugin(sideNow(), key, pid, "remove"));
          load("已更新插件清单");
        } }), pid)) : muted("无")) : muted("预览未加载"),
      unmodeled.length ? el("div", { class: "sim-warn" }, "未建模（面板已计入／战斗效果未支持）：" + unmodeled.map(unmodeledText).join("、")) : null,
      warnings.length ? el("div", { class: "sim-warn" }, "构建警告：" + warnings.join("；")) : null,
      el("h4", {}, "额外添加"),
      added.length ? added.map((pid) => el("div", {}, pid, " ", el("a", { onclick: () => {
        onChange(togglePlugin(sideNow(), key, pid, "add")); load("已移除插件 " + pid);
      } }, "×"))) : muted("无"),
      el("select", { onchange: (e) => {
        if (!e.target.value) return;
        onChange(togglePlugin(sideNow(), key, e.target.value, "add"));
        load("已添加插件 " + e.target.value);
      } }, el("option", { value: "" }, known.length ? "选择要添加的插件…" : "插件库不可用"),
        known.filter((p) => !plugins.includes(p.id) && !added.includes(p.id))
          .map((p) => el("option", { value: p.id }, p.id + (p.name ? "（" + p.name + "）" : "")))));
  }

  await load();
  try { state.library = (await api.plugins("养成")).plugins; render(); } catch (e) { /* 没有插件库也能用 */ }
}

// ---------------------------------------------------------------- 养成数据读取（容错）

function talentText(preview) {
  const talent = preview && (preview.talent || preview.gifts);
  if (!talent || typeof talent !== "object" || Array.isArray(talent)) {
    return unknown(reasonOf(preview, "天赋", "预览接口未返回天赋档位（模板 5 的 gifts 编码）"));
  }
  const parts = Object.entries(talent).filter(([, v]) => typeof v === "number").map(([k, v]) => k + " " + fmt(v));
  return parts.length ? el("span", { title: "来自养成编码的 gifts 档位（模板 5 有）" }, parts.join("、")) : unknown("天赋档位为空");
}

function astrolabeEntries(prog) {
  const raw = prog && prog.entries && prog.entries.astrolabe;
  if (Array.isArray(raw)) return raw.filter(isPlain);
  if (!isPlain(raw)) return [];
  const out = [];
  for (const [k, v] of Object.entries(raw)) {
    for (const e of asList(v)) if (isPlain(e)) out.push(Object.assign({ position: e.position || k }, e));
  }
  return out;
}

function badgeEntries(prog) {
  const raw = prog && prog.entries && prog.entries.badge;
  if (Array.isArray(raw)) return raw.filter(isPlain).map((e) => Object.assign({ kind: e.kind || "通用" }, e));
  if (!isPlain(raw)) return [];
  const out = [];
  for (const [k, v] of Object.entries(raw)) {
    const kind = k.includes("专属") ? "专属" : "通用";
    for (const e of asList(v)) if (isPlain(e)) out.push(Object.assign({ kind: e.kind || kind }, e));
  }
  return out;
}

function entryTable(prog) {
  const out = { stargod: {}, astrolabe: {}, badge: {} };
  const put = (kind, list) => {
    for (const e of list) if (e && e.id !== undefined && e.id !== null) out[kind][String(e.id)] = e;
  };
  put("stargod", asList(prog && prog.entries && prog.entries.stargod).filter(isPlain));
  put("astrolabe", astrolabeEntries(prog));
  put("badge", badgeEntries(prog));
  // 位置基座（星迹·核心／连结、专属星灵）不在可选条目表里，名字取 slot_details
  const details = prog && prog.slot_details;
  if (details && Array.isArray(details.astrolabe)) {
    for (const slot of details.astrolabe) {
      if (!slot || slot.define_id === undefined || out.astrolabe[String(slot.define_id)] !== undefined) continue;
      out.astrolabe[String(slot.define_id)] = { id: slot.define_id, name: slot.name || ("编号 " + slot.define_id),
        position: slot.kind, color: "未分类" };
    }
  }
  return out;
}

// 星神颜色说明：后端给了官方品质证据就按它显示，全为「未分类」时说明缺证据、不按名字猜
function colorNote(entries, prog) {
  const info = (prog && prog.colors) || {};
  const colored = (entries || []).some((e) => e.color && e.color !== "未分类");
  if (colored) {
    return "颜色按后端 color 字段显示（官方品质证据）：" + (info.note || "见 aoqi_sim/stargod_color.py");
  }
  return "颜色：后端 color 字段对这些条目都返回「未分类」（离线缓存里没有对应证据，不按名字猜红／金，也不伪造图标含义）。"
    + (info.note ? "　" + info.note : "");
}

function uniqueLevels(entries) {
  const set = new Set();
  for (const e of entries || []) for (const lv of levelsOf(e)) set.add(lv);
  return [...set].sort((a, b) => a - b);
}

function slotInfo(prog, preview, petRow) {
  const slots = (prog && prog.slots) || (preview && preview.slots) || {};
  const details = (prog && prog.slot_details) || null;
  // 图鉴兜底字段：/api/catalog 给 astrolabe_slot_count / badge_slot_count（旧写法 astrolabe_slots / badge_slots 也认）
  const rowAstro = petRow ? (petRow.astrolabe_slots !== undefined ? petRow.astrolabe_slots : petRow.astrolabe_slot_count) : undefined;
  const rowBadge = petRow ? (petRow.badge_slots !== undefined ? petRow.badge_slots : petRow.badge_slot_count) : undefined;
  const known = {
    stargod: (details && Array.isArray(details.stargod)) || slots.stargod !== undefined
      || !!(petRow && petRow.stargod_slot_max_level !== undefined),
    astrolabe: (details && Array.isArray(details.astrolabe)) || slots.astrolabe !== undefined || rowAstro !== undefined,
    badge: (details && Array.isArray(details.badge)) || slots.badge !== undefined || rowBadge !== undefined,
  };
  const stargod = details && Array.isArray(details.stargod) ? details.stargod.length
    : numOr(slots.stargod, petRow && petRow.stargod_slot_max_level);
  const rawAstro = details && Array.isArray(details.astrolabe) ? details.astrolabe
    : (slots.astrolabe !== undefined ? slots.astrolabe : rowAstro);
  let astrolabe;
  if (Array.isArray(rawAstro)) astrolabe = rawAstro;
  else if (isPlain(rawAstro)) astrolabe = Object.entries(rawAstro).map(([k, v]) => (isPlain(v) ? Object.assign({ kind: k }, v) : { kind: k }));
  else astrolabe = numOr(rawAstro) > 0 ? Array.from({ length: numOr(rawAstro) }, (_, i) => "位置 " + (i + 1)) : [];
  const rawBadge = details && Array.isArray(details.badge) ? details.badge
    : (slots.badge !== undefined ? slots.badge : rowBadge);
  const badge = Array.isArray(rawBadge) ? rawBadge.length : numOr(rawBadge);
  return { stargod, astrolabe, badge, known };
}
