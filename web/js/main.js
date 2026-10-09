// hash 路由：#/、#/run?run=…、#/compare?a=…&b=…、#/replay?path=…&module=…
import * as runs from "./runs.js";
import * as overview from "./overview.js";
import * as compare from "./compare.js";
import * as replayPage from "./replay.js";
import { showError } from "./util.js";

const PAGES = { "": runs, "run": overview, "compare": compare, "replay": replayPage };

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
