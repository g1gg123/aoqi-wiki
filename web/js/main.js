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

async function route() {
  const app = document.getElementById("app");
  const hash = location.hash.replace(/^#\/?/, "");
  const [name, query] = hash.split("?");
  const page = PAGES[name || ""];
  app.replaceChildren();
  if (!page) { showError(app, "未知页面：" + name); return; }
  try {
    await page.render(app, new URLSearchParams(query || ""));
  } catch (err) {
    console.error(err);
    showError(app, err);
  }
}

window.addEventListener("hashchange", route);
route();
