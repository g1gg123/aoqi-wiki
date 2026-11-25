// hash 路由：#/、#/run?run=…、#/compare?a=…&b=…、#/replay?path=…&module=…、
// #/sim、#/sim/edit?side=0|1、#/sim/result?run=…、#/arena、#/arena/stats、#/data、#/live、#/recommend
import * as runs from "./runs.js";
import * as overview from "./overview.js";
import * as compare from "./compare.js";
import * as replayPage from "./replay.js";
import * as simHome from "./sim/home.js";
import * as simEditor from "./sim/editor.js";
import * as simResult from "./sim/result.js";
import * as trialReplayHome from "./trial-replay/home.js";
import * as arenaHome from "./arena/home.js";
import * as arenaStats from "./arena/stats.js";
import * as dataHome from "./data/home.js";
import * as liveHome from "./live/home.js";
import * as pvpExportHome from "./pvp-export/home.js";
import * as recommendHome from "./recommend/home.js";
import * as trialReplayStudy from "./trial-replay/study.js";
import * as avatarSync from "./avatar-sync.js";
import { showError } from "./util.js";
import { loadManifest } from "./assets.js";

const PAGES = { "": runs, "run": overview, "compare": compare, "replay": replayPage,
  "sim": simHome, "sim/edit": simEditor, "sim/result": simResult,
  "trial-replay": trialReplayHome, "trial-replay/study": trialReplayStudy,
  "arena": arenaHome, "arena/stats": arenaStats, "data": dataHome, "live": liveHome,
  "recommend": recommendHome, "pvp-export": pvpExportHome };

// 顶栏导航高亮用的页名（子页面归到它的主入口）
const NAV_OF = { "": "", "run": "", "compare": "", "replay": "", "sim": "sim",
  "trial-replay": "trial-replay", "arena": "arena", "data": "data", "live": "live",
  "recommend": "recommend", "pvp-export": "pvp-export" };

// 视图序号：只有最后一次 route() 的结果才允许出现在 #app 里。
// 每个视图渲染进**自己的容器**，所以过期视图（异步 render 还没结束就切了 hash）
// 只能清空自己的容器，绝不能动已经渲染好的新页面（Codex 验收 F12）。
let routeToken = 0;

function markNav(base) {
  if (typeof document === "undefined" || !document.querySelectorAll) return;
  const active = NAV_OF[base.split("/")[0]] ?? "";
  for (const link of document.querySelectorAll(".topnav a")) {
    const href = String(link.getAttribute("href") || "").replace(/^#\/?/, "");
    link.classList.toggle("active", href === active);
    if (href === active) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
}

async function route() {
  const app = document.getElementById("app");
  const hash = location.hash.replace(/^#\/?/, "");
  const [name, query] = hash.split("?");
  const page = PAGES[name || ""];
  const token = ++routeToken;
  const box = document.createElement("div");
  app.replaceChildren(box);
  markNav(name || "");
  if (!page) { showError(box, "未知页面：" + name); return; }
  try {
    await page.render(box, new URLSearchParams(query || ""));
    if (token !== routeToken) {
      box.replaceChildren();          // 过期视图：只清自己的容器，不碰当前页
      return;
    }
    // 首页只**触发**一次头像检查（不显示状态行，避免噪声；布阵页/更新数据页各自显示并重绘）
    if (!name) avatarSync.maybeStart().catch(() => {});
  } catch (err) {
    if (token !== routeToken) return;  // 过期视图的错误也不报，避免盖住当前页
    console.error(err);
    showError(box, err);
  }
}

// 官方静态资源（web/assets/official/manifest.json）先读一次再渲染首屏：
// 图标/头像要同步查表，读失败也只是 available=false（全站 CSS + 文字降级），不会阻断页面。
window.addEventListener("hashchange", route);
loadManifest().catch(() => null).then(route);
