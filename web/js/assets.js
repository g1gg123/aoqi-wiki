// 官方静态资源运行时层（方案 A：官方素材 + CSS 降级）。
//
// 设计依据：docs/superpowers/specs/2026-10-28-前端视觉与官方资源-design.md 第 7 节。
// 三条铁律（本模块只做这三件事）：
// 1) **只从本机** `web/assets/official/` 读，运行时绝不请求官方 CDN、H5 站点或任何外网；
// 2) manifest 缺失 / 图片 404 / 未知属性编号 / 未知职业 / 未知 raceId → 一律「中文文字 + CSS 占位」降级，
//    不显示破图、不抛错、不阻断页面；
// 3) 图标与头像都是**增量装饰**：可读文本（名称、属性、职业、数值）一条都不删，颜色不是唯一提示。
//
// 模块分两层：
// 1) 纯函数层（Node 自检 `assets.selftest.mjs` 直接调用，不碰 DOM、不联网）：
//    parseManifest / attrIconRel / jobIconList / jobIconFor / jobIconRel / jobFrameOfCode / faceIconId / avatarRel …
// 2) DOM 层（浏览器用）：attrIcon / jobIcons / jobIcon / avatar / avatarFrame，资源缺失时给文字占位。
//
// **图标来源（2026-10-28 定稿）**：职业/属性图标只认 `manifest.flash_native` 这一段 ——
// 来自 `interact/petattribute_res` 的 `jobtype_res`(281)/`racetype_res`(62) 矢量帧，t15 用 FFDec 逐帧导出，
// 键是 `job/<职业帧标签去掉 j>.png` / `attr/<神属性名>.png`。旧的 `common/icon`（jobicon/attributeicon）
// 与同源 `petmark` 是 **H5 端美术**（主人截图核对），前端按路径形状整批拒绝，即使 manifest 里还残留。
// 精灵头像（peticon）另有更严的闸：只认 t2 导出的**透明头像 PNG**（`kind=icon` + `.png` + sha256），
// 旧 `_L` 立绘海报（`kind=poster` / `.jpg`）**永远不能**当头像，既不当图标也不作回退（见下方「精灵头像」段）。
// 阵框与头像框（ui/v3）不受影响。
//
// 资源清单由 `tools/fetch_official_ui.py`（阵框/头像框）、`tools/fetch_flash_native_icons.py`
// （Flash 原生职业/属性帧）与 `tools/fetch_peticon.py`（精灵头像，写 manifest.peticon.index）生成；
// 它们只填充同一份 manifest，接口不变。
import { el, shortName } from "./util.js";

/** 资源根目录（相对 web/ 页面）。manifest 里的路径都相对这里。 */
export const ASSET_ROOT = "assets/official/";
export const MANIFEST_URL = ASSET_ROOT + "manifest.json";

// ================================================================ 图标来源：只认 Flash 原生（flash_native）
//
// 2026-10-28 结论（主人截图核对 + t11 定位 + t15 导出）：
// **布阵面板画的职业/属性图标不是 `common/icon/*` 那套 PNG**。`common/icon/jobicon@res.fui` 与
// `attributeicon@res.fui` 是同族 **H5 端美术**（`job_21` 蓝白 vs Flash 神速金红，造型也不同），
// 前端**一律不引用** —— 即使旧 manifest 里还残留 `attr/attr_22.png`、`job/job_21.png` 之类的条目。
//
// 真正的 Flash 原生图标来自 `interact/petattribute_res~2025053032506867.swf` 里两个 Sprite 的**矢量帧**：
// - 职业：`mmo.interacthelper.jobtype_res`（标签 281，48 帧，帧标签 `j<职业名>`，帧号 = 官方职业编号）；
// - 属性：`mmo.interacthelper.racetype_res`（标签 62，28 帧，帧号 21–28 = 图鉴 `attributes` 的 21–28）。
// t15 用 FFDec 逐帧导出 + 透明裁剪成 38 张 PNG（职业 30 + 神属性 8），登记在
// `manifest.flash_native.files`，键是 **`job/<帧标签去掉 j>.png` / `attr/<神属性名>.png`**。
// 旧的 `job_21.png` / `attr_22.png` 命名与 `maps.job_pages` / `maps.attr_pages` 已随 t15 清空，
// 前端**不再按页号或旧文件名取图**，只按「名字」或「帧号（= 官方职业编号）」在新段里查。
//
// 同族的 `common/icon/petmark` 也没法证明是 Flash 原生美术，t15 已连同目录一起停用（前端不再引用）。

/** 图标唯一允许的来源段（manifest 里的键名）。其它来源一律不取图。 */
export const ICON_SOURCE_KEY = "flash_native";

/**
 * 明确禁用的旧来源路径：即使某个 manifest 里还登记着它们，也**永远不返回 URL**。
 * 这不是「按文件名含 H5 过滤」——`job_21`/`attr_22` 名字很干净，但整套来源都不对，
 * 所以按**路径形状**整批拒绝：`attr/attr_<数字>.png`、`job/job_<数字>.png`（common/icon 的旧命名）
 * 与整个 `petmark/`（同源未证实）。
 */
export const BLOCKED_ICON_RELS = [
  /^attr\/attr_\d+\.png$/,
  /^job\/job_\d+\.png$/,
  /^petmark\//,
];

/** 路径是否属于被禁用的旧来源（common/icon 与同源 petmark）。 */
export function isBlockedIconRel(rel) {
  const text = String(rel || "");
  return BLOCKED_ICON_RELS.some((re) => re.test(text));
}

// 双职组合：后端 `aoqi_sim/jobs.py::DUAL_GROUP` 的分组名 → **官方帧标签名**（帧 40–48，
// 双职是单帧独立美术，不是两个单职拼起来）。官方帧标签的语序与分组名不同（元素英雄 → 超级英雄_元素师），
// 所以这里逐条写成显式映射，不做字符串拼接。
//   召唤英雄 = 超级英雄(29/39) + 神召唤师(26/36) → j超级英雄_神召唤师（帧 40）
//   元素召唤 = 神召唤师 + 元素师(19/20)        → j神召唤师_元素师（帧 41）
//   元素英雄 = 超级英雄 + 元素师               → j超级英雄_元素师（帧 42）
//   元素通灵 = 通灵师(28/38) + 元素师           → j通灵师_元素师（帧 43）
//   赋能通灵 = 赋能师(17/18) + 通灵师           → j赋能师_通灵师（帧 44）
//   赋能召唤 = 赋能师 + 神召唤师               → j赋能师_神召唤师（帧 46）
//   幻元通灵 = 通灵师 + 幻元师(42/43)           → j幻元师_通灵师（帧 48；t15 换 279 后帧标签语序是「幻元师_通灵师」）
export const DUAL_LABEL_OF_GROUP = {
  召唤英雄: "超级英雄_神召唤师",
  元素召唤: "神召唤师_元素师",
  元素英雄: "超级英雄_元素师",
  元素通灵: "通灵师_元素师",
  赋能通灵: "赋能师_通灵师",
  赋能召唤: "赋能师_神召唤师",
  幻元通灵: "幻元师_通灵师",
};

// 官方职业编号（`JobTypeConfigXML`）→ 图标帧号（`jobtype_res` 帧号）。
//
// 物魔两版共用同一帧（t1 报告第 6 节：7,8 / 9,10 / 11,12 / 14,15 / 17,18 / 19,20 / 21,31 … 39），
// 官方帧只导了物理版，所以查帧号前先把「魔法版编号」折回物理版。
//
// **40–48 段必须特别小心**：编号与帧号在这一段不是同一套含义。
//   编号 40/41 = 天觉者（物/魔），图标在帧 **45**；
//   编号 42/43 = 幻元师（物/魔），图标在帧 **47**；
//   帧 40–44 / 46 / 48 是官方**双职组合帧**（超级英雄_神召唤师 …），编号里不会出现，
//   也不能拿来当某一成分的图标（t8：双职按成分分别显示，不用组合帧）。
export const JOB_FRAME_OF_CODE = {
  8: 7, 10: 9, 12: 11, 15: 14,          // 普通攻击类型：物魔共用物理帧
  18: 17, 20: 19, 36: 26, 38: 28, 39: 29, // 特殊职业的魔法版
  31: 21, 32: 22, 33: 23, 34: 24, 35: 25, 37: 27, // 基础职业与神英雄/神巨人的魔法版
  40: 45, 41: 45,                        // 天觉者（帧 45）
  42: 47, 43: 47,                        // 幻元师（帧 47）
};
// 兼容旧名（自检/外部调试用），语义已升级为「编号 → 图标帧号」。
export const JOB_MAGIC_ALIAS = JOB_FRAME_OF_CODE;

/** 官方职业编号 → 图标帧号；非法编号返回 null，表里没有的编号原样返回（老编号帧号相同）。 */
export function jobFrameOfCode(code) {
  const n = Number(code);
  if (!Number.isInteger(n) || n <= 0) return null;
  return JOB_FRAME_OF_CODE[n] || n;
}

// 图鉴属性编号 → 中文属性名（与 `aoqi_sim/jobs.py::ELEMENT_NAMES`、`sim/consts.js::ELEMENTS` 同一份官方口径）。
// 只用于「按名字取图」与文字降级；1–20（老时代属性）Flash 面板不画图标，一律不取图。
export const ATTR_NAMES = {
  21: "神草", 22: "神水", 23: "神火", 24: "神暗",
  25: "神光", 26: "神灵", 27: "神无极", 28: "神幻",
};
export const ATTR_COUNT = 28;

// 无官方头像时按属性上色的兜底色（只是装饰；文字首字 + title 才是可读信息）
export const ELEMENT_COLORS = {
  1: "#6b6047", 2: "#4d6a52", 3: "#4a5f77", 4: "#7a5a45", 5: "#6a5a7d",
  21: "#3f7a4a", 22: "#2f6ea0", 23: "#a8442f", 24: "#5a3f70",
  25: "#a08a3a", 26: "#8a3f3f", 27: "#5b5f6b", 28: "#7a3f6a",
};
export const AVATAR_FALLBACK_COLOR = "#4a3d22";

// 精灵头像的 faceId 规则（官方 `PetIconConfig`，t1 报告第 8 节反汇编核实）：
// faceId ≥ 10000 且不在 `AVAILABLE_FACEID_AFTER10000` 这 20 项里时，资源名取 `faceId % 10000`。
export const FACEID_SPECIAL_FLAG = 10000;
export const FACEID_WHITELIST = [
  10366, 60379, 60392, 70999, 71246, 71999, 72999, 73999, 74999, 75999,
  111691, 121691, 131691, 101414, 101951, 70782, 70783, 70784, 72848, 179998,
];

const isPlain = (v) => !!v && typeof v === "object" && !Array.isArray(v);
const endsWithSlash = (s) => /\/$/.test(s);

// 头像产物的硬闸（2026-10-28 t2 后口径）：
// - **只**接受 `kind=icon` 的透明 PNG（t2 用 FFDec 导出、按 alpha 包围盒裁切，并记录 sha256）；
// - `_L` 立绘海报是 JPEG（`kind=poster`），**不是头像**：旧 manifest 残留、浏览器缓存、手写条目
//   都不能让它走头像路径（既不当图标画，也不作「有头像」的回退）。
// 因此同时卡「kind」「扩展名」「t2 的 sha256」「manifest 本地登记」四道，任一不满足就返回 null，
// 由调用方走「属性色 + 名字首字」文字占位。
export const POSTER_EXT = /\.(?:jpe?g)$/i;
export const AVATAR_ICON_EXT = /\.png$/i;
const SHA256_RE = /^[0-9a-f]{64}$/i;

/** 路径是否是 peticon 的立绘海报（`peticon/<id>.jpg`）。残留 manifest 里的这种路径永不登记。 */
export function isPosterAvatarRel(rel) {
  return /^peticon\//i.test(String(rel || "")) && POSTER_EXT.test(String(rel || ""));
}

/** 路径是否是海报（任意目录的 .jpg/.jpeg）；头像取图层用它一票否决。 */
export function isPosterRel(rel) {
  return POSTER_EXT.test(String(rel || ""));
}

/**
 * 是否是可用的真实透明头像条目（t2 口径）。
 *
 * 四个条件缺一不可：manifest 登记过该路径、扩展名是 `.png`、条目 `kind === "icon"`、
 * 条目带 t2 写入的 sha256。海报（`.jpg` / `kind=poster`）与未经验证的旧条目一律 false。
 */
export function isVerifiedAvatarRel(manifest, rel) {
  const m = manifest || EMPTY;
  if (typeof rel !== "string" || !rel) return false;
  if (isPosterRel(rel) || !AVATAR_ICON_EXT.test(rel)) return false;
  if (isBlockedIconRel(rel) || isH5Name(rel)) return false;
  if (!m.available || !m.known.has(rel)) return false;
  const item = (m.peticonByRel && m.peticonByRel[rel]) || null;
  if (!isPlain(item) || String(item.kind || "") !== "icon") return false;
  return typeof item.sha256 === "string" && SHA256_RE.test(item.sha256);
}

/** 资源不可用时的空 manifest：所有查表都返回 null，界面走 CSS + 文字降级。 */
export function unavailableManifest(root, reason) {
  const dir = typeof root === "string" && root ? (endsWithSlash(root) ? root : root + "/") : ASSET_ROOT;
  return {
    available: false, root: dir, reason: String(reason || "官方资源不可用"),
    files: {}, maps: {}, known: new Set(),
    peticon: {}, peticonIndex: {}, peticonFiles: {}, peticonByRel: {}, peticonByRace: {},
    peticonSuperseded: {}, posterRels: new Set(),
    flashNative: { available: false, files: {}, attrById: {}, attrByName: {}, jobByName: {}, jobByFrame: {} },
    whitelist: FACEID_WHITELIST.slice(), generatedAt: null,
  };
}

const EMPTY = unavailableManifest(ASSET_ROOT, "manifest 还没加载");

/**
 * manifest 文本/对象 → 归一化结构（纯函数，不联网）。
 *
 * `opts.root` 是 manifest 所在目录（默认 `assets/official/`），用来拼图片 URL。
 * 任何异常输入（null、非 JSON、数组、没有资源的空对象）都返回 `available:false` 的空 manifest，
 * 页面据此走 CSS 兜底，不报错。
 */
export function parseManifest(raw, opts) {
  const o = opts || {};
  const root = typeof o.root === "string" && o.root ? o.root : ASSET_ROOT;
  let data = raw;
  if (typeof raw === "string") {
    try { data = JSON.parse(raw); } catch (err) {
      return unavailableManifest(root, "manifest.json 不是合法 JSON：" + ((err && err.message) || err));
    }
  }
  if (!isPlain(data)) return unavailableManifest(root, "manifest.json 内容不是对象");
  const files = isPlain(data.files) ? data.files : {};
  const maps = isPlain(data.maps) ? data.maps : {};
  const peticon = isPlain(data.peticon) ? data.peticon : {};
  const peticonFiles = isPlain(peticon.files) ? peticon.files : {};
  const peticonIndex = isPlain(peticon.index) ? peticon.index : {};
  // 头像索引：files 键是 iconId，index 键是 raceId（同一张图可能被多个 raceId 共用，t2 已把别名都登记）。
  // 另建 rel → 条目表，让「index 只写路径」的别名也能回到 files 里的 kind/sha 证据。
  const peticonByRel = {};
  // raceId → rel 的**别名表**：t2 每条 files 带 `race_ids` / `races[]`（皮肤组里共用同一张图的成员，
  // 例如 6528 与 7405 共用 `peticon/7405.png`）。index 偶尔会落后于 files（旧清单、手写清单），
  // 这张表让「官方别名关系」仍然生效；能不能用最终仍由 isVerifiedAvatarRel 的四道闸决定。
  const peticonByRace = {};
  for (const [iconId, item] of Object.entries(peticonFiles)) {
    if (!isPlain(item) || typeof item.rel !== "string" || !item.rel) continue;
    peticonByRel[item.rel] = item;
    const races = [];
    if (Array.isArray(item.race_ids)) races.push.apply(races, item.race_ids);
    if (Array.isArray(item.races)) races.push.apply(races, item.races.map((r) => (isPlain(r) ? r.race_id : null)));
    races.push(iconId, item.race_id, item.show_face_id);
    for (const race of races) {
      if (race === null || race === undefined || race === "") continue;
      const key = String(race);
      if (!(key in peticonByRace)) peticonByRace[key] = item.rel;
    }
  }
  // 官方 faceId 规则改写过的旧映射（t2 的 `superseded`）：raceId → 新的展示图。
  // 旧图仍留在 web/assets 里，但**不进 index**：旧清单把 raceId 指回旧图时，这里改回新图。
  const peticonSuperseded = {};
  for (const [race, item] of Object.entries(isPlain(peticon.superseded) ? peticon.superseded : {})) {
    if (isPlain(item) && typeof item.new_rel === "string" && item.new_rel) peticonSuperseded[race] = item;
  }
  // 「本地有没有这个文件」的权威集合：files 的键 + maps 的路径值 + 头像产物路径 + flash_native 产物路径。
  // 只认 manifest 记过的条目，**不做 404 探测**（设计 §7.2）。
  // 旧 common/icon 与同源 petmark 的路径即使还残留在这里，也**不进集合**（见 isBlockedIconRel）；
  // peticon 的海报（`.jpg` / `kind=poster`）同样不进集合 —— 海报不是头像，连 URL 都不该拼出来。
  const known = new Set();
  const posterRels = new Set();
  const addKnown = (rel) => {
    if (typeof rel !== "string" || !rel) return;
    if (isBlockedIconRel(rel) || isH5Name(rel)) return;   // 旧 H5 来源 / H5 命名：永不登记
    if (isPosterAvatarRel(rel)) { posterRels.add(rel); return; }
    known.add(rel);
  };
  for (const rel of Object.keys(files)) addKnown(rel);
  for (const group of ["attr", "job", "petmark", "ui"]) {
    const table = maps[group];
    if (!isPlain(table)) continue;
    for (const rel of Object.values(table)) addKnown(rel);
  }
  for (const item of Object.values(peticonFiles)) {
    if (!isPlain(item)) continue;
    if (String(item.kind || "") === "poster") {
      if (typeof item.rel === "string" && item.rel) posterRels.add(item.rel);
      continue;
    }
    addKnown(item.rel);
  }
  for (const rel of Object.values(peticonIndex)) addKnown(rel);


  // Flash 原生图标索引：只认 manifest.flash_native.files 这一段（t15 产物）。
  // 键是 `job/<帧标签去掉 j>.png` / `attr/<神属性名>.png`；条目自带 kind/name/frame，据此建三张表：
  //   attrById[属性编号] / attrByName[属性名] / jobByName[职业名] / jobByFrame[官方职业帧号]。
  const flashRaw = isPlain(data[ICON_SOURCE_KEY]) ? data[ICON_SOURCE_KEY] : {};
  const flashFiles = isPlain(flashRaw.files) ? flashRaw.files : {};
  const flashNative = { available: false, files: flashFiles,
    attrById: {}, attrByName: {}, jobByName: {}, jobByFrame: {} };
  for (const [rel, item] of Object.entries(flashFiles)) {
    if (!isPlain(item) || isBlockedIconRel(rel) || isH5Name(rel)) continue;
    const kind = String(item.kind || "");
    const name = item.name ? String(item.name) : "";
    const frame = Number.isFinite(Number(item.frame)) ? Number(item.frame) : null;
    const entry = { rel, name, kind, frame,
      width: Number.isFinite(Number(item.width)) ? Number(item.width) : null,
      height: Number.isFinite(Number(item.height)) ? Number(item.height) : null };
    addKnown(rel);
    flashNative.available = true;
    if (kind === "attr") {
      if (frame !== null) flashNative.attrById[frame] = entry;
      if (name) flashNative.attrByName[name] = entry;
    } else if (kind === "job") {
      if (name) flashNative.jobByName[name] = entry;
      if (frame !== null) flashNative.jobByFrame[frame] = entry;
    }
  }

  const source = isPlain(peticon.source) ? peticon.source : {};
  const whitelist = Array.isArray(source.faceid_whitelist) && source.faceid_whitelist.length
    ? source.faceid_whitelist.map(Number).filter(Number.isFinite)
    : FACEID_WHITELIST.slice();
  const available = known.size > 0;
  return {
    available, root: endsWithSlash(root) ? root : root + "/",
    reason: available ? null : "manifest 里没有任何资源条目",
    files, maps, known, peticon, peticonIndex, peticonFiles, peticonByRel, peticonByRace,
    peticonSuperseded, posterRels,
    whitelist, flashNative,
    generatedAt: data.generated_at || null,
  };
}

/** 相对路径是否在 manifest 里登记过（登记过才返回它，否则 null → 调用方降级）。 */
export function relInManifest(manifest, rel) {
  const m = manifest || EMPTY;
  if (!m.available || typeof rel !== "string" || !rel) return null;
  if (isBlockedIconRel(rel)) return null;          // 旧 common/icon / petmark 一律拒绝
  return m.known.has(rel) ? rel : null;
}

/** 相对路径 → 可直接放进 `src` 的 URL（root 来自 manifest 所在目录）。 */
export function assetUrl(manifest, rel) {
  const m = manifest || EMPTY;
  if (!rel) return null;
  return (m.root || ASSET_ROOT) + rel;
}

// ---------------------------------------------------------------- 属性图标（Flash 原生）

/** 取 flash_native 索引（没有就返回空表，调用方一律降级）。 */
function flashIndex(manifest) {
  const m = manifest || EMPTY;
  const idx = m.flashNative;
  if (idx && idx.attrById) return idx;
  return { available: false, files: {}, attrById: {}, attrByName: {}, jobByName: {}, jobByFrame: {} };
}

/** 图标条目 → 相对路径（再兜一层来源白名单：只认 flash_native 段登记过的路径）。 */
function entryRel(manifest, entry) {
  const m = manifest || EMPTY;
  if (!entry || !entry.rel) return null;
  if (isBlockedIconRel(entry.rel) || isH5Name(entry.rel)) return null;
  const idx = flashIndex(m);
  return Object.prototype.hasOwnProperty.call(idx.files || {}, entry.rel) ? entry.rel : null;
}

/**
 * 属性编号（图鉴 `attributes`）→ Flash 原生图标相对路径。
 *
 * 只认 `manifest.flash_native.files` 里 `kind: "attr"` 的条目（帧 21–28 = 神草…神幻）。
 * 1–20（老时代属性）Flash 面板本来就不画图标 → null（前端退回中文属性名）。
 * 旧 `attr/attr_<数字>.png`（common/icon H5 美术）**永远拿不到**，即使 manifest 里还残留。
 */
export function attrIconRel(manifest, elementId) {
  const m = manifest || EMPTY;
  const n = Number(elementId);
  if (!Number.isInteger(n) || n < 1 || n > ATTR_COUNT) return null;
  const idx = flashIndex(m);
  const byId = idx.attrById[n] || null;
  if (byId) return entryRel(m, byId);
  const name = ATTR_NAMES[n];
  return name && idx.attrByName[name] ? entryRel(m, idx.attrByName[name]) : null;
}

/** 属性编号 → 中文属性名（官方口径；不认识返回 null）。 */
export function attrNameOf(manifest, elementId) {
  const n = Number(elementId);
  if (!Number.isInteger(n)) return null;
  const idx = flashIndex(manifest);
  const hit = idx.attrById[n] || null;
  if (hit && hit.name) return hit.name;
  return ATTR_NAMES[n] || null;
}

// ---------------------------------------------------------------- 职业图标（Flash 原生）

// 基础职业的图标帧（编号个位 1–4 折帧后落在 21–24）。只用于把「基础」排在特殊之后，
// 不影响取图；取图一律按官方编号。
const BASE_JOB_FRAMES = new Set([21, 22, 23, 24]);
// 官方显示名与 Flash 帧标签的少量差异（帧标签不带「神」前缀/用旧名）：**只用于把图标归到基础或特殊**，
// 不用来找图（找图只认编号）。
const JOB_NAME_SAME = {
  通灵师: ["通灵师", "神通灵师"], 神通灵师: ["通灵师", "神通灵师"],
  元素师: ["元素师", "五行师"], 五行师: ["元素师", "五行师"],
};
const sameJobName = (a, b) => !!a && !!b
  && (a === b || (JOB_NAME_SAME[a] || [a]).includes(b) || (JOB_NAME_SAME[b] || [b]).includes(a));

/**
 * 单位元信息 → **全部**职业图标条目（属性图标由 `attrIcon` 单独出，见调用方）。
 *
 * 取图一律按**官方 `JobTypeConfigXML` 编号**（`meta.job_codes`）折帧查 `jobtype_res1`（字符 279）帧，
 * 显示规则按官方布阵格（t14 报告 §1，`JobUnit` + `JobIcon.initIcon`）：
 * 1. **主职业**：官方 `pddi.jobs`（`job` 写法 `"42,28-23"` 的逗号分组）在帧标签里找**段数相等、顺序无关**
 *    的帧。两段时就是官方双职**组合帧**（如 `j幻元师_通灵师`）——组合帧是主剪，不是两个单职拼起来；
 * 2. **基础职业**：`job` 短横线后半段（`secondaryJob`），在「分离」偏好下是**另一枚独立图标**；
 *    主人的官方截图就是分离模式（属性 + 主职业 + 基础职业三枚），本站按它显示；
 * 3. 纯短横写法（`"29-24"`）官方 `jobs` 只有一个职业（29），短横后半段**只**是基础职业；
 * 4. 同一帧/同一编号只出一次（物魔两版共用一帧）；没有官方帧的编号返回 `rel:null` 文字条目，
 *    绝不拿别的职业图标顶；组合帧缺失时退回成分各一枚（不会伪造组合）。
 *
 * 返回 `[{rel|null, kind: "special"|"base", frame, code, name, composite?}]`，特殊（含组合）在前、基础在后。
 */
export function jobIconList(manifest, meta) {
  const m = manifest || EMPTY;
  const idx = flashIndex(m);
  const info = meta || {};
  const codes = (Array.isArray(info.job_codes) ? info.job_codes : [])
    .map(Number).filter((n) => Number.isInteger(n) && n > 0);
  const baseName = info.base ? String(info.base) : "";
  const specialNames = new Map((Array.isArray(info.special) ? info.special : [])
    .filter((item) => item && item.code !== undefined && item.code !== null)
    .map((item) => [Number(item.code), item.name ? String(item.name) : ""]));
  const specials = [];
  const bases = [];
  const seenFrame = new Set();
  const seenCode = new Set();
  for (const code of codes) {
    if (seenCode.has(code)) continue;
    seenCode.add(code);
    const frame = jobFrameOfCode(code);
    const entry = frame === null ? null : idx.jobByFrame[frame] || null;
    const name = (entry && entry.name) || specialNames.get(code) || "";
    const isBase = !!baseName && (sameJobName(name, baseName)
      || (!!entry && BASE_JOB_FRAMES.has(frame) && sameJobName(entry.name, baseName)));
    if (entry) {
      if (seenFrame.has(frame)) continue;          // 物魔两版/重复编号共用同一帧：只出一枚
      seenFrame.add(frame);
      const item = { rel: entry.rel, kind: isBase ? "base" : "special", frame, code, name: entry.name || name };
      (isBase ? bases : specials).push(item);
    } else if (name) {
      (isBase ? bases : specials).push({ rel: null, kind: isBase ? "base" : "special",
        frame: null, code, name });
    } else {
      specials.push({ rel: null, kind: "special", frame: null, code, name: "职业 " + code });
    }
  }
  // 官方双职写法（逗号分组，例如 42,28）：主剪是**组合帧**，按两段帧标签匹配（顺序无关）。
  const dualGroups = Array.isArray(info.dual) ? info.dual.filter(Boolean) : [];
  if (dualGroups.length && specials.length === 2) {
    const comp = compositeJobEntry(idx, specials.map((item) => item.name));
    if (comp) {
      specials.splice(0, 2, {
        rel: comp.rel, kind: "special", frame: comp.frame, code: specials[0].code,
        name: comp.name, composite: true,
      });
    }
  }
  // 特殊（含组合）在前、基础在后（与 Flash 面板一致：属性 → 主职业 → 基础职业）
  return specials.concat(bases);
}

/** 在 manifest 的 job 帧里找「两段帧标签、顺序无关」的组合帧；找不到返回 null。 */
function compositeJobEntry(idx, names) {
  const want = (names || []).map((name) => String(name || "")).filter(Boolean);
  if (want.length !== 2) return null;
  for (const entry of Object.values(idx.jobByFrame || {})) {
    if (!entry || entry.kind !== "job") continue;
    const parts = String(entry.name || "").split("_").filter(Boolean);
    if (parts.length !== 2) continue;
    const left = want.findIndex((name) => sameJobName(parts[0], name));
    if (left < 0) continue;
    const right = want.findIndex((name, index) => index !== left && sameJobName(parts[1], name));
    if (right >= 0) return entry;
  }
  return null;
}

/** 第一个可用的职业图标（兼容只画一枚图标的老调用方，例如战报重放棋盘）；没有返回 null。 */
export function jobIconFor(manifest, meta) {
  const hit = jobIconList(manifest, meta).find((item) => item.rel);
  return hit ? { rel: hit.rel, kind: hit.kind, name: hit.name } : null;
}

/** 职业图标相对路径（`jobIconFor` 的薄封装，自检直接用）。 */
export function jobIconRel(manifest, meta) {
  const hit = jobIconFor(manifest, meta);
  return hit ? hit.rel : null;
}

/** 图片名里带「h5」的一律不引用（主人口径：名称含 H5 的美术即使用 Flash 包发布也不用）。 */
export function isH5Name(name) {
  return /h5/i.test(String(name || ""));
}

// ---------------------------------------------------------------- 精灵头像

/** faceId → 头像资源编号（≥10000 且不在官方 20 项白名单里时取模）。非法输入返回 null。 */
export function faceIconId(faceId, whitelist) {
  const n = Number(faceId);
  if (!Number.isFinite(n) || n <= 0 || !Number.isInteger(n)) return null;
  if (n >= FACEID_SPECIAL_FLAG) {
    const list = Array.isArray(whitelist) ? whitelist : FACEID_WHITELIST;
    if (list.some((id) => Number(id) === n)) return n;
    const rest = n % FACEID_SPECIAL_FLAG;
    return rest > 0 ? rest : n;
  }
  return n;
}

/**
 * raceId → 头像相对路径（manifest.peticon.index 只登记 t2 导出成功的透明头像）。
 *
 * 三种官方关系依次生效，每一步都要过 `isVerifiedAvatarRel` 的四道闸：
 * 1. `peticon.superseded`：官方 faceId 规则改写过这张脸（例如 6528 改用 7405 的图），
 *    旧清单仍把 raceId 指回旧图时按新图；
 * 2. `peticon.index[raceId]`：t2 已经登记好的别名（皮肤/形态各自一个键）；
 * 3. `peticon.files[].race_ids` / `races[]`：同一张图被多个 raceId 共用时的别名表。
 * 海报路径即使残留也返回 null。
 */
export function avatarRel(manifest, raceId) {
  const m = manifest || EMPTY;
  return relForRace(m, raceId);
}

function relForRace(m, raceId) {
  if (raceId === null || raceId === undefined || raceId === "") return null;
  const key = String(raceId);
  const superseded = (m.peticonSuperseded || {})[key];
  if (superseded && isVerifiedAvatarRel(m, superseded.new_rel)) return superseded.new_rel;
  const fromIndex = (m.peticonIndex || {})[key];
  if (isVerifiedAvatarRel(m, fromIndex)) return fromIndex;
  const alias = (m.peticonByRace || {})[key];
  return isVerifiedAvatarRel(m, alias) ? alias : null;
}

/** faceId → 头像相对路径（战报单位带 faceId 时用；先按官方规则换算资源编号再查表）。 */
export function avatarRelForFace(manifest, faceId) {
  const m = manifest || EMPTY;
  const iconId = faceIconId(faceId, m.whitelist);
  if (!iconId) return null;
  const item = m.peticonFiles[String(iconId)];
  const rel = (isPlain(item) && typeof item.rel === "string" && item.rel) || null;
  if (isVerifiedAvatarRel(m, rel)) return rel;
  // 皮肤/形态的 faceId 就是它自己的 raceId（t2：改写过 show_face_id 的才有另一张图），
  // files 里没有这个键时按别名关系（index / files.race_ids）再查一次
  return relForRace(m, iconId) || relForRace(m, faceId);
}

/**
 * 一次查全头像：`{rel, kind: "icon", width, height}` 或 null。
 * `opts` 可给 `faceId`（优先，按官方 faceId 规则换算）与 `raceId`（`peticon.index` 的键）。
 *
 * 只返回 t2 验证过的透明头像 PNG；**海报永远不返回**，也不会退化成海报：
 * faceId 指向海报时按 raceId 再查一次真头像，仍然没有就是 null（调用方走文字占位）。
 */
export function avatarInfo(manifest, opts) {
  const m = manifest || EMPTY;
  const o = opts || {};
  const race = o.raceId !== undefined && o.raceId !== null ? o.raceId : o.race;
  let rel = null, item = null;
  if (o.faceId !== undefined && o.faceId !== null) {
    const iconId = faceIconId(o.faceId, m.whitelist);
    item = iconId ? m.peticonFiles[String(iconId)] : null;
    const candidate = isPlain(item) && typeof item.rel === "string" ? item.rel : null;
    if (isVerifiedAvatarRel(m, candidate)) rel = candidate;
    else if (iconId) {
      // 皮肤/形态的 faceId 就是它自己的 raceId：files 缺这个键时走别名关系，仍拿不到再降级
      const alias = relForRace(m, iconId) || relForRace(m, o.faceId);
      if (alias) { rel = alias; item = (m.peticonByRel && m.peticonByRel[alias]) || item; }
    }
  }
  if (!rel && race !== null && race !== undefined && race !== "") {
    const candidate = relForRace(m, race);
    if (candidate) {
      rel = candidate;
      item = (m.peticonByRel && m.peticonByRel[candidate]) || item;
    }
  }
  if (!rel) return null;
  return {
    rel, kind: "icon",
    width: isPlain(item) && Number.isFinite(Number(item.width)) ? Number(item.width) : null,
    height: isPlain(item) && Number.isFinite(Number(item.height)) ? Number(item.height) : null,
  };
}

/** manifest 里可用于头像的 raceId 条目数（海报不计入；给状态文案与自检用）。 */
export function avatarCount(manifest) {
  const m = manifest || EMPTY;
  return Object.values(m.peticonIndex || {}).filter((rel) => isVerifiedAvatarRel(m, rel)).length;
}

/** 属性编号 → 兜底圆圈色（纯装饰）。 */
export function elementColor(elementId) {
  const key = String(elementId === null || elementId === undefined ? "" : elementId);
  return ELEMENT_COLORS[key] || AVATAR_FALLBACK_COLOR;
}

// ---------------------------------------------------------------- 当前 manifest（浏览器进程内单例）

let current = EMPTY;

export function getManifest() {
  return current;
}

export function setManifest(manifest) {
  current = manifest || EMPTY;
  return current;
}

/**
 * 读本机 manifest（浏览器用）。失败**不抛错**：返回 `available:false` 的空 manifest，
 * 全站自动走 CSS 兜底（设计 §7.2「页面顶部不出现报错」）。
 * 重复调用只读一次（模块内缓存）；`opts.reload` 可强制重读。
 */
let loaded = null;
export async function loadManifest(opts) {
  const o = opts || {};
  const url = o.url || MANIFEST_URL;
  if (loaded && !o.reload) return loaded;
  const root = String(url).replace(/[^/]*$/, "");
  let next;
  try {
    if (typeof fetch !== "function") throw new Error("当前环境没有 fetch");
    const res = await fetch(url, { cache: "no-cache" });
    if (!res.ok) throw new Error("HTTP " + res.status);
    next = parseManifest(await res.text(), { root });
  } catch (err) {
    next = unavailableManifest(root, "读不到 " + url + "（" + ((err && err.message) || err) + "）");
  }
  current = next;
  loaded = next;
  applyBodyState(next);
  return next;
}

/** 把资源可用状态挂到 `<body>` 上：CSS 据此决定用官方 PNG 还是纯 CSS 自绘。 */
export function applyBodyState(manifest) {
  if (typeof document === "undefined" || !document || !document.body) return;
  const on = !!(manifest && manifest.available);
  const list = document.body.classList;
  if (!list) return;
  if (list.toggle) {
    list.toggle("assets-on", on);
    list.toggle("assets-off", !on);
  } else {
    const cls = String(document.body.className || "").split(/\s+/).filter((c) => c && c !== "assets-on" && c !== "assets-off");
    cls.push(on ? "assets-on" : "assets-off");
    document.body.className = cls.join(" ");
  }
}

/**
 * 「清单已重新加载」的全局事件名：头像补齐完成后 `reloadManifest()` 派发一次，
 * 布阵九宫格 / 精灵库 / 首页阵容卡监听它就地重绘（**不刷新页面**）。
 */
export const MANIFEST_EVENT = "aoqi:manifest-reload";

/**
 * 监听清单重新加载；返回退订函数。
 *
 * 环境没有 `window.addEventListener`（Node 自检的最小 DOM 桩）时返回空函数，调用方无需判空。
 */
export function onManifestReload(fn) {
  if (typeof window === "undefined" || !window || typeof window.addEventListener !== "function") {
    return () => {};
  }
  window.addEventListener(MANIFEST_EVENT, fn);
  return () => {
    if (typeof window.removeEventListener === "function") window.removeEventListener(MANIFEST_EVENT, fn);
  };
}

/**
 * 重读 manifest 并派发 `MANIFEST_EVENT`（后端所有响应都带 `Cache-Control: no-store`，一定拿到新字节）。
 *
 * 返回 `{manifest, added, removed, index}`：`added`/`removed` 是新增/消失的 **raceId 字符串数组**
 * （本次补齐实测会多出 23 个：`7666`…`7688`），`index` 是可用头像条数。
 * 读不到清单也不抛错（`loadManifest` 会给出 `available:false` 的空清单），页面「下次开页面照常」。
 */
export async function reloadManifest(opts) {
  const before = (current && current.peticonIndex) || {};
  const next = await loadManifest(Object.assign({ reload: true }, opts || {}));
  applyBodyState(next);
  const after = (next && next.peticonIndex) || {};
  const added = Object.keys(after).filter((key) => !(key in before));
  const removed = Object.keys(before).filter((key) => !(key in after));
  const detail = { manifest: next, added, removed, index: avatarCount(next) };
  if (typeof window !== "undefined" && window && typeof window.dispatchEvent === "function"
      && typeof CustomEvent === "function") {
    window.dispatchEvent(new CustomEvent(MANIFEST_EVENT, { detail }));
  }
  return detail;
}

// ---------------------------------------------------------------- DOM 层（浏览器）

function iconNode(rel, opts) {
  const o = opts || {};
  const size = o.size || 16;
  const img = el("img", {
    class: "asset-icon " + (o.className || ""),
    src: assetUrl(current, rel),
    alt: o.alt || "",
    title: o.title || o.alt || "",
    loading: "lazy", decoding: "async", width: size, height: size,
  });
  // 清单登记过、文件却被删/坏掉时也不能出现破图：换成同样的文字占位。
  img.addEventListener("error", () => {
    const fallback = textIcon(o);
    if (fallback && img.parentNode && img.parentNode.replaceChild) img.parentNode.replaceChild(fallback, img);
  });
  return img;
}

function textIcon(o) {
  const label = o.text || (o.alt ? o.alt.slice(0, 1) : "");
  if (!label) return null;
  return el("span", {
    class: "asset-icon asset-fallback " + (o.className || ""),
    title: o.title || o.alt || label,
    "aria-label": o.alt || label,
  }, label);
}

/**
 * 属性图标：图鉴属性编号（1–28，Flash 面板只画 21–28 这八个神属性）。
 *
 * 有 Flash 原生帧（`manifest.flash_native` 的 attr 条目）就用官方 PNG；没有就退回中文文字徽标
 * （`神暗` → 「暗」，带完整 `title` 与 `aria-label`）。完全没有中文属性名时不装饰。
 * `elementName` 只用于文字与提示，取图按编号。
 */
export function attrIcon(elementId, elementName, opts) {
  const o = opts || {};
  const n = Number(elementId);
  const name = elementName ? String(elementName) : attrNameOf(current, n) || "";
  // 没有中文属性名（老时代编号 1–20 前端没有官方名称表）→ 不装饰：
  // 宁可留空让「属性：未知」的文本说话，也不要画一个「4」这种看不懂的数字徽标。
  if (!name) return null;
  const rel = attrIconRel(current, n);
  const title = o.title || ("属性：" + name);
  const extraClass = o.className ? " " + o.className : "";
  if (rel) return iconNode(rel, { size: o.size || 16, className: "asset-attr" + extraClass,
    alt: title, title, text: name.slice(-1) || "属" });
  return textIcon({ className: "asset-attr" + extraClass, alt: title,
    title: o.title ? o.title : (title + "（没有对应的 Flash 原生图标，文字降级）"), text: name.slice(-1) || "属" });
}

/**
 * 职业图标（**全部**：特殊职业逐个 + 基础职业，按官方编号取帧）。
 *
 * 与 `jobIconList` 同一份映射：有原生帧就出官方 PNG；没有帧的编号出**文字徽标**
 * （`职业 N` / 官方显示名首字，带完整 title 与 aria-label），绝不拿基础或其他职业的图标顶。
 * 属性图标不在这里，由调用方用 `attrIcon` 单独出（属性 → 特殊 → 基础，与 Flash 面板同序）。
 */
export function jobIcons(meta, opts) {
  const o = opts || {};
  const size = o.size || 16;
  const nodes = jobIconList(current, meta).map((item) => {
    const label = item.name || ("职业 " + item.code);
    const suffix = item.kind === "base" ? "（基础职业）" : "";
    const title = "职业：" + label + suffix;
    if (item.rel) {
      return iconNode(item.rel, { size, className: "asset-job", alt: title, title, text: label.slice(0, 1) });
    }
    return textIcon({ className: "asset-job asset-job-unknown", alt: title,
      title: title + "（没有对应的 Flash 原生图标，文字降级）", text: label.slice(0, 2) });
  });
  return nodes.filter(Boolean);
}

/**
 * 单枚职业图标（兼容只画一枚的老调用方，例如战报重放棋盘：取 `jobIcons` 的第一枚）。
 *
 * 没有可用帧但知道中文职业名时退回职业名首字徽标；连名字都不知道时不装饰，文本行照常写「未知」。
 */
export function jobIcon(meta, opts) {
  const list = jobIcons(meta, opts);
  if (list.length) return list[0];
  const fallbackName = jobDisplayName(meta || {});
  if (!fallbackName) return null;                   // 职业未知：文本行写「未知」，不加装饰
  const title = "职业：" + fallbackName;
  return textIcon({ className: "asset-job", alt: title,
    title: title + "（没有对应的 Flash 原生图标，文字降级）", text: fallbackName.slice(0, 1) });
}

/** 元信息里能拿到的中文职业名（双职组名 → 特殊职业名 → 基础职业名），没有返回 ""。 */
export function jobDisplayName(meta) {
  const info = meta || {};
  for (const group of (Array.isArray(info.dual) ? info.dual : [])) {
    if (DUAL_LABEL_OF_GROUP[group]) return String(group);
  }
  for (const item of (Array.isArray(info.special) ? info.special : [])) {
    if (item && item.name) return String(item.name);
  }
  return info.base ? String(info.base) : "";
}

/** 头像显示的短名：去掉开头的时代前缀（`[灵初]` / `[神运]` 等），只用于首字占位。 */
export function avatarInitial(name, raceId) {
  const text = shortName(String(name || "")).replace(/^\[[^\]]*\]\s*/, "").trim();
  if (text) return text.slice(0, 1);
  const race = raceId === undefined || raceId === null ? "" : String(raceId);
  return race ? race.slice(-1) : "?";
}

function fallbackAvatar(opts, cls, fullName, elementId) {
  return el("span", {
    class: cls + " is-fallback",
    style: "background-color:" + elementColor(elementId),
    title: fullName + "（没有官方头像，用属性色 + 名字首字占位）",
    "aria-label": "头像：" + fullName,
  }, avatarInitial(fullName, opts && opts.raceId !== undefined ? opts.raceId : opts && opts.race));
}

/**
 * 精灵头像：`faceId`（战报单位）优先，其次 `raceId`（manifest.peticon.index 按 raceId 登记）。
 *
 * 只画 t2 导出的**透明头像 PNG**（`kind=icon`）：按原比例 `contain` 放进官方头像框，
 * **不裁头部**，四周留白由透明通道解决。旧 `_L` 立绘海报（JPEG）不是头像，
 * 即使 manifest / 缓存里还残留也不显示，直接走文字占位。
 *
 * 降级一律「属性色圆底 + 名字首字 + title 完整名 + aria-label」，沿用现状「无头像」口径：
 * 官方没发图的精灵、旧时代单位、manifest 缺失、图片 404 都走这条路，
 * **绝不为了凑图改用别的来源**。
 */
export function avatar(opts) {
  const o = opts || {};
  const race = o.raceId !== undefined && o.raceId !== null ? o.raceId : o.race;
  const name = o.name ? shortName(String(o.name)) : "";
  const size = o.size === "small" ? " small" : (o.size === "large" ? " large" : "");
  const cls = "asset-avatar" + size + (o.className ? " " + o.className : "");
  const fullName = name || (race !== undefined && race !== null ? String(race) : "未知单位");
  const info = avatarInfo(current, { raceId: o.raceId, race: o.race, faceId: o.faceId });
  if (!info) return fallbackAvatar(o, cls, fullName, o.elementId);
  const wrapper = el("span", { class: cls + " has-image is-icon", title: fullName });
  const img = iconNode(info.rel, { size: o.size === "large" ? 48 : (o.size === "small" ? 28 : 36),
    className: "asset-avatar-img", alt: "头像：" + fullName, title: fullName,
    text: avatarInitial(fullName, race) });
  // 清单登记过、文件却被删/坏掉时整块换成文字占位（不留半张破图、也不留「有图」的框）
  img.addEventListener("error", () => {
    const fallback = fallbackAvatar(o, cls, fullName, o.elementId);
    if (wrapper.parentNode && wrapper.parentNode.replaceChild) wrapper.parentNode.replaceChild(fallback, wrapper);
  });
  wrapper.append(img);
  return wrapper;
}

/** 头像底框（官方 `椭圆-606` / `img_icon_bg_1`）：纯装饰，资源不可用时 CSS 兜底，不产出节点。 */
export function avatarFrame(kind, opts) {
  const o = opts || {};
  // petmark（品质/形态角标、头像底框）与 common/icon 同源，无法证明是 Flash 原生美术 → t15 已停用，
  // 这里只保留 ui/v3 的官方头像框（已单独验收过的那批）。petmark 分支留着只为显式返回 null。
  const rel = kind === "petmark" ? null : relInManifest(current, "ui/v3/椭圆-606.png");
  if (!rel) return null;
  return el("img", { class: "asset-frame " + (o.className || ""), src: assetUrl(current, rel),
    alt: "", "aria-hidden": "true", loading: "lazy", decoding: "async" });
}

/** 图标来源一行说明（诊断用；页面正文不显示报错）。 */
export function iconSourceText(manifest) {
  const idx = flashIndex(manifest || current);
  if (!idx.available) return "职业/属性图标未就绪（manifest 里没有 flash_native 段，图标位退回中文文字）";
  return "职业/属性图标：Flash 原生 " + Object.keys(idx.files).length + " 张（jobtype_res / racetype_res 帧）";
}

/** 资源状态一行说明（给「更新数据」页这类诊断位置用；页面正文不显示报错）。 */
export function statusText(manifest) {
  const m = manifest || current;
  if (!m.available) return "官方静态资源不可用：" + (m.reason || "原因未知") + "（界面按 CSS + 文字降级）";
  const count = m.known.size;
  const avatars = avatarCount(m);           // 只数 t2 透明头像；残留海报不冒充头像数量
  return "官方静态资源 " + count + " 个（精灵头像 " + avatars + " 只）；" + iconSourceText(m)
    + (m.generatedAt ? "；清单生成于 " + m.generatedAt : "");
}

