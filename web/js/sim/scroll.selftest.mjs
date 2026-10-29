#!/usr/bin/env node
// 配置弹窗滚动保持助手（web/js/sim/scroll.js）的自检：
// 重绘内容真的换了，但 .sim-modal 的 scrollTop 不被重置；无弹窗/新弹窗不继承旧位置。
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const load = (name) => import(pathToFileURL(path.join(here, name)).href);

class StubNode {
  constructor(tag) {
    this.tagName = String(tag || "div").toUpperCase();
    this.className = "";
    this.childNodes = [];
    this.parentNode = null;
    this.scrollTop = 0;
  }
  append(...children) {
    for (const child of children) {
      if (child && typeof child === "object") child.parentNode = this;
      this.childNodes.push(child);
    }
  }
  replaceChildren(...children) {
    for (const child of this.childNodes) if (child && typeof child === "object") child.parentNode = null;
    this.childNodes = [];
    this.append(...children);
  }
  closest(selector) {
    const want = String(selector || "").replace(/^\./, "");
    let node = this;
    while (node) {
      if (node.className && node.className.split(/\s+/).includes(want)) return node;
      node = node.parentNode;
    }
    return null;
  }
}

const results = [];
function check(name, fn) {
  try { fn(); results.push({ name, ok: true }); }
  catch (err) { results.push({ name, ok: false, why: (err && err.message) || String(err) }); }
}
function assert(cond, why) { if (!cond) throw new Error(why); }

const { withPreservedScroll, preserveScroll } = await load("scroll.js");

check("重绘后恢复 .sim-modal 的 scrollTop，且返回 redraw 的结果", () => {
  const modal = new StubNode("div"); modal.className = "sim-modal"; modal.scrollTop = 640;
  const body = new StubNode("div"); modal.append(body);
  const newNode = new StubNode("section");
  const result = withPreservedScroll(body, () => {
    body.replaceChildren(newNode);
    return 42;
  });
  assert(result === 42, "返回值没透传");
  assert(body.childNodes[0] === newNode, "重绘内容没有真的替换");
  assert(modal.scrollTop === 640, "modal.scrollTop 被重置成 " + modal.scrollTop);
});

check("无 .sim-modal 时照常执行 redraw，不抛错", () => {
  const body = new StubNode("div");
  let called = false;
  const result = withPreservedScroll(body, () => { called = true; return "ok"; });
  assert(called && result === "ok", "无弹窗时没有执行 redraw");
});

check("新弹窗初始 scrollTop=0，不继承旧面板的位置", () => {
  const oldModal = new StubNode("div"); oldModal.className = "sim-modal"; oldModal.scrollTop = 900;
  const oldBody = new StubNode("div"); oldModal.append(oldBody);
  withPreservedScroll(oldBody, () => oldBody.replaceChildren(new StubNode("p")));
  const freshModal = new StubNode("div"); freshModal.className = "sim-modal";
  const freshBody = new StubNode("div"); freshModal.append(freshBody);
  withPreservedScroll(freshBody, () => freshBody.replaceChildren(new StubNode("p")));
  assert(freshModal.scrollTop === 0, "新弹窗继承了旧位置：" + freshModal.scrollTop);
  assert(oldModal.scrollTop === 900, "旧弹窗被新面板影响");
});

check("redraw 抛错也先把滚动位置恢复回旧值", () => {
  const modal = new StubNode("div"); modal.className = "sim-modal"; modal.scrollTop = 320;
  const body = new StubNode("div"); modal.append(body);
  let thrown = null;
  try {
    withPreservedScroll(body, () => { throw new Error("模拟重绘失败"); });
  } catch (err) { thrown = err; }
  assert(thrown && /模拟重绘失败/.test(thrown.message), "错误没有继续抛出");
  assert(modal.scrollTop === 320, "失败后滚动位置没恢复：" + modal.scrollTop);
});

check("preserveScroll 与 withPreservedScroll 是同一实现", () => {
  assert(preserveScroll === withPreservedScroll, "别名不一致");
});

const failed = results.filter((r) => !r.ok);
for (const r of failed) console.log("失败：" + r.name + (r.why ? "　" + r.why : ""));
console.log("scroll.selftest：" + (results.length - failed.length) + "/" + results.length + " 通过");
process.exitCode = failed.length ? 1 : 0;
