#!/usr/bin/env node
// 布阵格 / 精灵库的「无刷新换图」自检（web/js/sim/redraw.selftest.mjs）。
//
// 走的是页面真实的那条链路：新精灵先是「属性色 + 首字」占位 → `reloadManifest()` 重读清单并派发
// `aoqi:manifest-reload` → 页面用**同一份渲染函数**重绘（renderGrid / createLibrary.refresh）→
// 同一格变成真头像，且 `.asset-avatar` 的尺寸类与精灵库的筛选/页码都不变（布局不跳、状态不丢）。
// 全部 DOM / window / fetch 都是桩，**不联网、不跑浏览器**。
//   node web/js/sim/redraw.selftest.mjs      退出码 0 = 全部通过
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const jsRoot = path.dirname(here);                     // web/js

// ---------------------------------------------------------------- 最小 DOM / window 桩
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
        const on = force === undefined ? !has : !!force;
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
  // 拖拽/筛选栏用到的查询接口：自检不驱动真实事件，给空结果即可
  querySelectorAll() { return []; }
  querySelector() { return null; }
  closest() { return null; }
}

globalThis.Node = StubNode;
globalThis.document = {
  body: new StubElement("body"),
  createElement: (tag) => new StubElement(tag),
};

const windowListeners = {};
class StubCustomEvent {
  constructor(type, init) { this.type = type; this.detail = init && init.detail ? init.detail : null; }
}
globalThis.CustomEvent = StubCustomEvent;
globalThis.window = {
  addEventListener: (type, fn) => { (windowListeners[type] = windowListeners[type] || []).push(fn); },
  removeEventListener: (type, fn) => {
    windowListeners[type] = (windowListeners[type] || []).filter((f) => f !== fn);
  },
  dispatchEvent: (event) => {
    for (const fn of (windowListeners[event.type] || []).slice()) fn(event);
    return true;
  },
};

let fetchQueue = [];
globalThis.fetch = async () => {
  const data = fetchQueue.length ? fetchQueue.shift() : {};
  return { ok: true, status: 200, text: async () => JSON.stringify(data) };
};

const load = (relative) => import(pathToFileURL(path.join(jsRoot, relative)).href);
const assets = await load("assets.js");
const grid = await load("sim/grid.js");
const library = await load("sim/library.js");
const avatarSync = await load("avatar-sync.js");

// ---------------------------------------------------------------- 断言脚手架
const results = [];
const check = (name, ok, extra) => results.push({ name, ok: !!ok, why: ok ? "" : String(extra === undefined ? "" : extra) });
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual) + " 期望 " + JSON.stringify(expected));

function walk(node, fn) {
  fn(node);
  for (const child of node.childNodes || []) if (child instanceof StubNode) walk(child, fn);
}
function collect(root, pred) {
  const out = [];
  walk(root, (node) => { if (node instanceof StubElement && pred(node)) out.push(node); });
  return out;
}
const classesOf = (node) => String(node.className || "").split(/\s+/).filter(Boolean);
const withClass = (root, cls) => collect(root, (node) => classesOf(node).includes(cls));
const avatarNodes = (root) => withClass(root, "asset-avatar");
const firstImage = (root) => collect(root, (node) => node.tagName === "IMG")[0] || null;

// ---------------------------------------------------------------- 夹具
const SHA = "0123456789abcdef".repeat(4);
const icon = (race) => ({ rel: "peticon/" + race + ".png", kind: "icon", sha256: SHA,
  width: 60, height: 60, race_id: race });
function fixture(races) {
  const index = {};
  const files = {};
  for (const race of races) {
    index[String(race)] = "peticon/" + race + ".png";
    files[String(race)] = icon(race);
  }
  return {
    schema: 1, generated_at: "2026-10-29T15:31:16+0800",
    files: Object.assign({}, index),
    peticon: { schema: "aoqi/flash-avatars/1", status: "partial",
      generated_at: "2026-10-29T15:31:16+0800", generator: "tools/fetch_flash_avatars.py",
      index, files, missing: [], superseded: {}, orphan_icons: [],
      source: { manifest_name: "versiondata~20261022525617420.swf" }, render: { scale: 4 } },
  };
}
const NAMES = { 7666: "[灵初]至高王者·龙尊", 9001: "精灵一", 9002: "精灵二" };
const side = { formation: { ps: [{ p: 0, r: 7666 }] }, extras: {}, affix: 0, pvp: null };

// ---------------------------------------------------------------- 1) 补图前：首字占位
fetchQueue = [fixture([1001, 1002])];
const before = await assets.loadManifest({ reload: true });
check("初始清单可用（还没有 7666）", before.available && !assets.avatarInfo(before, { raceId: 7666 }));

const smallBox = new StubElement("div");
const largeBox = new StubElement("div");
function drawSmall() { smallBox.replaceChildren(grid.renderGrid(0, side, { size: "small", names: NAMES, meta: {} })); }
function drawLarge() { largeBox.replaceChildren(grid.renderGrid(0, side, { size: "large", names: NAMES, meta: {} })); }
drawSmall();
drawLarge();

const smallBefore = avatarNodes(smallBox);
const largeBefore = avatarNodes(largeBox);
eq("九宫格里渲染出一个头像节点", smallBefore.length, 1);
check("补图前是 is-fallback 的首字占位", classesOf(smallBefore[0]).includes("is-fallback") && !classesOf(smallBefore[0]).includes("has-image"));
eq("占位显示名字首字", smallBefore[0].textContent, "至");
check("缩略格头像带 small 尺寸类", classesOf(smallBefore[0]).includes("small"));
check("大格头像带 large 尺寸类", classesOf(largeBefore[0]).includes("large"));
check("补图前没有 <img>（不画破图）", firstImage(smallBefore[0]) === null);

// ---------------------------------------------------------------- 2) 精灵库（同一只新精灵先占位）
const catalog = {
  pets: [{ race_id: 7666, name: NAMES[7666], job: 21, element: 1, has_template5: true }].concat(
    Array.from({ length: 24 }, (_, i) => ({ race_id: 9000 + i, name: "精灵" + (i + 1), job: 21,
      element: 1, has_template5: true }))),
};
const libBox = new StubElement("div");
const handle = await library.createLibrary(libBox, { catalog, team: 0 });
const cardOf = (root, key) => collect(root, (node) => classesOf(node).includes("sim-lib-item")
  && node.getAttribute("title") === String(key))[0] || null;
const libCardBefore = cardOf(libBox, 7666);
check("精灵库里新精灵的卡片渲染出来了", !!libCardBefore);
check("精灵库补图前也是首字占位", classesOf(avatarNodes(libCardBefore)[0]).includes("is-fallback"));
// 制造「筛选」状态：重绘之后必须原样保留（"灵" 同时命中 7666 与 精灵N）
handle.filter.text = "灵";
handle.refresh();

// ---------------------------------------------------------------- 3) 重读清单 → 事件 → 同一份渲染函数重绘
let gridRedraws = 0;
avatarSync.onPageManifestReload(smallBox, () => { gridRedraws += 1; drawSmall(); });
avatarSync.onPageManifestReload(largeBox, () => { gridRedraws += 1; drawLarge(); });
avatarSync.onPageManifestReload(libBox, () => { gridRedraws += 1; handle.refresh(); });

const seenDetails = [];
const offSpy = assets.onManifestReload((event) => seenDetails.push(event.detail));
fetchQueue = [fixture([1001, 1002, 7666])];
const detail = await assets.reloadManifest();
offSpy();

eq("重读清单后多出 7666", detail.added, ["7666"]);
eq("事件被页面收到了（两处九宫格 + 精灵库）", gridRedraws, 3);
eq("事件 detail 与 reloadManifest 返回值一致", seenDetails[0] && seenDetails[0].added, ["7666"]);

const smallAfter = avatarNodes(smallBox);
const largeAfter = avatarNodes(largeBox);
eq("重绘后九宫格还是一个头像节点（没有画两套）", smallAfter.length, 1);
check("重绘后同一格变成真头像 has-image",
  classesOf(smallAfter[0]).includes("has-image") && classesOf(smallAfter[0]).includes("is-icon"));
check("重绘后不再是首字占位", !classesOf(smallAfter[0]).includes("is-fallback"));
const img = firstImage(smallAfter[0]);
check("头像 <img> 指向 peticon/7666.png", img && String(img.getAttribute("src")).includes("peticon/7666.png"));
eq("换图后 img 的 alt 仍是完整名（去掉时代前缀）", img && img.getAttribute("alt"), "头像：至高王者·龙尊");
check("缩略格尺寸类没变（布局不跳）", classesOf(smallAfter[0]).includes("small"));
check("大格尺寸类没变（布局不跳）", classesOf(largeAfter[0]).includes("large"));

// ---------------------------------------------------------------- 4) 精灵库：换图 + 筛选/页码不丢
const libAvatar = avatarNodes(cardOf(libBox, 7666))[0];
check("精灵库卡片换成了真头像", classesOf(libAvatar).includes("has-image"));
check("精灵库卡片 img 指向 peticon/7666.png",
  firstImage(libAvatar) && String(firstImage(libAvatar).getAttribute("src")).includes("peticon/7666.png"));
eq("刷新后搜索条件保留", handle.filter.text, "灵");
// 翻页状态：切到第 2 页再 refresh（头像补齐会触发 refresh），页码不许被重置回第 1 页
handle.filter.page = 1;
handle.refresh();
eq("刷新前把页码切到第 2 页", handle.filter.page, 1);
eq("第 2 页是 5 只（25 只 / 每页 20）", avatarNodes(libBox).length, 5);
handle.refresh();
eq("再刷新一次页码保留（没有被重置回第 1 页）", handle.filter.page, 1);
eq("再刷新一次这一页还是 5 只（分页没乱）", avatarNodes(libBox).length, 5);

// ---------------------------------------------------------------- 5) 退订：页面切走后不再重绘
const gone = new StubElement("div");
gone.isConnected = false;
let goneRedraws = 0;
gone.replaceChildren(grid.renderGrid(0, side, { size: "small", names: NAMES, meta: {} }));
avatarSync.onPageManifestReload(gone, () => { goneRedraws += 1; });
fetchQueue = [fixture([1001, 1002, 7666])];
await assets.reloadManifest();
eq("容器已离开文档 → 不重绘", goneRedraws, 0);
fetchQueue = [fixture([1001, 1002, 7666])];
await assets.reloadManifest();
eq("离开文档后自动退订（第二次也不重绘）", goneRedraws, 0);

// ---------------------------------------------------------------- 收尾
const failed = results.filter((item) => !item.ok);
for (const item of failed) console.error("失败：" + item.name + (item.why ? "　" + item.why : ""));
console.log("布阵/精灵库无刷新换图自检：通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
