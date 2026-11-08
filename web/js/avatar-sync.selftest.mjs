#!/usr/bin/env node
// 新精灵头像「自动检查 + 后台补齐 + 无刷新换图」的前端自检（web/js/avatar-sync.js）。
//
// 覆盖：checkReasons/autoDecision 与后端同口径（含 16 组组合）、reloadManifest 的 added/removed 与全局事件、
// maybeStart 的自动触发条件（含 AOQI_AVATAR_AUTO_SYNC=0 时 auto.enabled=false 不发 POST）、
// banner 的三态中文文案、poll 完成后的换图链路、onPageManifestReload 的退订。
// 全部 DOM / window / fetch 都是桩，**不联网、不连后端、不建定时器**（maybeStart 一律传 poll:false）。
//   node web/js/avatar-sync.selftest.mjs      退出码 0 = 全部通过
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));

// ---------------------------------------------------------------- 最小 DOM / window 桩
// 只实现 util.el / assets.js / avatar-sync.js 用到的那一小撮 API（与 assets.selftest.mjs 同一写法）。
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

// fetch 桩：按队列喂 manifest 文本（自检不联网）；队列空了给空对象。
let fetchQueue = [];
globalThis.fetch = async () => {
  const data = fetchQueue.length ? fetchQueue.shift() : {};
  return { ok: true, status: 200, text: async () => JSON.stringify(data) };
};

const load = (name) => import(pathToFileURL(path.join(here, name)).href);
const assets = await load("assets.js");
const sync = await load("avatar-sync.js");

// ---------------------------------------------------------------- 断言脚手架
const results = [];
const check = (name, ok, extra) => results.push({ name, ok: !!ok, why: ok ? "" : String(extra === undefined ? "" : extra) });
const eq = (name, actual, expected) => check(name, JSON.stringify(actual) === JSON.stringify(expected),
  "实际 " + JSON.stringify(actual) + " 期望 " + JSON.stringify(expected));
const contains = (name, text, needle) => check(name, String(text || "").includes(needle),
  "「" + text + "」里没有「" + needle + "」");

// ---------------------------------------------------------------- 夹具 manifest
const SHA = "0123456789abcdef".repeat(4);
const OLD_NAME = "versiondata~20261022525617420.swf";
const NEW_NAME = "versiondata~20261105868999480.swf";
const icon = (race) => ({ rel: "peticon/" + race + ".png", kind: "icon", sha256: SHA,
  width: 60, height: 60, race_id: race });
function fixture(races, extra) {
  const index = {};
  const files = {};
  for (const race of races) {
    index[String(race)] = "peticon/" + race + ".png";
    files[String(race)] = icon(race);
  }
  return Object.assign({
    schema: 1,
    generated_at: "2026-10-29T15:31:16+0800",
    files: Object.assign({}, index),
    peticon: {
      schema: "aoqi/flash-avatars/1", status: "partial",
      generated_at: "2026-10-29T15:31:16+0800", generator: "tools/fetch_flash_avatars.py",
      index, files, missing: [], superseded: {}, orphan_icons: [],
      source: { manifest_name: OLD_NAME }, render: { scale: 4 },
    },
  }, extra || {});
}

// ---------------------------------------------------------------- checkReasons（与后端同口径）
eq("没有 manifest → 一条「还没有头像清单」", sync.checkReasons({ manifest: null }),
  ["还没有头像清单（manifest.json 读不到）：需要跑一次补齐"]);
{
  const status = { manifest: { manifest_name: OLD_NAME, status: "partial" },
    local: { versiondata: NEW_NAME, versiondata_is_newer: true }, report: null };
  const reasons = sync.checkReasons(status);
  eq("本地清单更新 → 一条「本地官方清单比头像清单新」", reasons.length, 1);
  contains("本地清单更新：文案带两个版本名", reasons[0], OLD_NAME + " → " + NEW_NAME);
}
{
  const status = { manifest: { manifest_name: OLD_NAME },
    local: { versiondata: OLD_NAME, versiondata_is_newer: false }, report: null };
  eq("清单一致且没跑过检查 → 一条「还没跑过检查」", sync.checkReasons(status), ["还没跑过检查"]);
  const partial = { manifest: { manifest_name: OLD_NAME, status: "partial" },
    local: { versiondata: OLD_NAME, versiondata_is_newer: false }, report: null };
  eq("status=partial 不当门禁（只算「没跑过检查」一条）", sync.checkReasons(partial).length, 1);
}
{
  const status = { manifest: { manifest_name: OLD_NAME },
    local: { versiondata: OLD_NAME, versiondata_is_newer: false },
    report: { exit_code: 3, verdict: { new_candidates: 23 } } };
  const reasons = sync.checkReasons(status);
  eq("上次检查有 23 只新精灵但失败 → 一条原因", reasons.length, 1);
  contains("失败原因带只数与退出码", reasons[0], "23 只新精灵但没补齐（退出码 3）");
}
{
  const status = { manifest: { manifest_name: OLD_NAME },
    local: { versiondata: OLD_NAME, versiondata_is_newer: false },
    report: { exit_code: 0, verdict: { new_candidates: 0 } } };
  eq("上次检查成功且没有新精灵 → 不触发", sync.checkReasons(status), []);
  const failedNoNew = { manifest: { manifest_name: OLD_NAME },
    local: { versiondata: OLD_NAME, versiondata_is_newer: false },
    report: { exit_code: 0, verdict: { new_candidates: 23 } } };
  eq("上次补齐成功（exit 0）→ 不触发", sync.checkReasons(failedNoNew), []);
}

// ---------------------------------------------------------------- autoDecision（16 组取样）
{
  const base = { manifest: { manifest_name: OLD_NAME }, local: { versiondata: NEW_NAME, versiondata_is_newer: true },
    report: null };
  let mismatches = 0;
  const samples = [];
  for (const enabled of [true, false]) {
    for (const jar of [true, false]) {
      for (const running of [true, false]) {
        for (const cooled of [true, false]) {
          const status = Object.assign({}, base, {
            renderer: { jar },
            job: running ? { job_id: "j1", state: "运行中" } : { job_id: "j0", state: "已结束" },
            cooldown: { active: cooled },
          });
          const decision = sync.autoDecision(status, enabled);
          const expected = enabled && jar && !running && !cooled;
          samples.push(expected);
          if (decision.should_start !== expected) mismatches += 1;
        }
      }
    }
  }
  eq("autoDecision 16 组组合与公式一致", mismatches, 0);
  eq("autoDecision 取样共 16 组", samples.length, 16);
}
{
  const decision = sync.autoDecision({ manifest: null, renderer: { jar: true } }, true);
  eq("autoDecision：没有清单也给出中文原因", decision.reasons.length, 1);
  check("autoDecision：没有清单 + FFDec 可用时 should_start 为 true（清单缺失就是要补）", decision.should_start);
  const off = sync.autoDecision({ manifest: null, renderer: { jar: true } }, false);
  eq("autoDecision：enabled=false 时 should_start=false", off.should_start, false);
  const noJar = sync.autoDecision({ manifest: null, renderer: { jar: false } }, true);
  eq("autoDecision：没有 ffdec.jar 时 should_start=false", noJar.should_start, false);
}

// ---------------------------------------------------------------- reloadManifest（added/removed/index/事件）
{
  fetchQueue = [fixture([1001, 1002])];
  const first = await assets.loadManifest({ reload: true });
  check("初始 manifest 可用", first.available);
  const seen = [];
  const off = assets.onManifestReload((event) => seen.push(event.detail));
  fetchQueue = [fixture([1001, 1002, 7666, 7667])];
  const detail = await assets.reloadManifest();
  eq("reloadManifest：added 是新增的 raceId 字符串数组", detail.added.sort(), ["7666", "7667"]);
  eq("reloadManifest：removed 为空", detail.removed, []);
  eq("reloadManifest：index 变成 4", detail.index, 4);
  eq("reloadManifest：派发了一次全局事件并带同一份 detail", seen.length, 1);
  eq("事件 detail 的 added 与返回值一致", seen[0] && seen[0].added.sort(), ["7666", "7667"]);
  check("新精灵的头像条目通过 isVerifiedAvatarRel（t2 口径不变）",
    assets.isVerifiedAvatarRel(assets.getManifest(), "peticon/7666.png"));
  fetchQueue = [fixture([1001])];
  const back = await assets.reloadManifest();
  eq("reloadManifest：少了的条目进 removed", back.removed.sort(), ["1002", "7666", "7667"].sort());
  off();
  const before = seen.length;
  fetchQueue = [fixture([1001])];
  await assets.reloadManifest();
  eq("onManifestReload 退订后不再收到事件", seen.length, before);
  // 让后续用例的 current 回到 2 只
  fetchQueue = [fixture([1001, 1002])];
  await assets.reloadManifest();
}

// ---------------------------------------------------------------- maybeStart（自动触发条件）
function fakeApi(statusBody, calls) {
  const recorder = calls || { status: 0, start: 0, startBody: null };
  return {
    recorder,
    api: {
      avatarStatus: async () => { recorder.status += 1; return statusBody; },
      avatarSyncStart: async (body) => {
        recorder.start += 1; recorder.startBody = body;
        return { job_id: "20261108-201500", state: "运行中" };
      },
    },
  };
}
function memoryStorage() {
  const map = new Map();
  return { getItem: (k) => (map.has(k) ? map.get(k) : null), setItem: (k, v) => map.set(k, String(v)), map };
}

// 满足条件的 status：有缺口 + FFDec 可用 + 不在冷却 + 无任务
const GAP_STATUS = {
  manifest: { manifest_name: OLD_NAME, status: "partial" },
  local: { versiondata: NEW_NAME, versiondata_is_newer: true },
  renderer: { jar: true, ffdec_dir: "tmp/ffdec" },
  cooldown: { active: false, hours: 6 },
  report: null,
  job: null,
  auto: { should_start: true, enabled: true, renderer: true, running: false,
    reasons: ["本地官方清单比头像清单新"], cooldown: { active: false, hours: 6 } },
};
{
  sync.resetForTests();
  const { api, recorder } = fakeApi(GAP_STATUS);
  const store = memoryStorage();
  const result = await sync.maybeStart({ api, storage: store, poll: false });
  eq("maybeStart：满足条件 → 起一次", result.started, true);
  eq("maybeStart：POST 一次 start", recorder.start, 1);
  eq("maybeStart：自动触发传 force=false", recorder.startBody, { force: false });
  eq("maybeStart：成功后写入 sessionStorage 去重键", store.getItem(sync.TRIED_KEY), "1");
  const again = await sync.maybeStart({ api, storage: store, poll: false });
  eq("maybeStart：同一页面第二次不再起（模块去重）", again.started, false);
  eq("maybeStart：第二次也不再 POST", recorder.start, 1);
}
{
  sync.resetForTests();
  const { api, recorder } = fakeApi(GAP_STATUS);
  const store = memoryStorage();
  store.setItem(sync.TRIED_KEY, "1");                  // 模拟同一标签页已经触发过
  const result = await sync.maybeStart({ api, storage: store, poll: false });
  eq("maybeStart：sessionStorage 已试过 → 不再起", result.started, false);
  eq("maybeStart：已试过就不 POST", recorder.start, 0);
}
{
  sync.resetForTests();
  const offStatus = Object.assign({}, GAP_STATUS, {
    auto: { should_start: false, enabled: false, renderer: true, running: false,
      reasons: ["本地官方清单比头像清单新"] },
  });
  const { api, recorder } = fakeApi(offStatus);
  const result = await sync.maybeStart({ api, storage: memoryStorage(), poll: false });
  eq("maybeStart：AOQI_AVATAR_AUTO_SYNC=0（auto.enabled=false）→ 不发 POST", recorder.start, 0);
  eq("maybeStart：关闭时不报 started", result.started, false);
}
{
  sync.resetForTests();
  const noRenderer = Object.assign({}, GAP_STATUS, {
    renderer: { jar: false },
    auto: { should_start: false, enabled: true, renderer: false, running: false, reasons: ["x"] },
  });
  const { api, recorder } = fakeApi(noRenderer);
  await sync.maybeStart({ api, storage: memoryStorage(), poll: false });
  eq("maybeStart：没有 ffdec.jar → 不发 POST", recorder.start, 0);
}
{
  sync.resetForTests();
  const broken = { avatarStatus: async () => { throw new Error("连不上"); } };
  const result = await sync.maybeStart({ api: broken, storage: memoryStorage(), poll: false });
  eq("maybeStart：接口失败不抛错，返回 error", result.error && result.error.message, "连不上");
  eq("maybeStart：接口失败时 status 为 null", result.status, null);
}
{
  sync.resetForTests();
  const runningStatus = Object.assign({}, GAP_STATUS, {
    job: { job_id: "j9", state: "运行中" },
    auto: { should_start: false, enabled: true, renderer: true, running: true, reasons: ["x"] },
  });
  const { api, recorder } = fakeApi(runningStatus);
  const result = await sync.maybeStart({ api, storage: memoryStorage(), poll: false });
  eq("maybeStart：已有任务在跑 → 不再 POST", recorder.start, 0);
  eq("maybeStart：有任务在跑时 job 返回任务", result.job && result.job.job_id, "j9");
}

// ---------------------------------------------------------------- banner（三态中文文案）
{
  const busy = sync.banner(null, { job: { job_id: "j1", state: "运行中",
    progress: { stage: "render", done: 3, total: 7 } } });
  contains("banner 同步中文案带进度", busy.textContent, "正在后台补齐头像（3/7）");
  contains("banner 同步中文案提示不用刷新", busy.textContent, "这一页不用刷新");
  contains("banner 同步中类名 is-busy", busy.className, "is-busy");
  const noTotal = sync.banner(null, { job: { job_id: "j1", state: "运行中", progress: { stage: "parse" } } });
  contains("banner 检查阶段没有总数时给「正在后台检查」", noTotal.textContent, "正在后台检查新精灵头像");
}
{
  const failed = sync.banner(null, { job: { job_id: "j2", state: "失败", exit_code: 3,
    error: "渲染 2 份失败" }, cooldown: { hours: 6 } });
  contains("banner 失败文案带原因", failed.textContent, "补齐头像失败：渲染 2 份失败");
  contains("banner 失败文案带退出码", failed.textContent, "退出码 3");
  contains("banner 失败文案带重试小时数", failed.textContent, "6 小时后自动重试");
  contains("banner 失败类名 is-error", failed.className, "is-error");
  const link = failed.childNodes.find((n) => n instanceof StubNode && n.tagName === "A");
  check("banner 失败时给「查看日志」链接到 #/data", link && link.getAttribute("href") === "#/data");
}
{
  const done = sync.banner(null, { job: { job_id: "j3", state: "已结束", exit_code: 0 } },
    { done: { rendered: 22, new_candidates: 23 } });
  contains("banner 完成文案带补齐张数", done.textContent, "已补齐 22 张头像");
  contains("banner 完成文案带新增只数", done.textContent, "（新增 23 只精灵）");
  contains("banner 完成文案说就地换图", done.textContent, "已就地换图");
  contains("banner 完成类名 is-done", done.className, "is-done");
  const nothing = sync.banner(null, { job: { job_id: "j4", state: "已结束", exit_code: 0 } },
    { done: { rendered: 0, new_candidates: 0 } });
  contains("banner 完成但没有新图 → 「检查完成：没有新精灵」", nothing.textContent, "检查完成：没有新精灵");
}
{
  const off = sync.banner(null, { auto: { enabled: false } }, { showOff: true });
  contains("banner 自动关闭文案（更新数据页用 showOff 打开）", off.textContent, "自动补齐已关闭（AOQI_AVATAR_AUTO_SYNC=0）");
  eq("banner 默认不显示「自动关闭」（规格 §6：只在 #/data 出现）",
    sync.banner(null, { auto: { enabled: false } }), null);
  const quiet = sync.banner(null, { auto: { enabled: true }, job: { job_id: "j5", state: "已结束", exit_code: 0 } });
  eq("banner 没有要说的话返回 null", quiet, null);
}
{
  const root = new StubElement("div");
  const node = sync.banner(root, { job: { job_id: "j6", state: "运行中", progress: { total: 2, done: 1 } } });
  eq("banner 给了 root 就换掉它的子节点", root.childNodes.length, 1);
  check("banner 换进 root 的就是返回的那个节点", root.childNodes[0] === node);
  const cleared = sync.banner(root, { job: { job_id: "j7", state: "已结束" } });
  eq("banner 没有内容时清空 root", root.childNodes.length, 0);
  eq("banner 清空时返回 null", cleared, null);
}

// ---------------------------------------------------------------- 官方无图 / 覆盖率文案
{
  const absent = sync.absentText({ gap: { absent_race_ids: [5648, 5650], absent_race_total: 9 } });
  contains("absentText 列出官方确实没有的 raceId", absent, "5648、5650");
  contains("absentText 说明不是没检查到", absent, "不是没检查到");
  contains("absentText 带总数", absent, "共 9 只");
  eq("absentText 没有缺口时返回 null", sync.absentText({ gap: { known: false } }), null);
  const coverage = sync.coverageText({ manifest: { index: 1840, candidates: 1849,
    generated_at: "2026-10-29T15:31:16+0800" } });
  contains("coverageText 带覆盖率", coverage, "1840/1849");
  contains("coverageText 带百分比", coverage, "99.5%");
  contains("coverageText 带清单生成时间", coverage, "2026-10-29T15:31:16+0800");
  contains("coverageText 没有清单时说明读不到", sync.coverageText({ manifest: null }), "还没有头像清单");
}

// ---------------------------------------------------------------- onPageManifestReload（监听与退订）
{
  let redrawn = 0;
  const page = new StubElement("div");
  const off = sync.onPageManifestReload(page, () => { redrawn += 1; });
  globalThis.window.dispatchEvent(new StubCustomEvent(assets.MANIFEST_EVENT, { detail: null }));
  eq("onPageManifestReload：收到事件就重绘一次", redrawn, 1);
  off();
  globalThis.window.dispatchEvent(new StubCustomEvent(assets.MANIFEST_EVENT, { detail: null }));
  eq("onPageManifestReload：退订后不再重绘", redrawn, 1);

  let redrawn2 = 0;
  const gone = new StubElement("div");
  gone.isConnected = false;                             // 页面已经切走（节点不在文档里）
  sync.onPageManifestReload(gone, () => { redrawn2 += 1; });
  globalThis.window.dispatchEvent(new StubCustomEvent(assets.MANIFEST_EVENT, { detail: null }));
  eq("onPageManifestReload：容器已离开文档时不重绘", redrawn2, 0);
  globalThis.window.dispatchEvent(new StubCustomEvent(assets.MANIFEST_EVENT, { detail: null }));
  eq("onPageManifestReload：离开文档后自动退订（第二次也不重绘）", redrawn2, 0);
}

// ---------------------------------------------------------------- poll（完成后换图链路）
{
  sync.resetForTests();
  const ticks = [];
  let state = "running";
  const fake = {
    avatarSync: async () => (state === "running"
      ? { job_id: "j8", state: "运行中", progress: { stage: "render", done: 1, total: 2 } }
      : { job_id: "j8", state: "已结束", exit_code: 0 }),
    avatarStatus: async () => ({ gap: { known: true, rendered: 22, new_candidates: 23 } }),
  };
  fetchQueue = [fixture([1001, 1002, 7666])];
  const during = await sync.poll((job) => ticks.push(job.state), { api: fake });
  eq("poll：还在跑时返回 null", during, null);
  eq("poll：每拍把任务交给 onTick", ticks, ["运行中"]);
  state = "done";
  fetchQueue = [fixture([1001, 1002, 7666])];
  const finished = await sync.poll(null, { api: fake });
  check("poll：结束后返回结果", finished && finished.job && finished.job.state === "已结束");
  eq("poll：结束后 reloadManifest 生效（新增 7666 进 added）", finished.manifest.added, ["7666"]);
  eq("poll：结束后顺带拿到报告里的补齐张数", finished.status.gap.rendered, 22);
  eq("poll：最近一次完成结果可读", sync.lastFinished() && sync.lastFinished().job.job_id, "j8");
}

// ---------------------------------------------------------------- 收尾
sync.resetForTests();
const failed = results.filter((item) => !item.ok);
for (const item of failed) console.error("失败：" + item.name + (item.why ? "　" + item.why : ""));
console.log("头像自动补齐前端自检：通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
