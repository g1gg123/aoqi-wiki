// 星轮**闪耀上限**的纯函数（规格 §1.3/§2.3）：装备一览卡片与星轮卡片共用，Node 自检直接驱动。
//
// 计数口径（用户 2026-10-12 确认）：**闪耀的星灵（普通＋专属）≤ 3**；装备数量不设上限
// （每个星灵位置最多 1 颗，所以最多 = 星灵位置数，典型 5）；未闪耀不占名额、点亮不占名额，
// 闪耀必须点亮（`闪耀=1 且 点亮=0` 由后端拒绝）。核心／连结**基座**始终计入面板，不是星灵。
// 后端给出的 `astrolabe_quota` 是权威（`stars[]` 里每项带 `counted`/`twinkled`/`position`），
// 前端只做展示与「下一次编辑是否合法」的预告，不自己重算一套不同的规则。
import { percentText } from "./consts.js";

export const STAR_LIMIT = 3;

/** 星灵条目「点亮即计入面板」的全属性加成率：取官方 `basic`（如「全属性率+0.02」）。
 *
 * 普通星灵是 +2%、**专属星灵是 +5%**（官方 `AstrolabeConfig` 实测：371 条专属星灵全是
 * 「全属性率+0.05」，普通星灵 117 条里 105 条 +0.02、12 条 +0.05），所以**不能写死数字**。
 * 拿不到或解析不出时返回 null，由调用方写「只计点亮的全属性加成」。
 */
export function starBasicRate(item) {
  const basic = item && item.basic;
  if (typeof basic !== "string" || !basic) return null;
  for (const part of basic.split("#")) {
    const hit = /^全属性率([+-]?\d*\.?\d+)$/.exec(part.trim());
    if (!hit) continue;
    const value = Number(hit[1]);
    return Number.isFinite(value) ? value : null;
  }
  return null;
}

/** 未闪耀星灵「点亮后计入什么」的短语：有 `basic` 就按百分数显示，没有就不写死数字。
 *  例：普通星灵「只计全属性 +2%」、专属星灵「只计全属性 +5%」、缺 `basic`「只计点亮的全属性加成」。 */
export function litOnlyText(item) {
  const rate = starBasicRate(item);
  const pct = rate === null ? null : percentText(rate);
  return pct === null ? "只计点亮的全属性加成" : "只计全属性 +" + pct;
}

export function equipmentPanelNote(item, valid) {
  if (valid === false) return "配置无效，仅供查看；没有有效面板，不能声称属性已计入";
  if (item && item.active === false) return "当前未生效，面板属性未计入";
  if (item && item.active === true) return "装备已启用；面板计入情况以有效预览为准";
  return "面板计入情况：接口未返回该条目的生效状态";
}

export function isPlain(v) {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

/** 预览响应里的配额状态；没有后端数据时返回 null（界面显示「未知」，不猜）。 */
export function quotaFrom(preview, prog) {
  const q = preview && preview.astrolabe_quota;
  if (isPlain(q) && Array.isArray(q.stars)) {
    const twinkle = q.twinkle === undefined || q.twinkle === null ? Number(q.used || 0) : Number(q.twinkle);
    return {
      limit: Number(q.limit || STAR_LIMIT), used: twinkle, twinkle,
      equipped: q.equipped === undefined || q.equipped === null ? null : Number(q.equipped),
      positions: q.positions === undefined || q.positions === null ? null : Number(q.positions),
      normal: Number(q.normal || 0), exclusive: Number(q.exclusive || 0),
      over: !!q.over, draft: q.draft === undefined || q.draft === null ? !!q.over : !!q.draft,
      stars: q.stars, bases: Array.isArray(q.bases) ? q.bases : [],
      errors: Array.isArray(q.errors) ? q.errors : [],
      enforced: preview.quota_enforced !== false, readOnly: !!preview.read_only,
      source: "预览接口",
    };
  }
  const limit = prog && prog.astrolabe_limit;
  if (limit !== undefined && limit !== null) {
    return { limit: Number(limit), used: null, twinkle: null, equipped: null, positions: null,
      normal: null, exclusive: null, over: null, draft: null,
      stars: [], bases: [], errors: [], enforced: true, readOnly: false, source: "接口只给了上限" };
  }
  return null;
}

/** 顶部计数文本：`闪耀 X/3　已装备 Y/位置数`；超限时明确写「超过上限」。 */
export function quotaText(q) {
  if (!q || q.used === null) return "闪耀 未知/3（接口未返回当前数量）";
  const base = "闪耀 " + q.used + "/" + q.limit;
  const equipped = q.equipped === null ? "?" : q.equipped;
  const positions = q.positions === null ? "?" : q.positions;
  return base + (q.equipped === null ? "" : "　已装备 " + equipped + "/" + positions)
    + (q.over ? "，超过上限" : "");
}

export function quotaDetail(q) {
  if (!q || q.used === null) return "当前闪耀星灵数量未知（不猜），请以预览接口为准。";
  const parts = ["闪耀的普通星灵 " + (q.normal === null ? "?" : q.normal)
    + " ＋ 专属星灵 " + (q.exclusive === null ? "?" : q.exclusive)];
  if (q.over) parts.push("超限 " + (q.used - q.limit) + " 颗，请取消闪耀到 " + q.limit + " 颗以内（取消闪耀不会卸下星灵）");
  parts.push("装备数量不设 3 的上限；未闪耀不占名额、点亮也不占名额；闪耀必须点亮；核心与连结基座不是星灵、始终计入面板");
  if (q.readOnly) parts.push("来自对手抓包（只读，不参与本工具的配额阻断）");
  return parts.join("；");
}

/** 空位置能否装入一颗星灵：只看「位置为空且有候选」——装备数量不受闪耀上限约束。 */
export function canAddStar(q, positions, index, cand) {
  if (positions !== undefined && index !== undefined) {
    const pos = (positions || []).find((p) => Number(p.index) === Number(index)) || null;
    if (!pos) return { ok: false, reason: "接口没有给出该位置的许可集合（astrolabe_positions 缺这一项）" };
    if (pos.editable === false) return { ok: false, reason: pos.note || "该位置不可编辑（核心只放星迹·核心）" };
    const free = cand && Array.isArray(cand.free) ? cand.free : [];
    if (!free.length) return { ok: false, reason: (cand && cand.reason) || "该位置没有可用候选星灵" };
    return { ok: true, reason: null };
  }
  // 旧调用（只给配额）：装备数量不设上限，只要接口有数据就允许
  if (!q) return { ok: false, reason: "星灵数据未知：预览接口没有返回配额信息" };
  return { ok: true, reason: null };
}

/** 该星灵能否「闪耀」：闪耀必须点亮，且当前闪耀已满 3 时只有已闪耀的可以保持。 */
export function canTwinkle(q, star) {
  const twinkled = !!(star && (star.twinkled !== undefined && star.twinkled !== null
    ? star.twinkled : star.twinkle));
  if (twinkled) return { ok: true, reason: null };
  if (!q || q.used === null) return { ok: false, reason: "闪耀数量未知：预览接口没有返回配额信息" };
  if (q.used >= q.limit) {
    return { ok: false, reason: "闪耀已满 " + q.limit + " 颗，请先取消一颗" };
  }
  return { ok: true, reason: null };
}

/** 星轮段（`scheme.astrolabe`）→ 按位置分组；位置索引保留原值，空位不前移。 */
export function segmentsOf(scheme) {
  const raw = (scheme && Array.isArray(scheme.astrolabe)) ? scheme.astrolabe : [];
  return raw.map((seg) => (Array.isArray(seg) ? seg.filter(isPlain) : []));
}

/** 某位置里的基座编号：后端 `astrolabe_quota.stars` 里 `base=true`（旧口径 `counted=false` 且没有
 *  `base` 字段）的就是基座。**不能**用新的 `counted`（= 是否闪耀）判断基座。 */
export function baseIdsOf(q, index) {
  const out = [];
  for (const star of (q && q.stars) || []) {
    const base = star.base === undefined || star.base === null ? !star.counted : !!star.base;
    if (!base) continue;
    if (Number(star.position) !== Number(index)) continue;
    if (!out.includes(Number(star.id))) out.push(Number(star.id));
  }
  return out;
}

/** 某位置里当前装着的星灵（排除基座，含未闪耀）。
 *  闪耀标记以**当前结构**（方案里的第三段）为准：后端快照只用来补结构里缺 `twinkle` 的条目。 */
export function starsAt(segments, index, q) {
  const bases = baseIdsOf(q, index);
  const seg = segments[index] || [];
  return seg.filter((it) => !bases.includes(Number(it.id)))
    .map((it) => {
      const id = Number(it.id);
      const known = ((q && q.stars) || []).find((s) => Number(s.position) === Number(index) && Number(s.id) === id);
      const copy = Object.assign({}, it, { id });
      const hasOwn = it.twinkle !== undefined && it.twinkle !== null;
      const fromQuota = known && known.twinkled !== undefined && known.twinkled !== null ? !!known.twinkled : null;
      copy.twinkled = hasOwn ? starActive(it) : (fromQuota === null ? false : fromQuota);
      copy.active = copy.twinkled;
      return copy;
    });
}

export function basesAt(segments, index, q) {
  const bases = baseIdsOf(q, index);
  const seg = segments[index] || [];
  return seg.filter((it) => bases.includes(Number(it.id)))
    .map((it) => Object.assign({}, it, { id: Number(it.id), lit: it.lit !== false }));
}

/** 某个星灵是否已经装在其它位置（跨位置不得重复；同位置也最多一颗）。 */
export function starUsedElsewhere(segments, q, index, id) {
  const out = [];
  for (let i = 0; i < segments.length; i++) {
    for (const star of starsAt(segments, i, q)) {
      if (Number(star.id) === Number(id)) out.push(i);
    }
  }
  return out;
}

/**
 * 该位置的可选星灵（**按后端给的许可集合过滤**，不再「全条目下拉再靠后端拒绝」）。
 * positions 是 `/api/progression` 的 `astrolabe_positions`（含 allowed / editable / note）。
 */
export function starCandidates(positions, index, entries, segments, q) {
  const pos = (positions || []).find((p) => Number(p.index) === Number(index)) || null;
  // 返回值形状固定：options/free/used 始终是数组（调用方不必再判空，界面不会因为缺字段崩）
  if (!pos) return { options: [], free: [], used: [], editable: false,
    reason: "接口没有给出该位置的许可集合（astrolabe_positions 缺这一项）" };
  if (!pos.editable) return { options: [], free: [], used: [], editable: false,
    reason: pos.note || "该位置不可编辑（核心只放星迹·核心）" };
  const allowed = new Set((pos.allowed || []).map(Number));
  const used = new Set();
  for (let i = 0; i < segments.length; i++) {
    for (const star of starsAt(segments, i, q)) {
      if (Number(i) !== Number(index)) used.add(Number(star.id));
    }
  }
  const options = (entries || []).filter((e) => allowed.has(Number(e.id)));
  const free = options.filter((e) => !used.has(Number(e.id)));
  return { options, free, used: [...used], editable: true, position: pos,
    reason: free.length ? null : (options.length ? "该位置许可的星灵都已装在别处" : "后端没有返回该位置许可的星灵") };
}

/** 在位置 index 装入/替换一颗星灵（**一次原子变更**：整份星轮列表一起写回）。
 *  新装上的星灵默认 `点亮=1、闪耀=0`；调用方可以显式传 `twinkle: true`（「装上并闪耀」）。 */
export function setStarAt(segments, q, index, star) {
  const next = segments.map((seg) => seg.slice());
  const bases = basesAt(segments, index, q).map((it) => ({ id: it.id, lit: it.lit !== false }));
  const item = { id: Number(star.id), lit: star.lit === undefined || star.lit === null ? true : !!star.lit,
    twinkle: !!star.twinkle };
  next[Number(index)] = bases.concat([item]);
  return next;
}

/** 卸下位置 index 的星灵；基座与其它位置原样保留。 */
export function removeStarAt(segments, q, index, starId) {
  const next = segments.map((seg) => seg.slice());
  const bases = basesAt(segments, index, q).map((it) => ({ id: it.id, lit: it.lit !== false }));
  const stars = starsAt(segments, index, q)
    .filter((it) => (starId === undefined || starId === null ? false : Number(it.id) !== Number(starId)))
    .map((it) => ({ id: it.id, lit: it.lit !== false, twinkle: !!it.twinkled }));
  next[Number(index)] = bases.concat(stars);
  return next;
}

/** 星灵是否**闪耀**（官方编码第三段）：`twinkle` 为 null（两段写法）时按未闪耀处理。 */
export function starActive(star) {
  if (!star) return false;
  if (star.twinkled !== undefined && star.twinkled !== null) return !!star.twinkled;
  if (star.twinkle === undefined || star.twinkle === null) return false;
  return !!star.twinkle;
}

/** 切换闪耀：只改第三段 `twinkle`；打开闪耀时同时保证 `lit=true`（闪耀必须点亮）。 */
export function toggleActiveAt(segments, index, starId, on) {
  return segments.map((seg) => seg.map((it) => {
    if (Number(it.id) !== Number(starId)) return it;
    const twinkle = !!on;
    return Object.assign({}, it, { lit: twinkle ? true : it.lit !== false, twinkle });
  }));
}

/** 兼容旧名字（内部同一实现）。 */
export const toggleLitAt = toggleActiveAt;

/** 卸下全部星灵：只清可选星灵，核心／连结基座与位置结构原样保留（规格 §1.2）。
 *  结构里查不到基座记录的位置留空段——不在这里按索引猜基座编号，后端
 *  `normalize_astrolabe_bases` 会按图鉴 `astrolabeDefine` 的角色补齐核心 0:1／连结 1:1。 */
export function clearStars(segments, q) {
  return segments.map((seg, i) => basesAt(segments, i, q)
    .map((it) => ({ id: it.id, lit: true })));
}

/** 编辑后是否仍合法（前端预告用；最终以后端校验为准）：闪耀数 ≤ limit 且闪耀必须点亮。 */
export function checkSegments(segments, q, limit) {
  const cap = Number(limit || (q && q.limit) || STAR_LIMIT);
  let twinkled = 0, equipped = 0;
  const seen = {};
  const errors = [];
  for (let i = 0; i < segments.length; i++) {
    for (const star of starsAt(segments, i, q)) {
      equipped += 1;
      if (star.twinkled) {
        twinkled += 1;
        if (star.lit === false) errors.push("星灵 " + star.id + " 闪耀但没有点亮（闪耀必须点亮）");
      }
      if (seen[star.id] !== undefined) {
        errors.push("星灵 " + star.id + " 同时装在位置 " + (seen[star.id] + 1) + " 与 " + (i + 1) + "（跨位置不得重复）");
      } else {
        seen[star.id] = i;
      }
    }
  }
  if (twinkled > cap) {
    errors.push("闪耀星灵 " + twinkled + "/" + cap + "，超过上限：请取消闪耀到 " + cap + " 颗以内（取消闪耀不会卸下星灵）");
  }
  return { counted: twinkled, twinkled, equipped, limit: cap, over: twinkled > cap, errors };
}
