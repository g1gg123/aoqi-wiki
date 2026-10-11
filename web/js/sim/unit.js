// 精灵设置面板：官方式面板（P07）、强化／抵抗有效值与手工覆盖（P06）、六套养成方案与槽位（P08）、
// 异步一致性（V19）。数据来源优先读 /api/unit-preview 的完整上下文响应与 /api/progression；
// 接口缺字段或未接线时一律显示「未知」+ 中文原因，绝不用假 0 或猜测值顶替。
import { ApiError, api } from "../api.js";
import { el, fill, fmt, shortName } from "../util.js";
import {
  ELEMENTS, PANEL_ATTACK_KEYS, PANEL_DEFENSE_KEYS, PANEL_POWER_KEYS, PANEL_RATE_KEYS, WB_RANGES,
  WHITEBOARD_RACE, attackKindOf, intText, jobLabelPlain, percentText, setOverrideField,
} from "./consts.js";
import {
  SCHEME_COUNT, clearLink, clearScheme, copyScheme, renameScheme, removeAt, schemeState, setExtra,
  setSchemeIndex, togglePlugin, writeScheme,
} from "./side.js";
import { getState, sideOf } from "./store.js";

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
// 万变来源可选的目标：同颜色、不是万变本身（颜色未分类的不列入，后端也会拒绝）
export function wanderTargets(origin, entries) {
  const want = WANDER_COLORS[Number(origin)];
  if (!want) return [];
  return (entries || []).filter((e) => !isWanderId(e.id) && e.color === want);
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

// 保持既有签名：editor.js / pvp.js 的调用不变（需要额外参数时都有默认值）
export function openUnit(team, slot, occ, onChange) {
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
    if (isWb) drawWhiteboard(body, team, key, onChange);
    else drawSpirit(body, team, slot, occ, key, onChange);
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
    fill(body,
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
      ...powerRows);
  }
  draw();
}

// ---------------------------------------------------------------- 精灵面板

async function drawSpirit(body, team, slot, occ, key, onChange) {
  const state = { loading: true, error: null, preview: null, prog: null, progError: null, pets: null,
    library: [], msg: null, expanded: false };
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
    fill(body,
      headBlock(preview, petRow, extra),
      preview && preview.carry_note ? muted(preview.carry_note) : null,
      preview && preview.book_effects && preview.book_effects.length ? muted("书灵效果：" + preview.book_effects.join("；")) : null,
      state.loading ? muted("正在加载面板（/api/unit-preview + /api/progression）…") : null,
      state.error ? el("div", { class: "error" }, "面板加载失败：" + state.error
        + "　（方案与覆盖仍可编辑保存，但预览值不可信）") : null,
      state.msg ? muted(state.msg) : null,
      sectionIdentity(preview, petRow, panel, overridden),
      sectionStats(preview, panel, overridden, override),
      sectionGrowth(st, preview, table),
      sectionSkills(preview, petRow),
      sectionPlugins(preview, extra));
  }

  function headBlock(preview, petRow, extra) {
    const name = (preview && preview.name) || (petRow && petRow.name) || ("raceId " + occ.race);
    const override = extra.panel_override || {};
    const overrideKeys = Object.keys(override);
    const panelSource = preview && preview.panel_source;
    const source = typeof panelSource === "string" ? panelSource
      : (isPlain(panelSource) ? Object.entries(panelSource).map(([k, v]) => k + "：" + v).join("；") : null);
    return el("div", {},
      el("div", {}, el("b", {}, shortName(name)), "　raceId " + occ.race + "　" + (occ.role === "main" ? "主精灵" : (occ.kind || "关联精灵"))
        + "　格号 " + (slot + 1) + "　extras 键 " + key,
        overrideKeys.length ? tag("手工覆盖", "extras." + key + ".panel_override：" + overrideKeys.join("、")) : null),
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

  function sectionIdentity(preview, petRow, base, effective) {
    const job = (preview && preview.job) || (petRow && petRow.job);
    const attack = (preview && (preview.attack || preview.attack_kind)) || attackKindOf(job);
    const element = (preview && (preview.element !== undefined ? preview.element : null)) || (petRow && petRow.element);
    const initial = preview && preview.initial;
    const openHp = initial ? (initial.hp !== undefined && initial.hp !== null ? initial.hp : initial.max_hp) : null;
    const baseHp = base ? base["生命"] : null;
    const effHp = effective ? effective["生命"] : null;
    return el("div", {},
      el("h4", {}, "身份与基础"),
      el("table", {},
        row("职业", job ? el("span", {}, jobLabelPlain(job),
          el("span", { class: "muted" }, "（内部 job " + job + (attack ? "；攻击类型：" + attack : "") + "）"))
          : unknown("预览接口未返回 job，图鉴也没有该记录")),
        row("属性", element !== null && element !== undefined && element !== ""
          ? (ELEMENTS[String(element)] || ("属性 " + element)) : unknown("预览接口未返回 element")),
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
    const details = el("details", { open: state.expanded, ontoggle: (e) => { state.expanded = e.target.open; } },
      el("summary", {}, "编辑槽位（星神／天迹星轮／元魂；颜色分类见说明）"),
      stargodEditor(st, preview, slots, table),
      astrolabeEditor(st, preview, slots, table),
      badgeEditor(st, preview, slots, table),
      sacredView(st, preview));
    return el("div", {},
      el("h4", {}, "养成"),
      schemeBar(st, preview, slots),
      muted("当前方案：" + st.names[st.index] + "（第 " + (st.index + 1) + " 套）"
        + (scheme ? "，已自定义" : "，为空方案：沿用基础来源（模板／背包）")),
      equipmentView(preview, table, slots),
      details);
  }

  function schemeBar(st, preview, slots) {
    const chips = [];
    for (let i = 0; i < SCHEME_COUNT; i++) {
      chips.push(el("span", { class: "chip" + (i === st.index ? " active" : ""),
        title: st.schemes[i] ? "已自定义" : "空方案（沿用基础来源）",
        onclick: () => { onChange(setSchemeIndex(sideNow(), key, i)); load("已切换到方案 " + (i + 1) + "，重新加载预览…"); } },
        (i + 1) + "：" + st.names[i] + (st.schemes[i] ? "" : "（空）")));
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

  // ------------------------------------------------------------ 当前装备一览

  function equipmentView(preview, table, slots) {
    if (!preview) return el("div", {}, el("h4", {}, "当前装备一览"), muted("加载中…"));
    const equip = preview.equipment || null;
    const scheme = preview.scheme || null;
    if (!equip && !scheme) {
      return el("div", {}, el("h4", {}, "当前装备一览"),
        muted("预览接口没有返回 equipment／scheme，无法列出当前装备（不猜、不伪造）。"));
    }
    const stargod = (scheme && Array.isArray(scheme.stargod) && scheme.stargod) || (equip && equip.stargod) || null;
    const segments = scheme && Array.isArray(scheme.astrolabe) ? scheme.astrolabe : null;
    const flatAstro = equip && Array.isArray(equip.astrolabe) ? equip.astrolabe : null;
    const badgeSlots = scheme && Array.isArray(scheme.badge) ? scheme.badge : null;
    const flatBadge = equip && Array.isArray(equip.badge) ? equip.badge : null;
    const sacred = (equip && equip.sacred) || (scheme && scheme.sacred) || null;
    return el("div", {}, el("h4", {}, "当前装备一览"),
      el("div", {}, el("b", {}, "星神（" + numOr(slots.stargod) + " 格）"), "：",
        Array.isArray(stargod) && stargod.length
          ? el("span", {}, stargod.map((s, i) => el("span", { style: "margin-right:10px" },
            "格" + (i + 1) + " " + (s ? itemText(table.stargod, s.id, s.level,
              s.star_id && Number(s.star_id) !== Number(s.id) ? "万变目标 " + s.star_id : null) : "空"))))
          : el("span", { class: "muted" }, "未装备／接口未返回")),
      el("div", {}, el("b", {}, "天迹星轮"), "：",
        segments && segments.length
          ? el("span", {}, segments.map((seg, i) => el("span", { style: "margin-right:10px" },
            positionName(slots, i) + " " + (Array.isArray(seg) && seg.length
              ? seg.map((it) => itemText(table.astrolabe, it.id, null, it.lit === false ? "未点亮" : null)).join("、") : "空"))))
          : (flatAstro && flatAstro.length
            ? el("span", {}, flatAstro.map((it) => el("span", { style: "margin-right:10px" },
              (it.position || "星灵") + "：" + itemText(table.astrolabe, it.id, null, it.lit === false ? "未点亮" : null))))
            : el("span", { class: "muted" }, "未装备／接口未返回"))),
      el("div", {}, el("b", {}, "元魂"), "：",
        badgeSlots && badgeSlots.length
          ? el("span", {}, badgeSlots.map((s, i) => el("span", { style: "margin-right:10px" }, "槽" + (i + 1) + " " + badgeText(table.badge, s))))
          : (flatBadge && flatBadge.length
            ? el("span", {}, flatBadge.map((it) => el("span", { style: "margin-right:10px" },
              it.kind + " " + itemText(table.badge, it.id, it.level))))
            : el("span", { class: "muted" }, "未装备／接口未返回"))),
      el("div", {}, el("b", {}, "源兽神觉"), "：", sacredViewText(sacred)));
  }

  function sacredViewText(sacred) {
    if (!sacred) return el("span", { class: "muted" }, "接口未返回（沿用基础来源）");
    if (typeof sacred === "string") {
      return el("span", {}, "编码 " + sacred, el("span", { class: "muted" }, "（沿用基础来源，本轮不开放编辑）"));
    }
    const id = sacred.id !== undefined ? sacred.id : JSON.stringify(sacred);
    const notes = [];
    if (sacred.star_level !== undefined && sacred.star_level !== null) notes.push("星级 " + sacred.star_level);
    if (sacred.stage_level !== undefined && sacred.stage_level !== null) notes.push("阶数 " + sacred.stage_level);
    if (sacred.name) notes.push(sacred.name);
    else notes.push("名称未知（源兽神觉配置只有方案编号与星级／阶数，没有名称表）");
    notes.push("沿用基础来源，本轮不开放编辑");
    return el("span", {}, "编码 " + id + "（" + notes.join("；") + "）");
  }

  function itemText(table, id, level, extraText) {
    const item = (table && table[String(id)]) || {};
    const notes = [];
    if (level !== undefined && level !== null) notes.push(level + " 级");
    if (extraText) notes.push(extraText);
    if (item.active === false) notes.push("当前未生效");
    if (item.effect) notes.push("效果：" + item.effect);
    if (item.modeled === false) notes.push("面板已计入、战斗效果未支持" + (item.reason ? "（" + item.reason + "）" : ""));
    if (item.modeled === true) notes.push("已建模");
    if (item.plugin) notes.push("插件 " + item.plugin);
    notes.push("颜色：" + (item.color || "未分类"));
    return (item.name || ("编号 " + id)) + "（" + notes.join("；") + "）";
  }

  function badgeText(table, slot) {
    if (!slot) return "空";
    const parts = [];
    if (slot.id) parts.push("通用 " + itemText(table, slot.id, slot.level));
    if (slot.exclusive_id) parts.push("专属 " + itemText(table, slot.exclusive_id, null,
      slot.exclusive_active ? "已激活" : "未激活"));
    return parts.length ? parts.join("；") : "空";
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

  function stargodEditor(st, preview, slots, table) {
    const count = numOr(slots.stargod);
    const part = currentPart(st, preview, "stargod", count);
    const list = part.list;
    const entries = asList(state.prog && state.prog.entries && state.prog.entries.stargod);
    const filter = el("input", { type: "text", placeholder: "按名称筛选", style: "width:120px" });
    const levelFilter = el("select", {}, el("option", { value: "" }, "全部等级"),
      uniqueLevels(entries).map((lv) => el("option", { value: lv }, lv + " 级")));
    const rebuilders = [];
    const refresh = () => rebuilders.forEach((fn) => fn());
    filter.addEventListener("input", refresh);
    levelFilter.addEventListener("change", refresh);
    const optionsFor = () => entries
      .filter((e) => !filter.value || String(e.name || "").includes(filter.value))
      .filter((e) => !levelFilter.value || levelsOf(e).includes(Number(levelFilter.value)));
    if (!slots.known.stargod) {
      return el("div", {}, el("h5", {}, "星神槽"),
        muted("槽位信息不可用：/api/progression 的 slots.stargod 与图鉴 stargod_slot_max_level 都没有返回，编辑入口禁用（不按截图硬编码格数）。"));
    }
    const rows = [];
    for (let i = 0; i < count; i++) rows.push(stargodSlot(st, i, list, optionsFor, rebuilders, part, table));
    const colors = colorNote(entries, state.prog);
    return el("div", {},
      el("h5", {}, "星神槽（" + count + " 格；槽数来自图鉴 stargodSlotMaxLevel）",
        part.from === "base" ? tag("基础来源", "以下装备来自模板／背包；改动后整套星神槽按本方案装备（替换，不叠加）") : null),
      muted(colors),
      el("div", { class: "controls" }, "筛选：", filter, levelFilter,
        count ? null : el("span", { class: "muted" }, "该精灵星神槽上限为 0，不能装备星神")),
      ...rows);
  }

  function stargodSlot(st, index, list, optionsFor, rebuilders, part, table) {
    const value = list[index];
    const parts = wanderParts(value);
    const select = el("select", {});
    const fillOptions = () => {
      const pool = optionsFor();
      const options = pool.map((e) => el("option", { value: e.id,
        selected: value && Number(parts.origin) === Number(e.id) }, (e.name || ("编号 " + e.id)) + "（" + e.id + "）　"
        + (e.color || "未分类") + (e.lingchu === false ? "　灵初前" : "") + (e.plugin ? "　" + e.plugin : "")));
      // 已装备的条目即使被筛选条件挡掉也要保留，避免「装备／更新」误改成别的星神
      if (value && !pool.some((e) => Number(e.id) === Number(parts.origin))) {
        const item = asList(state.prog && state.prog.entries && state.prog.entries.stargod)
          .find((e) => Number(e.id) === Number(parts.origin)) || { id: parts.origin, name: "当前装备" };
        options.unshift(el("option", { value: parts.origin, selected: true },
          (item.name || ("编号 " + parts.origin)) + "（" + parts.origin + "，当前装备，不在筛选结果里）"));
      }
      fill(select, el("option", { value: "" }, options.length ? "选择星神…" : "后端未返回可选星神（/api/progression）"), options);
    };
    rebuilders.push(fillOptions);
    fillOptions();
    const allStargods = () => asList(state.prog && state.prog.entries && state.prog.entries.stargod);
    const entryOf = () => optionsFor().find((e) => Number(e.id) === Number(select.value))
      || (value ? optionsFor().find((e) => Number(e.id) === Number(parts.origin)) : null)
      || allStargods().find((e) => Number(e.id) === Number(select.value));
    const levelSelect = el("select", {});
    const wanderSelect = el("select", {});
    // 等级按**生效星神**：万变选了目标时取目标的等级表（后端按目标校验等级）
    const fillLevels = () => {
      const target = isWanderId(select.value) && wanderSelect.value
        ? allStargods().find((e) => Number(e.id) === Number(wanderSelect.value)) : null;
      const levels = levelsOf(target || entryOf());
      fill(levelSelect, levels.length
        ? levels.map((lv) => el("option", { value: lv, selected: value && Number(value.level) === lv }, lv + " 级"))
        : el("option", { value: "" }, "无等级表"));
    };
    const sync = () => {
      const entry = entryOf();
      const wander = entry && isWanderId(entry.id);
      const colour = wander ? WANDER_COLORS[Number(entry.id)] : null;
      const targets = wander ? wanderTargets(entry.id, allStargods()) : [];
      fill(wanderSelect, el("option", { value: "" }, wander
        ? "万变目标（" + colour + "星，未选 = 无效果）" : "万变目标（非万变星神）"),
        targets.map((e) => el("option", { value: e.id,
          selected: Number(parts.origin) === Number(entry.id) && Number(parts.target) === Number(e.id) },
          (e.name || ("编号 " + e.id)) + "（" + e.id + "）")));
      wanderSelect.disabled = !wander;
      fillLevels();
    };
    select.addEventListener("change", sync);
    wanderSelect.addEventListener("change", fillLevels);
    sync();
    const msg = el("span", { class: "muted" });
    return el("div", { style: "border-top:1px solid var(--line);padding:4px 0" },
      el("div", {}, "格 " + (index + 1) + "：", select, " ", levelSelect, " ", wanderSelect,
        value ? tag("已装备", "来自" + (part.from === "base" ? "基础来源（模板／背包）" : "当前方案")) : null),
      value ? el("div", { class: "muted" }, "当前：" + (parts.target
        ? itemText(table.stargod, parts.origin, value.level, "万变目标 " + parts.target)
        : itemText(table.stargod, value.id, value.level, null))) : null,
      el("div", { class: "controls" },
        el("button", { onclick: () => {
          const id = Number(select.value);
          if (!id) { msg.className = "error"; msg.textContent = "先选择星神"; return; }
          const target = isWanderId(id) && Number(wanderSelect.value)
            ? allStargods().find((e) => Number(e.id) === Number(wanderSelect.value)) : null;
          const entry = target || entryOf() || {};
          const levels = levelsOf(entry);
          if (!levels.length) {
            // 碎片/星元这类没有等级表的条目不能装备：写进方案会被后端拒绝
            // （「星神槽 1：小碎片 没有 0 级」），这里先拦住并说明。
            msg.className = "error";
            msg.textContent = "「" + (entry.name || ("编号 " + id)) + "」没有等级表（碎片/星元类），不能装备；"
              + "可选带等级的星神。";
            return;
          }
          const level = Number(levelSelect.value) || levels[levels.length - 1];
          const next = list.slice();
          next[index] = { id, level };
          // 万变槽保留来源编号（79/80）作 id、目标写 star_id；后端归一成「目标:等级:原星神」并按颜色校验
          if (isWanderId(id) && Number(wanderSelect.value)) next[index].star_id = Number(wanderSelect.value);
          setPart(st, "stargod", next);
        } }, "装备／更新"),
        el("button", { onclick: () => { const next = list.slice(); next[index] = null; setPart(st, "stargod", next); } }, "卸下"),
        msg));
  }

  function astrolabeEditor(st, preview, slots, table) {
    const positions = asList(slots.astrolabe);
    const count = positions.length;
    const part = currentPart(st, preview, "astrolabe", count);
    const entries = astrolabeEntries(state.prog);
    if (!slots.known.astrolabe) {
      return el("div", {}, el("h5", {}, "天迹星轮位置"),
        muted("位置信息不可用：/api/progression 的 slots.astrolabe 与图鉴 astrolabeDefine 都没有返回，编辑入口禁用（不按截图硬编码三格）。"));
    }
    const rows = [];
    for (let i = 0; i < count; i++) rows.push(astrolabePosition(st, i, part.list, entries, positionName(slots, i), table));
    return el("div", {},
      el("h5", {}, "天迹星轮位置（" + count + " 个；来自图鉴 astrolabeDefine）",
        part.from === "base" ? tag("基础来源", "改动后整套星轮按本方案装备（替换，不叠加）") : null),
      count ? muted("核心／连结／星灵位置与专属绑定由配置决定（AstrolabeConfig.locatedTypeId、exclusive 等）；名称与效果从配置读，数值不手填。")
        : muted("该精灵没有可用的星轮位置（图鉴 astrolabeDefine 为空）。"),
      ...rows);
  }

  function astrolabePosition(st, index, list, entries, label, table) {
    const items = Array.isArray(list[index]) ? list[index].slice() : [];
    const knownIds = new Set(entries.map((e) => Number(e.id)));
    // 位置基座（星迹·核心／连结这类不在可选条目表里的配置项）不可编辑，只展示
    const baseItems = items.filter((it) => !knownIds.has(Number(it.id)));
    const editable = items.filter((it) => knownIds.has(Number(it.id)));
    const positions = new Set(entries.map((e) => e.position).filter(Boolean));
    const matchPosition = (e) => !e.position || e.position === label || (label === "专属星灵" && e.position === "星灵");
    const allowed = positions.has(label) ? entries.filter(matchPosition) : entries;
    const select = el("select", {}, el("option", { value: "" }, allowed.length ? "选择星灵…" : "后端未返回该位置的星灵条目"),
      allowed.map((e) => el("option", { value: e.id }, (e.name || ("编号 " + e.id)) + "（" + e.id + "）"
        + (e.modeled === true ? "　有战斗插件" : "") + (e.plugin ? "　" + e.plugin : ""))));
    const msg = el("span", { class: "muted" });
    const setItems = (next) => {
      const copy = list.slice();
      copy[index] = baseItems.concat(next);
      setPart(st, "astrolabe", copy);
    };
    return el("div", { style: "border-top:1px solid var(--line);padding:4px 0" },
      el("div", {}, el("b", {}, label + "："),
        baseItems.length ? el("span", { class: "muted" }, baseItems.map((it) => itemText(table.astrolabe, it.id, null, "位置基座，本界面不改")).join("、") + "　") : null,
        editable.length ? editable.map((it, n) => el("span", { style: "margin-right:8px" },
          itemText(table.astrolabe, it.id, null, it.lit === false ? "未点亮" : "已点亮"),
          el("label", { style: "margin-left:4px" }, el("input", { type: "checkbox", checked: it.lit !== false,
            onchange: (e) => { const next = editable.slice(); next[n] = Object.assign({}, it, { lit: e.target.checked }); setItems(next); } }), "点亮"),
          el("a", { style: "margin-left:4px", onclick: () => setItems(editable.filter((x) => x !== it)) }, "卸下")))
          : el("span", { class: "muted" }, "未装星灵")),
      el("div", { class: "controls" }, select,
        el("button", { onclick: () => {
          const id = Number(select.value);
          if (!id) { msg.className = "error"; msg.textContent = "先选择星灵"; return; }
          if (editable.some((it) => Number(it.id) === id)) { msg.className = "error"; msg.textContent = "该位置已经装了这颗星灵"; return; }
          if (!positions.has(label)) {
            msg.className = "muted";
            msg.textContent = "该位置的候选没有独立分类（后端 position 字段只有星灵），越界装备由后端校验拒绝";
          }
          setItems(editable.concat([{ id, lit: true }]));
        } }, "装上"),
        el("button", { onclick: () => setItems([]) }, "卸下全部星灵"),
        msg));
  }

  function badgeEditor(st, preview, slots, table) {
    const count = numOr(slots.badge);
    const part = currentPart(st, preview, "badge", count);
    const entries = badgeEntries(state.prog);
    if (!slots.known.badge) {
      return el("div", {}, el("h5", {}, "元魂槽"),
        muted("槽位信息不可用：/api/progression 的 slots.badge 与图鉴 recBadgeIdStr 都没有返回，编辑入口禁用。"));
    }
    const rows = [];
    for (let i = 0; i < count; i++) rows.push(badgeSlot(st, i, part.list, entries, table, part));
    return el("div", {},
      el("h5", {}, "元魂槽（" + count + " 个；来自图鉴 recBadgeIdStr）",
        part.from === "base" ? tag("基础来源", "改动后整套元魂按本方案装备（替换，不叠加）") : null),
      count ? muted("通用＋专属两类；专属第二段 0 表示未激活（沿用既有 decode_badge 口径）。")
        : muted("该精灵没有可用的元魂槽（图鉴 recBadgeIdStr 为空）。"),
      ...rows);
  }

  function badgeSlot(st, index, list, entries, table, part) {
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
    gsel.addEventListener("change", sync);
    sync();
    const esel = el("select", {}, el("option", { value: "" }, exclusive.length ? "专属元魂…" : "后端未返回专属元魂"),
      exclusive.map((e) => el("option", { value: e.id, selected: value && Number(value.exclusive_id) === Number(e.id) }, label(e))));
    const act = el("input", { type: "checkbox", checked: !!(value && value.exclusive_active) });
    const msg = el("span", { class: "muted" });
    const set = (next) => { const copy = list.slice(); copy[index] = next; setPart(st, "badge", copy); };
    return el("div", { style: "border-top:1px solid var(--line);padding:4px 0" },
      el("div", {}, "槽 " + (index + 1) + "：", gsel, " ", lsel, "　专属：", esel, el("label", {}, act, "激活"),
        value ? tag("已装备", "来自" + (part.from === "scheme" ? "当前方案" : "基础来源（模板／背包）")) : null),
      value ? el("div", { class: "muted" }, "当前：" + badgeText(table.badge, value)) : null,
      el("div", { class: "controls" },
        el("button", { onclick: () => {
          const genericId = Number(gsel.value) || 0;
          if (genericId) {
            const entry = generic.find((e) => Number(e.id) === genericId);
            const levels = levelsOf(entry);
            if (!levels.length) {
              msg.className = "error";
              msg.textContent = "「" + ((entry && entry.name) || ("编号 " + genericId))
                + "」没有等级表，不能作为通用元魂装备。";
              return;
            }
          }
          const item = { id: genericId, level: Number(lsel.value) || 0,
            exclusive_id: Number(esel.value) || 0, exclusive_active: act.checked };
          if (!item.id && !item.exclusive_id) { msg.className = "error"; msg.textContent = "至少选择通用或专属元魂"; return; }
          set(item);
        } }, "装备／更新"),
        el("button", { onclick: () => set(null) }, "卸下"),
        msg));
  }

  function sacredView(st, preview) {
    const active = st.schemes[st.index];
    const sacred = (active && active.sacred) || (preview && preview.scheme && preview.scheme.sacred);
    return el("div", {}, el("h5", {}, "源兽神觉"),
      muted(sacred ? "编码 " + (typeof sacred === "string" ? sacred : JSON.stringify(sacred)) + "（沿用基础来源／方案快照，本轮不开放编辑）"
        : "接口未返回编码；沿用基础来源，本轮不开放编辑。"));
  }

  // ------------------------------------------------------------ 技能与插件

  function sectionSkills(preview, petRow) {
    const skills = preview && preview.skills;
    const nodes = [el("h4", {}, "技能")];
    const addRow = (label, item) => {
      if (!item) { nodes.push(el("div", {}, el("b", {}, label + "："), unknown("预览接口没有返回该技能"))); return; }
      const data = typeof item === "string" || typeof item === "number" ? { id: item } : item;
      const desc = plainText(data.desc || data.text || data.effect);
      nodes.push(el("div", { style: "margin:4px 0" },
        el("b", {}, label + "："), data.name || "（无名）",
        data.id !== undefined && data.id !== null ? el("span", { class: "muted" }, "（技能号 " + data.id + "）") : null,
        data.modeled === false ? tag("战斗效果未支持", data.reason || "该技能条目没有对应插件")
          : data.modeled === true ? tag("已建模", null) : tag("建模状态未知", "接口没有 modeled 字段"),
        desc ? el("div", { class: "muted", style: "white-space:pre-wrap" }, desc)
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
    return el("div", {}, nodes);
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
