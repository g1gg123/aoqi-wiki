// Codex 第五点验收修复：F12（路由过期视图）与 F01（PVP 代码随 formation 同步）的行为自检。
// 由 tests/sim/test_fifth_review_frontend_fixes.py 调用；也可单独运行：
//   node web/js/sim/fix.selftest.mjs
// 退出码 0 = 全部通过（断言的是**修复后的期望行为**）。
import fs from "node:fs";
import path from "node:path";
import { fileURLToPath, pathToFileURL } from "node:url";

const here = path.dirname(fileURLToPath(import.meta.url));
const SIM_DIR = here;                       // web/js/sim
const WEB_DIR = path.resolve(here, "..", "..");

const results = [];
const assert = (cond, why) => { if (!cond) throw new Error(why); };
async function check(name, fn) {
  try {
    await fn();
    results.push({ name, ok: true });
  } catch (err) {
    results.push({ name, ok: false, why: err && err.message ? err.message : String(err) });
  }
}

// ---------------------------------------------------------------- F12 路由
const source = fs.readFileSync(path.join(WEB_DIR, "js", "main.js"), "utf8");
const start = source.indexOf("let routeToken = 0;");
const end = source.indexOf("\nwindow.", start);
assert(start >= 0 && end > start, "main.js 里找不到 routeToken 段（结构变了就更新本脚本）");

function routeHarness() {
  const app = { contents: [], replaceChildren(...items) { this.contents = items; } };
  const document = {
    getElementById() { return app; },
    createElement() { return { children: [], replaceChildren(...items) { this.children = items; } }; },
  };
  const location = { hash: "#/old" };
  const pending = {};
  const PAGES = {
    old: { render: async (target) => { await new Promise((r) => { pending.old = r; }); target.replaceChildren("old"); } },
    current: { render: async (target) => { target.replaceChildren("current"); } },
  };
  const route = new Function("document", "location", "showError", "PAGES",
    source.slice(start, end) + "\nreturn route;")(document, location, () => {}, PAGES);
  return { route, app, location, pending };
}

const side = await import(pathToFileURL(path.join(SIM_DIR, "side.js")).href);
await import(pathToFileURL(path.join(SIM_DIR, "store.js")).href);

await check("F12 过期视图不能清空新页面", async () => {
  const h = routeHarness();
  const oldTurn = h.route();                 // 旧页面卡在 render 里
  h.location.hash = "#/current";
  await h.route();                           // 新页面渲染完成
  const afterNew = JSON.stringify(h.app.contents.map((b) => b.children));
  assert(afterNew.includes("current"), "新页面没有渲染出来：" + afterNew);
  h.pending.old();                           // 旧页面这时才返回
  await oldTurn;
  const afterOld = JSON.stringify(h.app.contents.map((b) => b.children));
  assert(afterOld === afterNew, "旧页面把新页面清掉了：" + afterOld);
});

// ------------------------------------------------- F01 PVP 代码镜像 formation
await check("F01 编码器产出合法阵型代码", () => {
  const code = side.encodeFormation({ ps: [{ p: 0, r: 7505 }], sc: { h: { i: 306260 } } });
  assert(typeof code === "string" && code.startsWith("AQ") && code.endsWith("LEGEND"), "编码器输出不像阵型代码：" + code);
});

await check("F01 移动后 pvp.code 随 formation 更新", () => {
  const before = side.normalizeSide({
    formation: { ps: [{ p: 0, r: 100 }], sc: {} },
    pvp: { code: "saved-code" },
    extras: { p0: { panel_override: { 强化之力: 10 } } },
  });
  const next = side.applyDrop(before, 1, { kind: "cell", team: 0, slot: 0, role: "main" }, { team: 0 }).side;
  assert(next.formation.ps[0].p === 1, "移动没有改格号");
  assert(next.extras.p1, "移动没有迁移 extras");
  const synced = side.syncPvpCode(next);
  assert(synced.pvp.code !== "saved-code", "pvp.code 还是旧代码");
  assert(synced.pvp.code === side.encodeFormation(next.formation), "pvp.code 不等于当前 formation 的编码");
  assert(synced.formation.ps[0].p === 1, "同步后 formation 被改了");
});

await check("F01 没有 pvp 的一方不会被凭空加 code", () => {
  const right = side.normalizeSide({ formation: { ps: [{ p: 0, r: 100 }], sc: {} },
                                     pvp: { pcap: "a.pcapng", uid: 7 } });
  const synced = side.syncPvpCode(right);
  assert(synced.pvp.code === undefined, "对手那一方不该出现 code");
});

await check("F01 真实代码导入后保留阵型加成 a（并同步到 affix）", () => {
  // 真实阵型代码里 `a` 是阵型加成档位、`i` 是保留字段；以前 normalizeSide 只留 ps/sc，
  // 导入后加成被丢掉（首页显示「无加成」、运行 affix=0）。
  const raw = { formation: { ps: [{ p: 0, r: 100 }], sc: {}, a: 6, i: 17 }, pvp: { code: "" } };
  const side2 = side.normalizeSide(raw);
  assert(side2.formation.a === 6, "formation.a 被丢掉了");
  assert(side2.formation.i === 17, "formation.i 被丢掉了");
  assert(side2.affix === 6, "没有按代码的档位初始化 affix");
  // 编码必须逐字带上 a 与 i（由 pytest 用后端 encode 对照，这里是前置自检）
  const text = side.formationText(side2.formation);
  assert(text.indexOf("a6") >= 0 && text.indexOf("i17") >= 0, "紧凑文本里没有 a6/i17：" + text);
});

// ------------------------------- F01 前后端编码逐字一致（由 pytest 传入真实用例）
// 后端用 aoqi_client.formation_code.encode 生成期望值；前端必须给出完全相同的字符串，
// 否则镜像出来的 pvp.code 后端解不开（曾经：数组收尾多一个 `}`、键顺序被打乱 → 400）。
// 用法：node web/js/sim/fix.selftest.mjs --parity '<JSON: [{name, formation, expect}]>'
const parityIndex = process.argv.indexOf("--parity");
if (parityIndex >= 0 && process.argv[parityIndex + 1]) {
  const cases = JSON.parse(process.argv[parityIndex + 1]);
  for (const item of cases) {
    await check("F01 前后端编码一致｜" + item.name, () => {
      const got = side.encodeFormation(item.formation);
      assert(got === item.expect, "前端 " + got + " ≠ 后端 " + item.expect);
    });
  }
}

const failed = results.filter((r) => !r.ok);
for (const r of results) console.log((r.ok ? "通过 " : "失败 ") + r.name + (r.ok ? "" : "｜" + r.why));
console.log("通过 " + (results.length - failed.length) + "/" + results.length);
process.exit(failed.length ? 1 : 0);
