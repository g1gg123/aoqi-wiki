// 星灵三颗上限的**纯函数**（规格 §5）：装备一览与星轮编辑器共用，Node 自检直接驱动。
//
// 计数口径（用户 2026-10-11 确认）：普通星灵 ＋ 专属星灵 ≤ 3；未点亮也占名额；
// 核心／连结**基座**不占名额；位置总数可以超过三个，位置索引与编码结构原样保留。
// 后端给出的 `astrolabe_quota` 是权威（`stars[]` 里每项带 `counted`/`position`/`lit`），
// 前端只做展示与「下一次编辑是否合法」的预告，不自己重算一套不同的规则。

export const STAR_LIMIT = 3;

export function equipmentPanelNote(item, valid) {
  if (valid === false) return "配置无效，仅供查看；没有有效面板，不能声称属性已计入";
  if (item && item.active === false) return "当前未生效，面板属性未计入";
  if (item && item.active === true) return "装备已启用；面板计入情况以有效预览为准";
  return "面板计入情况：接口未返回该条目的生效状态";
}

export function isPlain(v) {
  return !!v && typeof v === "object" && !Array.isArray(v);
}

/** 预览响应里的名额状态；没有后端数据时返回 null（界面显示「未知」，不猜）。 */
export function quotaFrom(preview, prog) {
  const q = preview && preview.astrolabe_quota;
  if (isPlain(q) && Array.isArray(q.stars)) {
    return {
      limit: Number(q.limit || STAR_LIMIT), used: Number(q.used || 0),
      normal: Number(q.normal || 0), exclusive: Number(q.exclusive || 0),
      over: !!q.over, stars: q.stars, bases: Array.isArray(q.bases) ? q.bases : [],
      errors: Array.isArray(q.errors) ? q.errors : [],
      enforced: preview.quota_enforced !== false, readOnly: !!preview.read_only,
      source: "预览接口",
    };
  }
  const limit = prog && prog.astrolabe_limit;
  if (limit !== undefined && limit !== null) {
    return { limit: Number(limit), used: null, normal: null, exclusive: null, over: null,
      stars: [], bases: [], errors: [], enforced: true, readOnly: false, source: "接口只给了上限" };
  }
  return null;
}

/** 顶部计数文本：`星灵 2/3（普通与专属合计）`；超限时明确写「超过上限」。 */
export function quotaText(q) {
  if (!q || q.used === null) return "星灵 未知/3（普通与专属合计；接口未返回当前数量）";
  const base = "已装备星灵 " + q.used + "/" + q.limit + "（普通与专属合计）";
  return q.over ? base + "，超过上限" : base;
}

export function quotaDetail(q) {
  if (!q || q.used === null) return "当前星灵数量未知（不猜），请以预览接口为准。";
  const parts = ["普通 " + (q.normal === null ? "?" : q.normal) + " ＋ 专属 " + (q.exclusive === null ? "?" : q.exclusive)];
  if (q.over) parts.push("超限 " + (q.used - q.limit) + " 颗，请逐颗卸下到 " + q.limit + " 颗");
  parts.push("未点亮的星灵也占名额；核心与连结基座不占名额");
  if (q.readOnly) parts.push("来自对手抓包（只读，不参与本工具的名额阻断）");
  return parts.join("；");
}

export function canAddStar(q) {
  if (!q) return { ok: false, reason: "星灵数量未知：预览接口没有返回名额信息" };
  if (q.over) return { ok: false, reason: "已装备 " + q.used + "/" + q.limit + "，超过上限；请先卸下一颗" };
  if (q.used >= q.limit) {
    return { ok: false, reason: "最多装备 " + q.limit + " 个星灵，请先卸下一颗或替换已有星灵" };
  }
  return { ok: true, reason: null };
}

/** 星轮段（`scheme.astrolabe`）→ 按位置分组；位置索引保留原值，空位不前移。 */
export function segmentsOf(scheme) {
  const raw = (scheme && Array.isArray(scheme.astrolabe)) ? scheme.astrolabe : [];
  return raw.map((seg) => (Array.isArray(seg) ? seg.filter(isPlain) : []));
}

/** 某位置里的基座编号（后端 `astrolabe_quota.stars` 里 counted=false 的就是基座）。 */
export function baseIdsOf(q, index) {
  const out = [];
  for (const star of (q && q.stars) || []) {
    if (star.counted) continue;
    if (Number(star.position) !== Number(index)) continue;
    if (!out.includes(Number(star.id))) out.push(Number(star.id));
  }
  return out;
}

/** 某位置里当前装着的星灵（排除基座，含未点亮）。 */
export function starsAt(segments, index, q) {
  const bases = baseIdsOf(q, index);
  const seg = segments[index] || [];
  return seg.filter((it) => !bases.includes(Number(it.id)))
    .map((it) => {
      const copy = Object.assign({}, it, { id: Number(it.id) });
      copy.active = starActive(copy);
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

/** 在位置 index 装入/替换一颗星灵（**一次原子变更**：整份星轮列表一起写回）。 */
export function setStarAt(segments, q, index, star) {
  const next = segments.map((seg) => seg.slice());
  const bases = basesAt(segments, index, q).map((it) => ({ id: it.id, lit: it.lit !== false }));
  // 可选星灵使用第三段闪耀标记，避免写成仅两段的基座编码后丢失面板增益。
  const item = { id: Number(star.id), lit: star.lit !== false, twinkle: star.twinkle !== false };
  if (star.twinkle !== undefined && star.twinkle !== null) item.twinkle = !!star.twinkle;
  next[Number(index)] = bases.concat([item]);
  return next;
}

/** 卸下位置 index 的星灵；基座与其它位置原样保留。 */
export function removeStarAt(segments, q, index, starId) {
  const next = segments.map((seg) => seg.slice());
  const bases = basesAt(segments, index, q).map((it) => ({ id: it.id, lit: it.lit !== false }));
  const stars = starsAt(segments, index, q)
    .filter((it) => (starId === undefined || starId === null ? false : Number(it.id) !== Number(starId)))
    .map((it) => (it.twinkle === undefined || it.twinkle === null)
      ? { id: it.id, lit: it.lit !== false }
      : { id: it.id, lit: it.lit !== false, twinkle: !!it.twinkle });
  next[Number(index)] = bases.concat(stars);
  return next;
}

/** 星灵是否「点亮／生效」：官方编码第三段（twinkle）是闪耀标记；只有两段时才看 lit。
 *  不论点亮与否都占名额（未点亮不能规避上限）。 */
export function starActive(star) {
  if (!star) return true;
  if (star.twinkle === undefined || star.twinkle === null) return star.lit !== false;
  return !!star.twinkle;
}

/** 切换点亮：有第三段就改 twinkle，否则改 lit（与官方编码口径一致）。 */
export function toggleActiveAt(segments, index, starId, on) {
  return segments.map((seg) => seg.map((it) => {
    if (Number(it.id) !== Number(starId)) return it;
    if (it.twinkle === undefined || it.twinkle === null) return Object.assign({}, it, { lit: !!on });
    return Object.assign({}, it, { twinkle: !!on });
  }));
}

/** 兼容旧名字（内部同一实现）。 */
export const toggleLitAt = toggleActiveAt;

/** 卸下全部星灵：只清可选星灵，核心／连结基座与位置结构原样保留（规格 §5.2）。 */
export function clearStars(segments, q) {
  return segments.map((seg, i) => basesAt(segments, i, q)
    .map((it) => ({ id: it.id, lit: it.lit !== false })));
}

/** 编辑后是否仍合法（前端预告用；最终以后端校验为准）。 */
export function checkSegments(segments, q, limit) {
  const cap = Number(limit || (q && q.limit) || STAR_LIMIT);
  let counted = 0;
  const seen = {};
  const errors = [];
  for (let i = 0; i < segments.length; i++) {
    for (const star of starsAt(segments, i, q)) {
      counted += 1;
      if (seen[star.id] !== undefined) {
        errors.push("星灵 " + star.id + " 同时装在位置 " + (seen[star.id] + 1) + " 与 " + (i + 1) + "（跨位置不得重复）");
      } else {
        seen[star.id] = i;
      }
    }
  }
  if (counted > cap) errors.push("最多装备 " + cap + " 个星灵（普通与专属合计），当前 " + counted + " 个");
  return { counted, limit: cap, over: counted > cap, errors };
}
