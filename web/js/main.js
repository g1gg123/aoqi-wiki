// hash 路由：#/、#/run?run=…、#/compare?a=…&b=…、#/replay?path=…&module=…、
// #/sim、#/sim/edit?side=0|1、#/sim/result?run=…
import * as runs from "./runs.js";
import * as overview from "./overview.js";
import * as compare from "./compare.js";
import * as replayPage from "./replay.js";
import * as simHome from "./sim/home.js";
import * as simEditor from "./sim/editor.js";
import * as simResult from "./sim/result.js";
import { showError } from "./util.js";

const PAGES = { "": runs, "run": overview, "compare": compare, "replay": replayPage,
  "sim": simHome, "sim/edit": simEditor, "sim/result": simResult };

// 视图序号：route() 先清空 #app 再 await render；如果上一个视图的 render 还没结束就切了 hash，
// 它回来时会继续往同一个 #app 追加自己的 DOM（两页叠影）。用自增序号把过期视图丢弃。
let viewToken = 0;

async function route() {
  const app = document.getElementById("app");
  const hash = location.hash.replace(/^#\/?/, "");
  const [name, query] = hash.split("?");
  const page = PAGES[name || ""];
  const token = ++viewToken;
  app.replaceChildren();
  if (!page) { showError(app, "未知页面：" + name); return; }
  try {
    await page.render(app, new URLSearchParams(query || ""));
    if (token !== viewToken) {
      app.replaceChildren();          // 过期视图：清掉它刚写进去的节点，不显示半页内容
      return;
    }
  } catch (err) {
    if (token !== viewToken) return;  // 过期视图的错误也不报，避免盖住当前页
    console.error(err);
    showError(app, err);
  }
}

window.addEventListener("hashchange", route);
route();
