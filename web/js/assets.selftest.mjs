#!/usr/bin/env node
// 官方静态资源运行时层（web/js/assets.js）的自检：manifest 解析、属性/职业页号映射、
// faceId 规则、以及 manifest 缺失 / 文件 404 / 未知编号时的降级判定。
// 全部是**纯函数 + 最小 DOM stub**，不联网、不读 output/、不碰真实资源文件：
//   node web/js/assets.selftest.mjs      退出码 0 = 全部通过
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

// ---------------------------------------------------------------- 最小 DOM stub
// 只实现 assets.js 用到的那一小撮 API：createElement / append / replaceChild / addEventListener /
// classList / setAttribute。故意不做选择器引擎——自检只断言节点本身。
class StubNode {}
class StubElement extends StubNode {
  constructor(tag) {
    super();
    this.tagName = String(tag).toUpperCase();
    this.childNodes = [];
    this.parentNode = null;
    this.className = "";
    this.style = { cssText: "" };
    this._attributes = {};
    this._listeners = {};
  }
  get classList() {
    const own = () => String(this.className || "").split(/\s+/).filter(Boolean);
    const set = (list) => { this.className = list.join(" "); };
    return {
      contains: (c) => own().includes(c),
      add: (c) => { const l = own(); if (!l.includes(c)) { l.push(c); set(l); } },
      remove: (c) => set(own().filter((x) => x !== c)),
      toggle: (c, force) => {
        const l = own();
        const has = l.includes(c);
        const on = force === undefined ? !has : !!force;   // 与 DOMTokenList.toggle 的第二个参数一致
        if (on && !has) { l.push(c); set(l); }
        if (!on && has) set(l.filter((x) => x !== c));
      },
    };
  }
  get textContent() { return this.childNodes.map((c) => (c instanceof StubNode ? c.textContent : String(c))).join(""); }
  set textContent(v) { this.replaceChildren(String(v)); }
  append(...children) {
    for (const child of children) {
      const node = child instanceof StubNode ? child : String(child);
      if (node instanceof StubNode) node.parentNode = this;
      this.childNodes.push(node);
    }
  }
  replaceChildren(...children) {
    for (const child of this.childNodes) if (child instanceof StubNode) child.parentNode = null;
    this.childNodes = [];
    this.append(...children);
  }
  replaceChild(next, old) {
    const i = this.childNodes.indexOf(old);
    if (i < 0) throw new Error("replaceChild：找不到要替换的节点");
    if (old instanceof StubNode) old.parentNode = null;
    if (next instanceof StubNode) next.parentNode = this;
    this.childNodes[i] = next;
    return old;
  }
  addEventListener(type, handler) { (this._listeners[type] = this._listeners[type] || []).push(handler); }
  dispatch(type) { for (const h of (this._listeners[type] || []).slice()) h({ type }); }
  setAttribute(key, value) {
    this._attributes[key] = String(value);
    if (key === "class") this.className = String(value);
  }
  getAttribute(key) { return key in this._attributes ? this._attributes[key] : null; }
}

globalThis.Node = StubNode;
globalThis.document = {
  body: new StubElement("body"),
  createElement: (tag) => new StubElement(tag),
};
// assets.js 的 loadManifest 只用 fetch；自检不联网，这里给一个必定失败的 fetch 供「读不到就降级」用。
globalThis.fetch = () => Promise.reject(new Error("自检不联网"));

const load = (name) => import(pathToFileURL(path.join(here, name)).href);
const A = await load("assets.js");

// ---------------------------------------------------------------- 断言脚手架
const results = [];
const check = (name, ok, extra) => results.push({ name, ok: !!ok, why: ok ? "" : String(extra === undefined ? "" : extra) });
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual) + " 期望 " + JSON.stringify(expected));

// ---------------------------------------------------------------- 夹具 manifest
// 结构照 tools/fetch_flash_avatars.py（t2 真实产物：`peticon.files` 键是 iconId、`index` 键是 raceId，
// 条目 `kind=icon` + `.png` + sha256；海报单独在 `peticon.posters`）与 tools/fetch_official_ui.py。
const SHA = "0123456789abcdef".repeat(4);              // 64 位十六进制，t2 每个头像都写 sha256
const ICON = (rel, raceId, extra) => Object.assign({ rel, kind: "icon", sha256: SHA,
  width: 60, height: 60, race_id: raceId }, extra || {});
const POSTER = { rel: "peticon/5220.jpg", kind: "poster", sha256: SHA, width: 239, height: 231, race_id: 5220 };
const MANIFEST = {
  schema: 1,
  generated_at: "2026-10-28T17:54:00+08:00",
  // 旧 common/icon 的残留条目（真实 manifest 里 t15 已清空，这里**故意留着**，
  // 用来证明前端即便面对「残留登记」也绝不会取图：不是靠 manifest 干净才碰巧正确）
  files: {
    "attr/attr_22.png": { sha256: "a" }, "attr/attr_24.png": { sha256: "b" },
    "job/job_7.png": { sha256: "c" }, "job/job_21.png": { sha256: "d" },
    "job/job_42.png": { sha256: "e" }, "job/幻元通灵H5.png": { sha256: "h5" },
    "petmark/img_icon_bg_1.png": { sha256: "h" },
    "ui/v3/椭圆-606.png": { sha256: "i" }, "ui/v3/阵型暗框.png": { sha256: "j" },
    // 故意把旧海报也塞进顶层 files：证明「残留登记」不会让它变成可取的头像
    "peticon/5220.jpg": { sha256: "poster" },
  },
  maps: {
    attr: { attr_22: "attr/attr_22.png", attr_24: "attr/attr_24.png" },
    attr_pages: { "22": "attr_22", "24": "attr_24" },
    job: { job_7: "job/job_7.png", job_21: "job/job_21.png", job_42: "job/job_42.png",
      幻元通灵H5: "job/幻元通灵H5.png" },
    job_pages: { "7": "job_7", "21": "job_21", "42": "job_42", "48": "幻元通灵H5" },
    petmark: { img_icon_bg_1: "petmark/img_icon_bg_1.png" },
    ui: { "椭圆-606": "ui/v3/椭圆-606.png" },
  },
  // t15 的新来源：interact/petattribute_res 的 jobtype_res / racetype_res 逐帧导出
  flash_native: {
    schema: "aoqi/flash-native-icons/1",
    status: "exported",
    plan_count: 6,
    files: {
      "job/利爪.png": { kind: "job", name: "利爪", frame: 1, width: 29, height: 33 },
      "job/神速.png": { kind: "job", name: "神速", frame: 21, width: 39, height: 39 },
      "job/超级英雄_元素师.png": { kind: "job", name: "超级英雄_元素师", frame: 42, width: 47, height: 44 },
      "job/天觉者.png": { kind: "job", name: "天觉者", frame: 45, width: 46, height: 45 },
      // 官方数据里 28/38 的显示名是「神通灵师」，Flash 帧标签是「通灵师」：名字命中不了要按编号折帧
      "job/通灵师.png": { kind: "job", name: "通灵师", frame: 28, width: 40, height: 40 },
      "job/神盾.png": { kind: "job", name: "神盾", frame: 24, width: 40, height: 40 },
      // t8：特殊职业各一枚（按编号取帧，不再用双职组合帧代替成分）
      "job/赋能师.png": { kind: "job", name: "赋能师", frame: 17, width: 40, height: 40 },
      "job/元素师.png": { kind: "job", name: "元素师", frame: 19, width: 40, height: 40 },
      "job/神平衡.png": { kind: "job", name: "神平衡", frame: 23, width: 40, height: 40 },
      "job/神召唤师.png": { kind: "job", name: "神召唤师", frame: 26, width: 40, height: 40 },
      "job/超级英雄.png": { kind: "job", name: "超级英雄", frame: 29, width: 40, height: 40 },
      "job/幻元师.png": { kind: "job", name: "幻元师", frame: 47, width: 40, height: 40 },
      // t15：官方双职写法的组合帧（官方主剪会用它；本站按主人 t8 要求拆成分，见 3b 节）
      "job/幻元师_通灵师.png": { kind: "job", name: "幻元师_通灵师", frame: 48, width: 44, height: 45 },
      "job/神攻.png": { kind: "job", name: "神攻", frame: 22, width: 38, height: 38 },
      "attr/神无极.png": { kind: "attr", name: "神无极", frame: 27, width: 37, height: 37 },
      "attr/神草.png": { kind: "attr", name: "神草", frame: 21, width: 36, height: 36 },
      "attr/神水.png": { kind: "attr", name: "神水", frame: 22, width: 36, height: 36 },
    },
  },
  missing: [],
  peticon: {
    source: { faceid_rule: "…", faceid_whitelist: [101414, 111691] },
    // 真实 t2 产物：透明头像 PNG（kind=icon + sha256）
    files: {
      "7523": ICON("peticon/7523.png", 7523),
      "101414": ICON("peticon/101414.png", 101414),
      // 灵初皮肤、灵初本体、神运本体各一只，覆盖「皮肤/形态按 raceId」与两代
      "6473": ICON("peticon/6473.png", 6473, { role: "skin", name: "万卷少年·暗黑" }),
      "7560": ICON("peticon/7560.png", 7560, { name: "[灵初]创始开初·昆吾" }),
      "6248": ICON("peticon/6248.png", 6248, { name: "[神运]怒海倾宙·兰德斯" }),
      // 旧 `_L` 立绘海报：故意留在 files 里，证明 kind=poster 永远不会被当头像
      "5220": POSTER,
    },
    index: { "7523": "peticon/7523.png", "101414": "peticon/101414.png",
      "6473": "peticon/6473.png", "7560": "peticon/7560.png", "6248": "peticon/6248.png",
      "5220": "peticon/5220.jpg" },
    // t2 把 137 张旧海报迁到独立段；前端不读这一段，更不会把它当头像
    posters: { kind: "poster", files: { "5220": POSTER },
      index: { "5220": "peticon/5220.jpg" },
      note: "peticon/<id>.jpg 是 _L 立绘位图，不是头像" },
    missing: [{ race_id: 6576, status: "missing" }],
  },
};

// t15：官方职业帧取自 jobtype_res1（字符 279 纯徽章，同名的 jobtype_res 281 帧里烘焙了占位小徽章）；
// 给夹具补上真实 manifest 里那几项来源字段，前端解析时要原样保留、不能被丢掉。
for (const entry of Object.values(MANIFEST.flash_native.files)) {
  if (entry.kind === "job") {
    entry.sprite_id = 279;
    entry.symbol = "mmo.interacthelper.jobtype_res1";
    entry.source_note = "取自 mmo.interacthelper.jobtype_res1（字符 279，纯徽章）";
  } else {
    entry.sprite_id = 62;
  }
}

// ---------------------------------------------------------------- 1. manifest 解析
const m = A.parseManifest(JSON.stringify(MANIFEST), { root: "assets/official/" });
check("合法 JSON 解析为可用", m.available === true, m.reason);
eq("root 补尾斜杠", m.root, "assets/official/");
check("ui 路径进 known", m.known.has("ui/v3/椭圆-606.png") && m.known.has("ui/v3/阵型暗框.png"));
check("flash_native 产物路径进 known",  m.known.has("job/神速.png") && m.known.has("attr/神水.png") && m.known.has("job/超级英雄_元素师.png"));
eq("flash_native 条目保留 279 来源字段（sprite_id / source_note 原样带过来）",
  [m.flashNative.files["job/元素师.png"].sprite_id,
    /279/.test(m.flashNative.files["job/元素师.png"].source_note),
    m.flashNative.files["job/元素师.png"].frame],
  [279, true, 19]);
check("旧 common/icon 路径即使残留也不进 known（attr_22/attr_24/job_7/job_21/job_42）",
  !m.known.has("attr/attr_22.png") && !m.known.has("attr/attr_24.png") && !m.known.has("job/job_7.png")
  && !m.known.has("job/job_21.png") && !m.known.has("job/job_42.png") && !m.known.has("job/幻元通灵H5.png"));
check("同源 petmark 一律不进 known", !m.known.has("petmark/img_icon_bg_1.png"));
check("头像 PNG 产物路径进 known", m.known.has("peticon/7523.png") && m.known.has("peticon/6248.png"));
check("海报（peticon/*.jpg）即使残留在顶层 files / peticon.files / index 也不进 known",
  !m.known.has("peticon/5220.jpg") && m.posterRels.has("peticon/5220.jpg"));
check("peticon.posters 独立段不参与头像登记",
  !m.known.has("peticon/5220.jpg") && A.avatarRel(m, 5220) === null);
eq("白名单以 manifest 为准", m.whitelist, [101414, 111691]);
eq("生成时间透传", m.generatedAt, "2026-10-28T17:54:00+08:00");
eq("parseManifest 也接受已解析的对象", A.parseManifest(MANIFEST, { root: "x/" }).available, true);
eq("root 没有尾斜杠时补一个", A.parseManifest(MANIFEST, { root: "assets/official" }).root, "assets/official/");

const badJson = A.parseManifest("{ 不是 JSON", { root: "assets/official/" });
check("非法 JSON → 不可用且给中文原因", badJson.available === false && /不是合法 JSON/.test(badJson.reason), badJson.reason);
check("非法 JSON 的 known 为空集合", badJson.known.size === 0);
const notObject = A.parseManifest([1, 2, 3], { root: "r/" });
check("数组不是合法 manifest", notObject.available === false, notObject.reason);
const empty = A.parseManifest({ files: {}, maps: {} }, { root: "r/" });
check("空 manifest 判不可用", empty.available === false && /没有任何资源条目/.test(empty.reason), empty.reason);
check("空 manifest 的降级查表返回 null", A.attrIconRel(empty, 22) === null && A.avatarRel(empty, 7523) === null);
const noMaps = A.parseManifest({ files: { "ui/v3/椭圆-606.png": {} } }, {});
check("缺 maps/peticon 段也不崩（ui 照旧登记）",
  noMaps.available === true && A.relInManifest(noMaps, "ui/v3/椭圆-606.png") === "ui/v3/椭圆-606.png");
const legacyOnly = A.parseManifest({ files: { "attr/attr_1.png": {} } }, {});
check("只有旧 common/icon 残留时 manifest 判为空（known 全被拒）",
  legacyOnly.available === false, String(legacyOnly.available));
eq("没有 flash_native 段时属性取不到图", A.attrIconRel(noMaps, 22), null);
eq("root 默认值", A.parseManifest(MANIFEST, {}).root, A.ASSET_ROOT);

// ---------------------------------------------------------------- 2. 属性图标：只认 Flash 原生帧
check("flash_native 索引可用", m.flashNative.available === true);
eq("属性 22（神水）→ attr/神水.png", A.attrIconRel(m, 22), "attr/神水.png");
eq("属性 21（神草）→ attr/神草.png", A.attrIconRel(m, 21), "attr/神草.png");
eq("属性名从 manifest 读出来", A.attrNameOf(m, 22), "神水");
eq("fixture 里没有的属性（24 神暗）→ null，走文字降级", A.attrIconRel(m, 24), null);
eq("老时代属性 1 / 3 一律没有图标", [A.attrIconRel(m, 1), A.attrIconRel(m, 3)], [null, null]);
eq("属性越界 0 / 29 / 非数字 / 小数",
  [A.attrIconRel(m, 0), A.attrIconRel(m, 29), A.attrIconRel(m, "神暗"), A.attrIconRel(m, 24.5)],
  [null, null, null, null]);
eq("没有 manifest 时属性返回 null", A.attrIconRel(null, 22), null);
// 旧 common/icon 残留：即便 manifest 的 files/maps 里都登记着，也永远拿不到
eq("旧 attr/attr_22.png 被识别为禁用来源", A.isBlockedIconRel("attr/attr_22.png"), true);
eq("relInManifest 对旧 attr 路径返回 null（fixture 里明明登记了）",
  A.relInManifest(m, "attr/attr_22.png"), null);
eq("relInManifest 对旧 attr_24 也返回 null", A.relInManifest(m, "attr/attr_24.png"), null);
eq("被禁的是路径形状，不是名字里有没有 h5",
  [A.isBlockedIconRel("job/job_21.png"), A.isBlockedIconRel("job/神速.png"), A.isBlockedIconRel("attr/神水.png")],
  [true, false, false]);
eq("petmark 整目录禁用", A.isBlockedIconRel("petmark/img_icon_bg_1.png"), true);
eq("旧来源禁令不误伤 ui/v3 与 peticon（头像另有自己的 kind/扩展名闸）",
  [A.isBlockedIconRel("ui/v3/阵型暗框.png"), A.isBlockedIconRel("peticon/5220.jpg")], [false, false]);
eq("assetUrl 仍能拼（拦在取图层）", A.assetUrl(m, "job/神速.png"), "assets/official/job/神速.png");
eq("assetUrl 空路径 → null", A.assetUrl(m, null), null);

// ---------------------------------------------------------------- 3. 职业图标：按官方编号出帧，多枚并列
// t8 口径：属性图标独立；每个特殊职业各一枚官方帧；基础职业再单独一枚；双职按成分出图（不用组合帧）。
const rels = (list) => list.map((x) => x.rel);
const kinds = (list) => list.map((x) => x.kind);
const frames = (list) => list.map((x) => x.frame);

eq("基础职业 神速：编号 21 → 帧 21 → job/神速.png",
  rels(A.jobIconList(m, { job_codes: [21], base: "神速" })), ["job/神速.png"]);
eq("基础职业条目的 kind 是 base", kinds(A.jobIconList(m, { job_codes: [21], base: "神速" })), ["base"]);
eq("没有编号时不出图（显示名只用于文字）",
  A.jobIconList(m, { special: [{ code: 38, name: "神通灵师" }], base: "神盾" }), []);
// 官方编号 → 帧号：物魔两版共用一帧；40–48 段编号≠帧号（天觉者 40/41→45、幻元师 42/43→47）
eq("编号折帧表：17/18→17、19/20→19、26/36→26、28/38→28、29/39→29、40/41→45、42/43→47",
  [17, 18, 19, 20, 26, 36, 28, 38, 29, 39, 40, 41, 42, 43].map(A.jobFrameOfCode),
  [17, 17, 19, 19, 26, 26, 28, 28, 29, 29, 45, 45, 47, 47]);
eq("基础与老编号：21/31→21、22/32→22、23/33→23、24/34→24、8→7、1→1、13→13",
  [21, 31, 22, 32, 23, 33, 24, 34, 8, 1, 13].map(A.jobFrameOfCode),
  [21, 21, 22, 22, 23, 23, 24, 24, 7, 1, 13]);
eq("非法编号 → null", [A.jobFrameOfCode(0), A.jobFrameOfCode(null), A.jobFrameOfCode("x")], [null, null, null]);
eq("魔法神速 31 → 帧 21 → job/神速.png", rels(A.jobIconList(m, { job_codes: [31] })), ["job/神速.png"]);
eq("740：天觉者 40 与 41 都取帧 45", [rels(A.jobIconList(m, { job_codes: [40] })),
  rels(A.jobIconList(m, { job_codes: [41] }))], [["job/天觉者.png"], ["job/天觉者.png"]]);
eq("幻元师 42/43 取帧 47（不是组合帧 42）",
  [rels(A.jobIconList(m, { job_codes: [42] })), rels(A.jobIconList(m, { job_codes: [43] }))],
  [["job/幻元师.png"], ["job/幻元师.png"]]);
// 6705 蛇心之缚·瑟柏娜：特殊「神通灵师」(38) + 基础 神盾(34) 同时显示，基础在后
const pet6705 = { job_codes: [38, 34], base: "神盾", special: [{ code: 38, name: "神通灵师" }] };
eq("6705：通灵师 + 神盾两枚都在", rels(A.jobIconList(m, pet6705)),
  ["job/通灵师.png", "job/神盾.png"]);
eq("6705：特殊在前、基础在后", kinds(A.jobIconList(m, pet6705)), ["special", "base"]);
eq("6705：帧号 28 与 24", frames(A.jobIconList(m, pet6705)), [28, 24]);
// 7560 昆吾：两个特殊职业（幻元师 42/43、通灵师 28/38）+ 基础 神平衡(23)；官方逗号写法主剪是组合帧
const pet7560 = { job_codes: [42, 28, 23], base: "神平衡", dual: ["幻元通灵"],
  special: [{ code: 42, name: "幻元师" }, { code: 28, name: "神通灵师" }] };
eq("官方双职主剪 = 组合帧 + 基础职业各一枚", rels(A.jobIconList(m, pet7560)),
  ["job/幻元师_通灵师.png", "job/神平衡.png"]);
eq("官方双职主剪不再拆成两枚成分（组合帧存在时）",
  rels(A.jobIconList(m, pet7560)).includes("job/幻元师.png"), false);
eq("组合帧与基础职业的帧号", frames(A.jobIconList(m, pet7560)), [48, 23]);
eq("组合条目带 composite 标记，基础职业仍是 base", kinds(A.jobIconList(m, pet7560)), ["special", "base"]);
eq("组合条目 name 是官方帧标签（279 语序 幻元师_通灵师）", A.jobIconList(m, pet7560)[0].name, "幻元师_通灵师");
// 同一帧的物魔两版/重复编号只出一枚
eq("28 与 38 同时出现只出一枚通灵师",
  frames(A.jobIconList(m, { job_codes: [28, 38, 24], base: "神盾" })), [28, 24]);
// 基础职业即使编号写在最前，也排在特殊职业后面
eq("基础职业始终排在最后", rels(A.jobIconList(m, { job_codes: [24, 38], base: "神盾" })),
  ["job/通灵师.png", "job/神盾.png"]);
// 未知特殊职业：只出文字条目，不拿基础或其他职业图标顶
const unknownJob = A.jobIconList(m, { job_codes: [99, 24], base: "神盾", special: [{ code: 99, name: "未知职业 99" }] });
eq("未知职业 99 没有图标（rel=null），基础职业照常显示",
  unknownJob.map((x) => [x.rel, x.kind, x.code]), [[null, "special", 99], ["job/神盾.png", "base", 24]]);
eq("未知职业的文字名取自官方名称", unknownJob[0].name, "未知职业 99");
eq("没有任何编号/帧的编号（13 世界BOSS）→ 无图",
  A.jobIconList(m, { job_codes: [13] }).map((x) => x.rel), [null]);
eq("单图标兼容入口取第一枚（特殊优先）",
  A.jobIconFor(m, pet6705), { rel: "job/通灵师.png", kind: "special", name: "通灵师" });
eq("jobIconRel 旧入口同样按编号", A.jobIconRel(m, { job_codes: [34], base: "神盾" }), "job/神盾.png");
eq("完全没有职业信息 → null", A.jobIconFor(m, {}), null);
eq("双职分组名与官方帧标签不是同一套字面：7 组映射齐全",
  Object.keys(A.DUAL_LABEL_OF_GROUP).length, 7);
eq("7 组双职映射逐条正确（只用于文字标签）", A.DUAL_LABEL_OF_GROUP, {
  召唤英雄: "超级英雄_神召唤师", 元素召唤: "神召唤师_元素师", 元素英雄: "超级英雄_元素师",
  元素通灵: "通灵师_元素师", 赋能通灵: "赋能师_通灵师", 赋能召唤: "赋能师_神召唤师",
  幻元通灵: "幻元师_通灵师",
});
// 旧 common/icon 的 job_* 永远不会被取到
eq("旧 job/job_21.png 被识别为禁用来源", A.isBlockedIconRel("job/job_21.png"), true);
eq("旧 job/job_7.png 也禁用（不是只按 h5 过滤）", A.isBlockedIconRel("job/job_7.png"), true);
eq("relInManifest 对旧 job 路径返回 null", A.relInManifest(m, "job/job_21.png"), null);
eq("旧 job_pages 映射不再是取图依据",
  A.jobIconRel(m, { job_codes: [21] }), "job/神速.png");     // 帧 21 → 新来源，而不是 job_21.png
check("图片名含 H5 的判定仍在（新来源里也没有 H5 条目）",
  A.isH5Name("幻元通灵H5") === true && A.isH5Name("超级英雄_元素师") === false && A.isH5Name(undefined) === false);

// ---------------------------------------------------------------- 3b. 官方实际布阵显示规则（独立核对，不复用折帧表）
// 官方代码证据（tmp/t14-decompile；报告 docs/research/2026-10-29-官方布阵职业显示规则.md §1）：
//   pddi.jobs = [job, job2]（job2 只取第一段逗号分组），secondaryJob = 短横线后半段；
//   JobIcon.initIcon → gotoAndStop(findJobFrame(mc, jobs))，findJobFrame 用 **PetJob.nameS** 逐段匹配
//   帧标签（段数必须相等、顺序无关），匹配不上 return 0（Flash 落回第 1 帧）。
// 所以这里的期望值来自「官方 PetJob 编号→nameS 表 + SWF 帧标签」，不是我们自己的 JOB_FRAME_OF_CODE。
const PET_JOB_NAME = {    // PetJob.as L26–L110 的 enum__(id, nameS)，物魔两版共用同一个 nameS
  1: "利爪", 2: "魔法", 3: "射击", 4: "治疗", 5: "平衡", 6: "肉盾", 7: "英雄", 8: "英雄",
  9: "召唤师", 10: "召唤师", 11: "巨人", 12: "巨人", 13: "世界BOSS", 14: "龙骑", 15: "龙骑",
  17: "赋能师", 18: "赋能师", 19: "元素师", 20: "元素师", 21: "神速", 22: "神攻", 23: "神平衡",
  24: "神盾", 25: "神英雄", 26: "神召唤师", 27: "神巨人", 28: "通灵师", 29: "超级英雄",
  31: "神速", 32: "神攻", 33: "神平衡", 34: "神盾", 35: "神英雄", 36: "神召唤师", 37: "神巨人",
  38: "通灵师", 39: "超级英雄", 40: "天觉者", 41: "天觉者", 42: "幻元师", 43: "幻元师",
};
const labelOfFrame = {};
for (const entry of Object.values(MANIFEST.flash_native.files)) {
  if (entry.kind === "job") labelOfFrame[entry.frame] = "j" + entry.name;
}
const officialFrame = (code) => {
  const label = "j" + PET_JOB_NAME[code];
  const hit = Object.keys(labelOfFrame).find((frame) => labelOfFrame[frame] === label);
  return hit === undefined ? undefined : Number(hit);
};
const codeList = Object.keys(PET_JOB_NAME).map(Number).filter((code) => officialFrame(code) !== undefined);
eq("官方 nameS 匹配到的帧号与我们的折帧表逐条相同（" + codeList.length + " 个编号）",
  codeList.map(A.jobFrameOfCode), codeList.map(officialFrame));
check("夹具里的职业帧都记着 279 纯徽章来源",
  Object.values(MANIFEST.flash_native.files).filter((e) => e.kind === "job")
    .every((e) => e.sprite_id === 279 && /279/.test(e.source_note)));
// 官方 jobs=[job, job2]、secondaryJob=短横后半段 → 主剪取 jobs 对应帧、base 子剪取 secondaryJob 对应帧
const officialIcons = (codes) => codes.slice(0, -1).map(officialFrame)
  .concat([officialFrame(codes[codes.length - 1])]);
const sample = {
  7605: { job_codes: [29, 24], base: "神盾", special: [{ code: 29, name: "超级英雄" }] },
  7396: { job_codes: [19, 23], base: "神平衡", special: [{ code: 19, name: "元素师" }] },
  6705: { job_codes: [38, 34], base: "神盾", special: [{ code: 38, name: "神通灵师" }] },
  7580: { job_codes: [40, 22], base: "神攻", special: [{ code: 40, name: "天觉者" }] },
  7560: { job_codes: [42, 28, 23], base: "神平衡", dual: ["幻元通灵"],
    special: [{ code: 42, name: "幻元师" }, { code: 28, name: "神通灵师" }] },
};
for (const [race, meta] of Object.entries(sample)) {
  // 官方双职写法：主剪是两段组合帧（顺序无关），再接基础职业；其余是特殊 + 基础各一枚
  let want;
  if (meta.dual && meta.dual.length && meta.special && meta.special.length === 2) {
    const compLabel = labelOfFrame[48];      // 279 的帧 48 = j幻元师_通灵师
    want = [48, officialFrame(meta.job_codes[meta.job_codes.length - 1])];
    eq(race + "：官方组合帧标签是两段且顺序无关", compLabel.replace(/^j/, "").split("_").sort().join("_"),
      ["幻元师", "通灵师"].sort().join("_"));
  } else {
    want = officialIcons(meta.job_codes);
  }
  eq(race + "：逐枚帧号与官方 nameS 匹配一致（主职业/组合帧 → 基础职业）",
    frames(A.jobIconList(m, meta)), want);
}
eq("官方双职主剪组合帧存在（帧 48；279 的帧标签语序是 幻元师_通灵师）", labelOfFrame[48], "j幻元师_通灵师");
eq("官方双职主剪按组合帧出图（与 t14 代码证据一致）",
  rels(A.jobIconList(m, sample[7560])).includes("job/幻元师_通灵师.png"), true);


// ---------------------------------------------------------------- 4. faceId 规则
eq("普通 faceId 原样", A.faceIconId(7523), 7523);
eq("≥10000 不在白名单 → 取 %10000", A.faceIconId(17523), 7523);
eq("≥10000 在白名单 → 原样", A.faceIconId(101414), 101414);
eq("白名单大 id 原样", A.faceIconId(111691), 111691);
eq("60379 取模会错，白名单保住它", A.faceIconId(60379), 60379);
eq("manifest 的白名单生效", A.faceIconId(60782, [60782]), 60782);
eq("白名单不含 60782 时取模", A.faceIconId(60782, [101414]), 782);
eq("%10000 为 0 时保留原值（不能出现 0 号资源）", A.faceIconId(20000, [101414]), 20000);
eq("非法 faceId", [A.faceIconId(0), A.faceIconId(-5), A.faceIconId(null), A.faceIconId(1.5)], [null, null, null, null]);
eq("默认白名单是官方 20 项", A.FACEID_WHITELIST.length, 20);

// ---------------------------------------------------------------- 5. 头像查表：只认 t2 的透明头像 PNG
eq("raceId → 透明头像 PNG（peticon.index）", A.avatarRel(m, 7523), "peticon/7523.png");
eq("灵初本体 7560 / 神运本体 6248 / 灵初皮肤 6473 都按 raceId 命中",
  [A.avatarRel(m, 7560), A.avatarRel(m, 6248), A.avatarRel(m, 6473)],
  ["peticon/7560.png", "peticon/6248.png", "peticon/6473.png"]);
eq("raceId 不在 index 里 → null（官方没发图）", A.avatarRel(m, 6576), null);
eq("海报 raceId 5220 → null（绝不把 .jpg 当头像）", A.avatarRel(m, 5220), null);
check("海报路径没进 known，前端连取图入口都拿不到",
  !m.known.has("peticon/5220.jpg") && A.relInManifest(m, "peticon/5220.jpg") === null);
eq("index 只写路径、没有 files 里的 kind/sha 证据（未经验证）→ null",
  A.avatarRel(A.parseManifest({ peticon: { index: { "1": "peticon/1.png" } } }), 1), null);
eq("index 指向空值时降级", A.avatarRel(A.parseManifest({ peticon: { index: { "1": "" } } }), 1), null);
eq("faceId 17523 换算成 7523 后命中 peticon.files", A.avatarRelForFace(m, 17523), "peticon/7523.png");
// 换一份 files 键与 index 不同的 manifest，确认查的是 files（不是 index）
eq("faceId 换算后按 peticon.files 查（带 sha256 才认）",
  A.avatarRelForFace(A.parseManifest({ peticon: { files: { "7523": ICON("peticon/7523.png", 7523) } } }), 17523),
  "peticon/7523.png");
eq("faceId 指向海报 → null", A.avatarRelForFace(m, 15220), null);
eq("白名单 faceId 直接命中", A.avatarRelForFace(m, 101414), "peticon/101414.png");
eq("null raceId 不查表", A.avatarRel(m, null), null);

// ---------------------------------------------------------------- 5b. 展示 raceId / faceId / 别名关系（t2 的 faceId 规则）
// t2 的 manifest 每条 files 都带 `race_ids` / `races[]`（皮肤组里共用同一张图的成员），
// 另有 `superseded`（官方 calcChangePetSkinFaceId 改写过旧映射）。旧清单 / 手写清单里 index 可能落后，
// 前端必须按**官方别名关系**仍拿到同一张真实头像，而不是退回字母占位。
const ALIAS = A.parseManifest({
  peticon: {
    files: {
      // 决斗：6528（慵懒浮梦·奈非利塔）按官方规则改用 7405 的图，两个 raceId 共用同一张 PNG
      "7405": ICON("peticon/7405.png", 7405, { face_id: 6528, show_face_id: 7405, role: "skin",
        race_ids: [6528, 7405],
        races: [{ race_id: 6528, show_face_id: 7405 }, { race_id: 7405, show_face_id: 7405 }] }),
      // 7284 与 7276 是同一张脸，但 index 只登记了 7276 → 别名表兜底
      "7284": ICON("peticon/7284.png", 7284, { race_ids: [7276, 7284] }),
      "7560": ICON("peticon/7560.png", 7560),
    },
    index: { "7405": "peticon/7405.png", "7276": "peticon/7276.png", "7560": "peticon/7560.png" },
    superseded: { "7276": { new_rel: "peticon/7284.png", old_rel: "peticon/7276.png",
      reason: "旧 faceId 映射（faceId = raceId）已被官方改写" } },
  },
}, { root: "assets/official/" });
eq("index 漏登记时按 files.race_ids 别名命中真实 PNG", A.avatarRel(ALIAS, 6528), "peticon/7405.png");
eq("superseded 把旧映射改回官方新图（旧图不显示）", A.avatarRel(ALIAS, 7276), "peticon/7284.png");
eq("别名表里的 raceId 照样要过 kind/扩展名/sha 四道闸", A.avatarRel(ALIAS, 7284), "peticon/7284.png");
eq("faceId 就是皮肤自己的 raceId 时也走别名", A.avatarRelForFace(ALIAS, 6528), "peticon/7405.png");
eq("avatarInfo 用 raceId 也走别名（皮肤格不显示字母占位）",
  A.avatarInfo(ALIAS, { raceId: 6528 }), { rel: "peticon/7405.png", kind: "icon", width: 60, height: 60 });
eq("avatarInfo 同时给 faceId=皮肤 raceId 与本体 raceId 也不打架",
  A.avatarInfo(ALIAS, { faceId: 6528, raceId: 7560 }).rel, "peticon/7405.png");
const aliasPoster = A.parseManifest({ peticon: { files: {
  "9": { rel: "peticon/9.jpg", kind: "poster", sha256: SHA, race_ids: [9, 10] } } } });
eq("别名指向海报 → 一律 null（海报永远不是头像）",
  [A.avatarRel(aliasPoster, 9), A.avatarRel(aliasPoster, 10)], [null, null]);
const aliasNoSha = A.parseManifest({ peticon: { files: {
  "11": { rel: "peticon/11.png", kind: "icon", race_ids: [11, 12] } } } });
eq("别名条目没有 sha256（未经 t2 验证）→ null", [A.avatarRel(aliasNoSha, 11), A.avatarRel(aliasNoSha, 12)],
  [null, null]);

// 闸门只关 common/icon：petmark（品质/形态角标）与 ui/v3（阵框/头像框）必须照旧可用
eq("petmark 已随 t15 停用（同源、无法证明是 Flash 原生）",
  A.relInManifest(m, "petmark/img_icon_bg_1.png"), null);
eq("头像框回退到 ui/v3 官方框", A.avatarFrame("petmark"), null);
eq("ui/v3 不受影响", A.relInManifest(m, "ui/v3/椭圆-606.png"), "ui/v3/椭圆-606.png");
eq("ui/v3 阵框不受影响", A.relInManifest(m, "ui/v3/阵型暗框.png"), "ui/v3/阵型暗框.png");

// avatarInfo：只返回 t2 透明头像；海报在**任何情况**下都不是头像，也不作回退
eq("透明头像 icon 原样返回宽高", A.avatarInfo(m, { raceId: 7523 }),
  { rel: "peticon/7523.png", kind: "icon", width: 60, height: 60 });
eq("灵初皮肤 6473 也返回 icon", A.avatarInfo(m, { raceId: 6473 }).rel, "peticon/6473.png");
eq("海报产物不是头像：avatarInfo 返回 null", A.avatarInfo(m, { raceId: 5220 }), null);
eq("声明 kind=icon 但扩展名是 .jpg → 仍拒绝（JPG 冒充头像）",
  A.avatarInfo(A.parseManifest({ peticon: { files: { "9": { rel: "peticon/9.jpg", kind: "icon", sha256: SHA } },
    index: { "9": "peticon/9.jpg" } } }), { raceId: 9 }), null);
eq("声明 kind=poster 的 PNG → 拒绝（海报永远不是头像）",
  A.avatarInfo(A.parseManifest({ peticon: { files: { "9": { rel: "peticon/9.png", kind: "poster", sha256: SHA } },
    index: { "9": "peticon/9.png" } } }), { raceId: 9 }), null);
eq("icon 条目没有 sha256 → 拒绝（未经 t2 验证）",
  A.avatarInfo(A.parseManifest({ peticon: { files: { "9": { rel: "peticon/9.png", kind: "icon" } },
    index: { "9": "peticon/9.png" } } }), { raceId: 9 }), null);
eq("没有头像时 avatarInfo 返回 null", A.avatarInfo(m, { raceId: 6576 }), null);
eq("faceId 优先于 raceId", A.avatarInfo(m, { faceId: 101414, raceId: 6576 }).rel, "peticon/101414.png");
eq("faceId 指向海报时不拿海报回退：改用 raceId 的真头像",
  A.avatarInfo(m, { faceId: 15220, raceId: 7523 }).rel, "peticon/7523.png");
eq("faceId 与 raceId 都只有海报 → null", A.avatarInfo(m, { faceId: 15220, raceId: 5220 }), null);
eq("avatarCount 只数真头像（海报不计）", A.avatarCount(m), 5);
eq("isVerifiedAvatarRel：真头像 true / 海报 false / 未登记 false",
  [A.isVerifiedAvatarRel(m, "peticon/7523.png"), A.isVerifiedAvatarRel(m, "peticon/5220.jpg"),
    A.isVerifiedAvatarRel(m, "peticon/9999.png")], [true, false, false]);
eq("isPosterAvatarRel 只命中 peticon 的 jpg",
  [A.isPosterAvatarRel("peticon/5220.jpg"), A.isPosterAvatarRel("peticon/5220.png"),
    A.isPosterAvatarRel("ui/v3/椭圆-606.png")], [true, false, false]);

// ---------------------------------------------------------------- 6. DOM 层：用官方帧就出 <img>，没有就文字降级
A.setManifest(m);
// 有 Flash 原生帧：真图 + alt/title
const attrNode = A.attrIcon(22, "神水");
eq("属性图标出 <img>（Flash 原生帧）", attrNode.tagName, "IMG");
eq("属性图标 src 指向本机 Flash 原生 PNG", attrNode.getAttribute("src"), "assets/official/attr/神水.png");
check("属性图标带 alt 与 title", /属性：神水/.test(attrNode.getAttribute("alt"))
  && /属性：神水/.test(attrNode.getAttribute("title")), attrNode.getAttribute("title"));
// 没有帧（fixture 里没有神暗）或没有中文名：不破图、不空白
const attrMissing = A.attrIcon(24, "神暗");
check("没有原生帧的属性退化成汉字徽标", attrMissing.tagName === "SPAN"
  && attrMissing.classList.contains("asset-fallback") && attrMissing.textContent === "暗",
  attrMissing.tagName + "/" + attrMissing.textContent);
check("属性文字徽标带完整 aria-label 与 title（说明没有原生图标）",
  /属性：神暗/.test(attrMissing.getAttribute("aria-label")) && /属性：神暗/.test(attrMissing.getAttribute("title")),
  attrMissing.getAttribute("title"));
const attrFallback = A.attrIcon(5, "");
eq("没有中文属性名的编号不装饰（不画看不懂的数字徽标）", attrFallback, null);
eq("完全没有属性信息不产出节点", A.attrIcon(null, ""), null);

// 图片 404 的换文字逻辑仍在（真图标文件被删/坏掉时必须还能降级）：
// 这里拿一个真的 <img> 节点（透明头像 PNG）走一遍 iconNode 的 error 分支
const brokenSrc = A.avatar({ raceId: 7523, name: "[灵初]某精灵" }).childNodes[0];
const holder = document.createElement("span");
holder.append(brokenSrc);
brokenSrc.dispatch("error");
check("图片 404 → error 时换成文字占位", holder.childNodes[0].tagName === "SPAN"
  && holder.childNodes[0].classList.contains("asset-fallback"), holder.childNodes[0] && holder.childNodes[0].tagName);

// 职业：按官方编号出帧；多枚并列（属性图标由 attrIcon 单独出）
const jobNode = A.jobIcon({ job_codes: [21], base: "神速" });
eq("基础职业出 <img>（Flash 原生帧）", jobNode.tagName, "IMG");
eq("基础职业 src", jobNode.getAttribute("src"), "assets/official/job/神速.png");
check("职业图标带 alt 与 title", /职业：神速/.test(jobNode.getAttribute("alt"))
  && /职业：神速（基础职业）/.test(jobNode.getAttribute("title")), jobNode.getAttribute("title"));
// 多枚：6705 形态（特殊 38 通灵师 + 基础 34 神盾）
const jobNodes = A.jobIcons({ job_codes: [38, 34], base: "神盾", special: [{ code: 38, name: "神通灵师" }] });
eq("jobIcons 出两枚（通灵师 + 神盾）", jobNodes.map((n) => n.getAttribute("src")),
  ["assets/official/job/通灵师.png", "assets/official/job/神盾.png"]);
check("两枚都带 title（特殊标神通灵师、基础标基础职业）",
  /职业：通灵师/.test(jobNodes[0].getAttribute("title"))
  && /职业：神盾（基础职业）/.test(jobNodes[1].getAttribute("title")),
  jobNodes.map((n) => n.getAttribute("title")));
eq("多枚 UI 默认 16px", jobNodes.map((n) => n.getAttribute("width")), ["16", "16"]);
// 双职按官方主剪出组合帧（元素英雄 = j超级英雄_元素师，帧 42），基础职业独立在后
const dualNodes = A.jobIcons({ job_codes: [19, 29, 24], base: "神盾", dual: ["元素英雄"],
  special: [{ code: 19, name: "元素师" }, { code: 29, name: "超级英雄" }] });
eq("双职按官方主剪组合帧出图、基础在后", dualNodes.map((n) => n.getAttribute("src")),
  ["assets/official/job/超级英雄_元素师.png", "assets/official/job/神盾.png"]);
// 没有帧的职业 → 文字徽标（fixture 里没有龙骑帧 14；名字来自官方 special_jobs）
const jobFallback = A.jobIcon({ job_codes: [14], special: [{ code: 14, name: "龙骑" }] });
check("没有原生帧的职业 → 文字徽标（首字 + 完整名）", jobFallback.tagName === "SPAN"
  && jobFallback.classList.contains("asset-fallback") && jobFallback.textContent === "龙骑",
  jobFallback.tagName + "/" + jobFallback.textContent);
// 未知编号：文字徽标（不拿基础或其他职业图标顶），基础职业照常出图
const unknownNodes = A.jobIcons({ job_codes: [99, 24], base: "神盾" });
check("未知编号出文字徽标，不冒充别的职业",
  unknownNodes.length === 2 && unknownNodes[0].tagName === "SPAN"
  && unknownNodes[0].classList.contains("asset-job-unknown")
  && unknownNodes[1].getAttribute("src") === "assets/official/job/神盾.png",
  unknownNodes.map((n) => n.tagName + ":" + (n.getAttribute("src") || n.textContent)));
check("未知编号的文字徽标带完整 title", /职业 99/.test(unknownNodes[0].getAttribute("title")),
  unknownNodes[0].getAttribute("title"));
eq("职业未知不产出节点", A.jobIcon({}), null);

const avatarImg = A.avatar({ raceId: 7523, name: "[灵初]某精灵" });
check("有头像时包一层 .asset-avatar.has-image", avatarImg.classList.contains("asset-avatar")
  && avatarImg.classList.contains("has-image"));
check("透明头像标 is-icon（contain 留白，不裁头部）", avatarImg.classList.contains("is-icon")
  && !avatarImg.classList.contains("is-poster"), avatarImg.className);
eq("头像 img 的 src 是 peticon PNG", avatarImg.childNodes[0].getAttribute("src"),
  "assets/official/peticon/7523.png");
const skinAvatar = A.avatar({ raceId: 6473, name: "万卷少年·暗黑" });
check("皮肤头像同样按 raceId 出透明 PNG", skinAvatar.classList.contains("is-icon")
  && skinAvatar.childNodes[0].getAttribute("src") === "assets/official/peticon/6473.png", skinAvatar.className);
const shenyunAvatar = A.avatar({ raceId: 6248, name: "[神运]怒海倾宙·兰德斯" });
check("神运头像同样出透明 PNG", shenyunAvatar.classList.contains("is-icon")
  && shenyunAvatar.childNodes[0].getAttribute("src") === "assets/official/peticon/6248.png", shenyunAvatar.className);
// 旧海报即使残留在 manifest：不显示海报，直接走文字占位（既无 is-poster，也无 img）
const posterAvatar = A.avatar({ raceId: 5220, name: "[神运]海报甲", elementId: 24 });
check("海报不再作为头像展示：整块是文字占位", posterAvatar.classList.contains("is-fallback")
  && !posterAvatar.classList.contains("has-image") && !posterAvatar.classList.contains("is-poster")
  && posterAvatar.tagName === "SPAN", posterAvatar.className);
check("海报降级仍保留完整名与首字", posterAvatar.textContent === "海"
  && /海报甲/.test(posterAvatar.getAttribute("aria-label")), posterAvatar.textContent);
// 首字占位要跳过时代前缀，否则会显示一个「[」
eq("首字占位去掉 [神运] 前缀", A.avatarInitial("[神运]海报甲", 5220), "海");
eq("首字占位去掉 [灵初] 前缀", A.avatarInitial("[灵初]我自不休", 6576), "我");
eq("没有名字时用编号末位", A.avatarInitial("", 7573), "3");
eq("连编号都没有也有占位", A.avatarInitial("", null), "?");
// 头像 PNG 被删（清单还在）：404 时整块换成文字占位，不留「有图」的框
const brokenIcon = A.avatar({ raceId: 7560, name: "[灵初]昆吾", elementId: 22 });
const brokenHolder = document.createElement("span");
brokenHolder.append(brokenIcon);
brokenIcon.childNodes[0].dispatch("error");
const swapped = brokenHolder.childNodes[0];
check("头像 404 → 整块换成文字占位", swapped.tagName === "SPAN" && swapped.classList.contains("is-fallback")
  && !swapped.classList.contains("has-image"), swapped.className);
check("404 后的占位仍带完整名与首字", swapped.textContent === "昆"
  && /昆吾/.test(swapped.getAttribute("aria-label")), swapped.textContent);
const avatarFallback = A.avatar({ raceId: 6576, name: "[灵初]我自不休", elementId: 25 });
check("没有官方头像 → 属性色圆底 + 名字首字", avatarFallback.classList.contains("is-fallback")
  && avatarFallback.textContent === "我", avatarFallback.textContent);
check("头像降级带完整名 aria-label 与 title", /我自不休/.test(avatarFallback.getAttribute("aria-label"))
  && /我自不休/.test(avatarFallback.getAttribute("title")));
check("头像降级用属性色（25 → 神光）", /#a08a3a/.test(avatarFallback.style.cssText), avatarFallback.style.cssText);
const unknownAvatar = A.avatar({ name: "" });
check("连名字都没有也有可读占位", unknownAvatar.textContent.length > 0 && /头像/.test(unknownAvatar.getAttribute("aria-label")));
// 无 null DOM：avatar 在任何入参下都返回节点，且子树里不会出现字符串「null」
const walkText = (node) => {
  if (!(node instanceof StubNode)) return [String(node)];
  return node.childNodes.flatMap(walkText);
};
for (const opts of [{}, { raceId: null }, { raceId: 5220 }, { raceId: 6576 }, { faceId: 15220 },
  { raceId: 7523, name: "" }, { raceId: "不是数字", name: "[灵初]甲" }]) {
  const node = A.avatar(opts);
  check("avatar 永远返回节点（入参 " + JSON.stringify(opts) + "）",
    node instanceof StubNode && node.tagName === "SPAN", String(node));
  check("avatar 子树没有 null / undefined 文本（入参 " + JSON.stringify(opts) + "）",
    walkText(node).every((text) => text !== "null" && text !== "undefined"), JSON.stringify(walkText(node)));
}

// manifest 缺失：所有 DOM 层降级，不抛错
A.setManifest(A.unavailableManifest("assets/official/", "测试：manifest 缺失"));
check("manifest 缺失时属性图标降级为文字", A.attrIcon(24, "神暗").tagName === "SPAN");
check("manifest 缺失时职业图标降级为文字", A.jobIcon({ base: "神攻" }).tagName === "SPAN");
check("manifest 缺失时头像降级为文字", A.avatar({ raceId: 7523, name: "[灵初]甲" }).classList.contains("is-fallback"));
check("manifest 缺失时底框直接不给节点", A.avatarFrame("ui") === null);
check("manifest 缺失时状态文案有中文原因", /不可用/.test(A.statusText()), A.statusText());

// 状态文案（可用时）
A.setManifest(m);
check("可用时状态文案报资源数与头像数（海报不计）", /官方静态资源 \d+ 个（精灵头像 5 只）/.test(A.statusText(m)), A.statusText(m));

// 模拟浏览器缓存里还是旧 manifest（peticon.files/index 里残留海报）：loadManifest 之后仍不能把 JPG 当头像
globalThis.fetch = async () => ({ ok: true, text: async () => JSON.stringify(MANIFEST) });
const loadedStale = await A.loadManifest({ url: "assets/official/manifest.json", reload: true });
check("旧 manifest（缓存）里的海报仍不是头像",
  loadedStale.available === true && A.avatarRel(loadedStale, 5220) === null
  && A.avatar({ raceId: 5220, name: "[神运]海报甲" }).classList.contains("is-fallback"),
  String(A.avatarRel(loadedStale, 5220)));
check("旧 manifest 缓存里的真头像照常可用",
  A.avatarRel(loadedStale, 7560) === "peticon/7560.png");

// fetch 失败也不能抛错（loadManifest 是页面启动路径）
globalThis.fetch = () => Promise.reject(new Error("自检不联网"));
const loadedFail = await A.loadManifest({ url: "assets/official/manifest.json", reload: true });
check("fetch 失败 → available=false 且写中文原因", loadedFail.available === false && /读不到/.test(loadedFail.reason),
  loadedFail.reason);
check("body 上挂了 assets-off 供 CSS 兜底", document.body.classList.contains("assets-off"));

// ---------------------------------------------------------------- 汇总
const failed = results.filter((r) => !r.ok);
for (const r of results) if (!r.ok) console.log("失败：" + r.name + (r.why ? "　" + r.why : ""));
console.log("assets.selftest：" + (results.length - failed.length) + "/" + results.length + " 通过");
process.exitCode = failed.length ? 1 : 0;



