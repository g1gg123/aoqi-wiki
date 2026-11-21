// 排行榜守阵：纯函数（棋盘、覆盖率文案、榜单行、详情摘要、守阵配置、载入模拟器敌方、
// 抓取任务文案、出场统计的百分数/排序/外观与各任务文案）。
// #/arena 页面与 Node 自检共用；页面本身**不加载官方资源**：名称只来自守阵记录里的 n 字段，
// 官方文字/技能名/逐只配置由 `/api/arena/defend-config` 按需返回（拿不到就退回只显示编号）。
export const DISPLAY_SLOTS = [0, 3, 6, 1, 4, 7, 2, 5, 8];   // 敌方视角：第 1 纵列在最左，行内 slot % 3

export function nameOf(names, race) {
  const table = names || {};
  return table[String(race)] || String(race);
}

/** 轻量阵型 + 名字 → 九宫格单元（按 DISPLAY_SLOTS 顺序，空格 empty=true）。 */
export function boardCells(formation, names) {
  const bySlot = new Map();
  for (const entry of (formation && formation.ps) || []) {
    if (!entry || !Number.isInteger(entry.p)) continue;
    bySlot.set(entry.p, entry);
  }
  return DISPLAY_SLOTS.map((slot) => {
    const entry = bySlot.get(slot);
    if (!entry) return { slot, empty: true };
    const companion = entry.a && Number(entry.ar) === 2 ? entry.a : null;
    return { slot, empty: false, race: entry.r, name: nameOf(names, entry.r),
      companion: companion ? { race: companion.r, name: nameOf(names, companion.r) } : null };
  });
}

/** 覆盖率人读文案：「已抓 14/50，缺名次 2、4…」/「已抓 50/50，完整」。 */
export function coverageText(coverage) {
  if (!coverage) return "";
  const got = coverage.got || 0;
  const top = coverage.top || 0;
  const missing = coverage.missing || [];
  if (!missing.length) return "已抓 " + got + "/" + top + "，完整";
  const shown = missing.slice(0, 12).join("、");
  return "已抓 " + got + "/" + top + "，缺名次 " + shown
    + (missing.length > 12 ? " 等 " + missing.length + " 个" : "");
}

export function coverageShort(coverage) {
  if (!coverage) return "";
  return (coverage.got || 0) + "/" + (coverage.top || 0);
}

/** 榜单行：先按榜单名次，守阵按 rank 关联；榜单没抓到就从守阵 rank 列出（rank 为空的排最后）。 */
/** 守阵摘要里的防御之力：排位守阵带 `buff_id` 键（值可为 null）；竞技场没有这个键时返回 undefined。 */
function buffOf(defend) {
  if (!defend || !Object.prototype.hasOwnProperty.call(defend, "buff_id")) return undefined;
  return defend.buff_id === undefined ? null : defend.buff_id;
}

/** 任务的守阵摘要里有没有防御之力（只有排位任务有）；榜单据此决定显不显示「防御之力」列。 */
export function hasBuffColumn(task) {
  return ((task && task.defends) || []).some((defend) => buffOf(defend) !== undefined);
}

/**
 * 榜单一行的防御之力单元格 `{text, title}`。`table` 是 `/api/arena/qc-buffs` 的 `buffs`
 * （键是字符串 id，可为 null：还没加载或资源不可用，只显示编号）。
 * 缺守阵写「—」，守阵没记录写「未记录」，表里没有该 id 写「N 号」并在悬停说明。
 */
export function buffCell(row, table) {
  if (!row || !row.defend) return { text: "—", title: "该名次还没有抓到守阵" };
  const id = row.buff_id;
  if (id === null || id === undefined) {
    return { text: "未记录", title: "旧数据没有记录防御之力，可运行 tools/arena_rank/backfill_buff.py 补齐" };
  }
  const info = table ? table[String(id)] : null;
  if (info && info.name) return { text: info.name + "（" + id + "）", title: stripTags(info.desc || "") };
  return { text: String(id) + " 号", title: table ? "官方表里没有第 " + id + " 条（资源版本可能较旧）" : "" };
}

/**
 * 防御之力分布（只数有守阵的行）：`[{key, id, label, count}]`，按次数降序、同次数按 id 升序，
 * 「未记录」排最后。`key` 是筛选用的字符串（id 或 "none"）。
 */
export function buffDistribution(rows, table) {
  const counts = new Map();
  let missing = 0;
  for (const row of rows || []) {
    if (!row || !row.defend || row.buff_id === undefined) continue;
    if (row.buff_id === null) { missing++; continue; }
    counts.set(row.buff_id, (counts.get(row.buff_id) || 0) + 1);
  }
  const out = Array.from(counts.entries())
    .sort((a, b) => b[1] - a[1] || a[0] - b[0])
    .map(([id, count]) => ({ key: String(id), id, label: buffCell({ defend: {}, buff_id: id }, table).text, count }));
  if (missing) out.push({ key: "none", id: null, label: "未记录", count: missing });
  return out;
}

/** 按分布的 `key` 筛榜单行（`key` 为空不筛；筛选时缺守阵的行不显示）。 */
export function filterByBuff(rows, key) {
  if (!key) return rows || [];
  return (rows || []).filter((row) => row.defend && row.buff_id !== undefined
    && (key === "none" ? row.buff_id === null : String(row.buff_id) === key));
}

export function rankRows(task) {
  const ranks = (task && task.ranks) || [];
  const defends = (task && task.defends) || [];
  const used = new Set();
  const rows = [];
  const take = (rank, username) => {
    let found = defends.find((item) => item.rank !== null && item.rank !== undefined && item.rank === rank);
    if (!found && username) {
      found = defends.find((item) => item.rank === null || item.rank === undefined);
      if (found && found.name !== username) found = null;
    }
    if (found) used.add(found);
    return found || null;
  };
  for (const entry of ranks) {
    const rank = entry.rank;
    const defend = take(rank, entry.username);
    rows.push({ rank, username: entry.username || "", nick_name: entry.nick_name || "",
      display: entry.nick_name || entry.username || "—", power: entry.ever_max_zdl,
      defend, missing: !defend, buff_id: buffOf(defend) });
  }
  for (const defend of defends) {
    if (used.has(defend)) continue;
    rows.push({ rank: defend.rank === undefined ? null : defend.rank,
      username: defend.name || "", nick_name: "", display: defend.name || "—",
      power: defend.power, defend, missing: false, only_defend: true, buff_id: buffOf(defend) });
  }
  const key = (row) => (row.rank === null || row.rank === undefined ? 1e9 : row.rank);
  return rows.sort((a, b) => key(a) - key(b));
}

/** 守阵详情里的精灵身份。 */
export function roleOf(pet) {
  if (!pet) return "";
  if (pet.companion_to !== null && pet.companion_to !== undefined) return "同格附属";
  return pet.contract ? "契约精灵" : "主精灵";
}

/** `extra` 里有没有防御之力的键（竞技场守阵的 `extra` 不出现这个键）。 */
function hasDefenseBuff(extra) {
  return Boolean(extra) && Object.prototype.hasOwnProperty.call(extra, "defense_buff");
}

/**
 * 防御之力文案：有官方表「多职协同（25）」；没有官方表（或表里没有名称）只写「25 号」；
 * 旧数据没记录时「未记录（旧数据）」。`extra` 没有 `defense_buff` 键（竞技场）时返回 null，
 * 调用方据此不显示这一行。
 */
export function defenseBuffLabel(extra, config) {
  if (!hasDefenseBuff(extra)) return null;
  const info = config && config.defense_buff ? config.defense_buff : null;
  const id = info && info.id !== null && info.id !== undefined ? info.id : extra.defense_buff;
  if (id === null || id === undefined) return "未记录（旧数据）";
  if (info && info.name) return info.name + "（" + id + "）";
  return String(id) + " 号";
}

/** 详情里的技能/加成行（只显示技能号，页面不加载官方资源）。 */
export function extraLines(extra) {
  const out = [];
  if (!extra) return out;
  if (extra.affix) out.push(["阵型加成", String(extra.affix) + " 档"]);
  if (extra.hero_skill) out.push(["英雄技", String(extra.hero_skill)]);
  if (extra.psychic_skill) out.push(["通灵技", String(extra.psychic_skill)]);
  if (extra.element_skill_id) out.push(["元素技", String(extra.element_skill_id)]);
  if (extra.tsd && !extra.element_skill_id) out.push(["元能技", extra.tsd]);
  if (hasDefenseBuff(extra)) out.push(["防御之力", defenseBuffLabel(extra, null)]);
  return out;
}

// ---------------------------------------------------------------- 官方配置（/api/arena/defend-config）

/** 说明原文 → 纯文本（官方文字里带 <br> 之类的标签，悬停标题里去掉）。 */
function stripTags(text) {
  return String(text === null || text === undefined ? "" : text).replace(/<[^>]*>/g, "");
}

/** 阵型加成显示：「<官方文字>（第 N 档）」；官方表拿不到时用本地表并标注「本地表」。 */
export function affixLabel(extra, config, localTable) {
  const affix = config && config.affix ? config.affix : null;
  const id = affix && affix.id !== null && affix.id !== undefined
    ? affix.id : (extra ? extra.affix : null);
  if (id === null || id === undefined || id === "") return "未知（守阵记录没有加成档位）";
  if (id === 0) return "无加成";
  const desc = affix ? affix.desc : null;
  if (desc !== null && desc !== undefined && desc !== "") return desc + "（第 " + id + " 档）";
  const local = (localTable || {})[String(id)];
  if (local) return local + "（第 " + id + " 档，本地表）";
  return String(id) + " 档";
}

/** 技能显示：有名称「名称（id）」，没有名称只显示 id。 */
export function skillLabel(info, id) {
  const value = info && info.id !== null && info.id !== undefined ? info.id : id;
  if (value === null || value === undefined) return "未知";
  const name = info ? info.name : null;
  return name ? name + "（" + value + "）" : String(value);
}

/** 元能技一行里的目标文案：「→ 第 S 格 名称（本体名）」。 */
function targetText(target) {
  if (!target || !target.name) {
    const instance = target ? target.instance_id : null;
    return "实例 " + (instance === null || instance === undefined ? "?" : instance) + "（不在守阵里）";
  }
  const slot = target.slot === null || target.slot === undefined ? "?" : String(target.slot + 1);
  const base = target.base_name && target.base_name !== target.name ? "（" + target.base_name + "）" : "";
  return "第 " + slot + " 格 " + target.name + base;
}

/**
 * 布阵信息行（官方配置版）：阵型加成、英雄技、通灵技、每个元能技一行。
 * `config` 为 null（资源不可用）时退回旧的 `extraLines` 内容，`title` 为空。
 */
export function configLines(extra, config, localAffixes) {
  if (!config) return extraLines(extra).map(([label, value]) => ({ label, value, title: "" }));
  const lines = [{ label: "阵型加成", value: affixLabel(extra, config, localAffixes), title: "" }];
  // 排位守阵的防御之力：紧跟在阵型加成之后；竞技场的 extra 没有这个键，不显示这一行
  if (hasDefenseBuff(extra)) {
    lines.push({ label: "防御之力", value: defenseBuffLabel(extra, config),
      title: stripTags(config.defense_buff ? config.defense_buff.desc : "") });
  }
  const hero = config.hero_skill;
  const heroId = hero ? hero.id : (extra ? extra.hero_skill : null);
  if (heroId !== null && heroId !== undefined && heroId !== "") {
    lines.push({ label: "英雄技", value: skillLabel(hero, heroId),
      title: stripTags(hero ? hero.desc : "") });
  }
  const psychic = config.psychic_skill;
  const psychicId = psychic ? psychic.id : (extra ? extra.psychic_skill : null);
  if (psychicId !== null && psychicId !== undefined && psychicId !== "") {
    lines.push({ label: "通灵技", value: skillLabel(psychic, psychicId),
      title: stripTags(psychic ? psychic.desc : "") });
  }
  for (const item of config.transform_skills || []) {
    let value = skillLabel(item, item.id);
    const targets = (item.targets || []).map(targetText);
    if (targets.length) value += " → " + targets.join("；");
    else if (item.type !== 2) value += "（守阵里没有选目标）";
    if (item.type === 2) {
      // 幻元技要写清选了哪个属性（后端已把属性编号译成中文名）
      const chosen = (item.targets || []).map((target) => target.attribute)
        .filter((attribute) => attribute !== null && attribute !== undefined);
      if (chosen.length) value += "　选：" + chosen.join("、");
    }
    lines.push({ label: item.type_name || "元能技", value, title: stripTags(item.desc) });
  }
  return lines;
}

/** 精灵显示名：皮肤时「皮肤名 ｜ 本体：本体名」；本体名未知时标注，不伪造。 */
export function nameWithBase(pet) {
  if (!pet) return "";
  const race = pet.race_id === null || pet.race_id === undefined ? "" : String(pet.race_id);
  const name = pet.name || race;
  if (pet.base_name === null || pet.base_name === undefined) return name + "（本体未知）";
  if (pet.is_skin) return name + " ｜ 本体：" + pet.base_name;
  return name;
}

/** 比例字段：后端给的是小数（0.49 = 49%），显示成百分数并去掉多余的 0。 */
export function ratio(value) {
  if (value === null || value === undefined || value === "") return "未知";
  const number = Number(value);
  if (!Number.isFinite(number)) return "未知";
  return String(Math.round(number * 10000) / 100) + "%";
}

/** 面板行：[[label, text]]；`panel` 为 null（养成编码不完整）时返回空。 */
export function panelRows(panel) {
  if (!panel) return [];
  const rows = [];
  for (const key of ["生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防"]) {
    const value = panel[key];
    rows.push([key, value === null || value === undefined ? "未知" : Number(value).toLocaleString("en-US")]);
  }
  for (const key of ["暴击率", "防暴率", "命中率", "闪避率", "破击率", "格挡率"]) {
    rows.push([key, ratio(panel[key])]);
  }
  for (const key of ["强化之力", "抵抗之力"]) {
    const value = panel[key];
    rows.push([key, value === null || value === undefined ? "未知" : String(value)]);
  }
  const vigour = panel["起始气势"];
  rows.push(["起始气势", vigour === null || vigour === undefined ? "未知" : String(vigour)]);
  return rows;
}

function levelText(level) {
  // 专属元魂没有等级字段：不写「Lv?」，只显示名称
  return level === null || level === undefined ? "" : " Lv" + level;
}

/** 养成行：[[label, text, title]]（星神/天迹星轮/元魂/源兽神觉）。 */
export function equipmentRows(equipment) {
  if (!equipment) return [];
  const stargod = equipment.stargod || [];
  const astrolabe = (equipment.astrolabe || []).filter((item) => !item.base);
  const badge = equipment.badge || [];
  const sacred = equipment.sacred;
  const sacredText = !sacred ? "无"
    : (sacred.name ? sacred.name + " 星级 " + sacred.star_level + " / 阶级 " + sacred.stage_level
      : "编号 " + sacred.id + "（名称未知）");
  return [
    ["星神", stargod.length
      ? stargod.map((item) => (item.name || "") + levelText(item.level)).join("、") : "未装备",
      stargod.map((item) => item.effect || "").filter(Boolean).join("\n")],
    ["天迹星轮", astrolabe.length
      ? astrolabe.map((item) => (item.name || "") + (item.twinkled ? "（闪耀）" : "")).join("、") : "未装备",
      astrolabe.map((item) => item.effect || "").filter(Boolean).join("\n")],
    ["元魂", badge.length
      ? badge.map((item) => (item.name || "") + levelText(item.level)
        + (item.kind === "专属" && item.exclusive_active === false ? "（未激活）" : "")).join("、") : "未装备",
      badge.map((item) => item.effect || "").filter(Boolean).join("\n")],
    ["源兽神觉", sacredText, sacred ? (sacred.effect || "") : ""],
  ];
}

/** 技能行：[[label, text, title]]（普攻/超杀/天命 + 图鉴里的专属技能）。 */
export function skillRows(skills) {
  if (!skills) return [["技能", "未知", ""]];
  const rows = [];
  for (const [key, label] of [["normal", "普攻"], ["super", "超杀"], ["legend", "天命"]]) {
    const item = skills[key];
    if (!item) {
      rows.push([label, "未知", ""]);
      continue;
    }
    rows.push([label, skillLabel(item, item.id), stripTags(item.desc !== undefined ? item.desc : item.text)]);
  }
  for (const item of skills.extras || []) {
    rows.push([item.kind || "专属技能", skillLabel(item, item.id),
      stripTags(item.desc !== undefined ? item.desc : item.text)]);
  }
  return rows;
}

/** 未知字段 → 「键：原因」列表（详情里的「未知字段」折叠区）。 */
export function unknownText(unknown) {
  if (!unknown) return [];
  return Object.keys(unknown).map((key) => key + "：" + unknown[key]);
}

/** 采集时间：取文件清单里最新的修改时间。 */
export function collectTime(files) {
  let latest = 0;
  for (const file of files || []) latest = Math.max(latest, file.mtime || 0);
  return latest;
}

export function formatTime(seconds) {
  if (!seconds) return "—";
  const date = new Date(seconds * 1000);
  const pad = (n) => String(n).padStart(2, "0");
  return date.getFullYear() + "-" + pad(date.getMonth() + 1) + "-" + pad(date.getDate())
    + " " + pad(date.getHours()) + ":" + pad(date.getMinutes());
}

/** 数据源下拉项：合并全部 + 每个文件（去掉 capture/ 前缀）。

 *  `total` 是任务里实际可用的守阵条数（合并/去重后）；不传时退回按文件统计，
 *  页面上应与「N 条守阵」汇总口径一致。 */
export function sourceOptions(files, total) {
  const list = files || [];
  const count = total === undefined || total === null
    ? list.reduce((n, file) => n + ((file.stats && file.stats.defends) || 0), 0)
    : total;
  const options = [{ value: "", label: "合并全部（" + list.length + " 个文件，" + count + " 条守阵）" }];
  for (const file of list) {
    const short = String(file.name || "").replace(/^capture\//, "");
    options.push({ value: file.name, label: short + "（" + ((file.stats && file.stats.defends) || 0) + " 条）" });
  }
  return options;
}

/** 右阵来源的显示文案（模拟器首页与守阵页共用）。 */
export function pvpLabel(pvp) {
  if (!pvp) return "";
  if (pvp.arena) {
    const label = pvp.label || {};
    const parts = ["排行榜：" + (label.task || pvp.arena.task || "")];
    if (label.rank !== null && label.rank !== undefined) parts.push("第 " + label.rank + " 名");
    const player = label.player || pvp.arena.name;
    if (player) parts.push(player);
    return parts.join(" ");
  }
  if (pvp.pcap) return "抓包：" + pvp.pcap + (pvp.uid !== null && pvp.uid !== undefined ? "　对手 UID " + pvp.uid : "");
  return "";
}

// ---------------------------------------------------------------- 抓取任务（/api/arena/jobs）

/** 任务状态文案：`已结束（退出码 0）` / `失败（退出码 2）` / `运行中` / `等待提权` / `中断` …。 */
export function jobStateText(job) {
  if (!job) return "";
  const state = job.state || "";
  const code = job.exit_code;
  if (job.finished && code !== null && code !== undefined) return state + "（退出码 " + code + "）";
  return state;
}

/** 抓取表单值 → 请求体：去掉空字段、`top` 转整数、`ranks` 去空格；非法时返回 `{ error }`。 */
export function jobRequest(form) {
  const values = form || {};
  const kind = values.kind;
  if (!kind) return { error: "请选择抓取种类" };
  const body = { kind };
  if (kind === "task") {
    if (!values.task) return { error: "单个任务抓取要选择任务" };
    body.task = values.task;
    const ranks = String(values.ranks === null || values.ranks === undefined ? "" : values.ranks).replace(/\s/g, "");
    if (ranks) {
      if (!/^[0-9,\-]+$/.test(ranks)) return { error: "名次只允许数字、逗号和连字符，例如 1-5,8" };
      body.ranks = ranks;
    }
    const topText = values.top === null || values.top === undefined ? "" : String(values.top).trim();
    if (topText) {
      const top = Number(topText);
      if (!Number.isInteger(top) || top < 1 || top > 100) return { error: "前 N 名应为 1–100 的整数" };
      body.top = top;
    }
  }
  if (kind === "sweep_all" && values.only) body.only = values.only;
  const title = values.title === null || values.title === undefined ? "" : String(values.title).trim();
  if (title) {
    if (title.length > 64 || /[\x00-\x1f]/.test(title)) {
      return { error: "窗口标题不能含控制字符且不超过 64 字" };
    }
    body.title = title;
  }
  if (values.foreground) body.foreground = true;
  if (values.assume_lobby) body.assume_lobby = true;
  return body;
}

/** 一行摘要：`<id>　<种类说明>　<状态>　<任务/只扫>　开始 <时间>`。 */
export function jobSummary(job, kinds) {
  if (!job) return "";
  const args = job.args || {};
  const parts = [job.job_id || "", (kinds || {})[job.kind] || job.kind || "", jobStateText(job)];
  if (args.task) parts.push(args.task);
  else if (args.only) parts.push("只扫 " + args.only);
  if (job.started) parts.push("开始 " + formatTime(job.started));
  return parts.filter((text) => text !== "" && text !== null && text !== undefined).join("　");
}

// ---------------------------------------------------------------- 出场统计（/api/arena/stats）

/** 出场率：0.12345 → "12.3%"；null/非数字 → "—"。 */
export function percentText(rate) {
  if (rate === null || rate === undefined || rate === "") return "—";
  const number = Number(rate);
  if (!Number.isFinite(number)) return "—";
  return (Math.round(number * 1000) / 10).toFixed(1) + "%";
}

/** 排序（返回新数组，不改原数组）：key = count / rate / name；同值时按 key（raceId）升序。 */
export function sortStats(rows, key, desc) {
  const direction = desc ? -1 : 1;
  const field = key === "name" ? "name" : (key === "rate" ? "rate" : "count");
  return (rows || []).slice().sort((a, b) => {
    const left = field === "name" ? String(a.name || "") : Number(a[field]) || 0;
    const right = field === "name" ? String(b.name || "") : Number(b[field]) || 0;
    if (left === right) return (a.key || 0) - (b.key || 0);
    return (left < right ? -1 : 1) * direction;
  });
}

/** 外观归并文案：`皮肤名×3、本体名×1`；没有外观时空串。 */
export function skinText(skins) {
  return (skins || [])
    // 同名外观可能是不同 raceId，有名字时带上编号
    .map((skin) => (skin.name ? skin.name + "#" + skin.race_id : String(skin.race_id)) + "×" + skin.count)
    .join("、");
}

/** 各任务次数文案：`经典·战区1（希望）:3 排位赛·传说榜:1`；次数 0 的不列。 */
export function taskCountsText(tasks, taskNames) {
  const table = tasks || {};
  const names = taskNames || {};
  return Object.keys(table)
    .filter((key) => (table[key] || 0) > 0)
    .sort((a, b) => (table[b] || 0) - (table[a] || 0) || (a < b ? -1 : 1))
    .map((key) => (names[key] || key) + ":" + table[key])
    .join(" ");
}

/** 详情 → 试用模拟器右阵 Side（与 store.setSide / normalizeSide 的结构一致）。 */
export function arenaSide(detail, task) {
  return {
    formation: detail.formation,
    affix: (detail.extra && detail.extra.affix) || 0,
    scene_plugins_off: [],
    scene_plugins_add: [],
    extras: {},
    pvp: {
      arena: { task: task.key, uid: detail.uid, name: detail.name, file: detail.file || null },
      names: detail.names || {},
      label: { player: detail.name, rank: detail.rank, task: task.name, scene: task.scene },
    },
  };
}

/** 下载守阵原始 JSON 的文件名。 */
export function downloadName(task, detail) {
  const rank = detail && detail.rank !== null && detail.rank !== undefined ? "rank" + detail.rank : "unranked";
  const name = detail && detail.name ? String(detail.name) : "defend";
  return "arena-" + (task && task.key ? task.key : "task") + "-" + rank + "-" + name + ".json";
}
