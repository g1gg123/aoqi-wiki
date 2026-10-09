# 试用模拟器第 2 批（前端）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **本计划的执行者是 DeepSeek Harness**：按任务顺序做；每个任务做完跑 Python 全量测试，并在浏览器打开该任务的自检页/页面核对；**不要提交**；全部完成后汇报改动清单、测试结果、浏览器核对结果、与计划不一致处、已知未完成项。

**Goal:** 在现有本地网页里加「试用模拟」：像游戏精灵试用那样左右布阵、开关场景规则，调用第 1 批的后端批量运行并展示统计与逐场回放。

**Architecture:** 纯前端（原生 ES 模块），放在 `web/js/sim/`；后端接口第 1 批已实现（`aoqi_sim/webserver.py`），本批只给 `/api/catalog` 补两个字段。一方阵容的数据结构（Side）与后端完全一致，所有对 Side 的修改集中在纯函数模块 `side.js`（有浏览器自检页）。当前编辑中的双方阵容放在 `store.js`（内存 + `localStorage` 镜像）。回放复用查看器的 `mountReplay`。

**Tech Stack:** 原生 HTML/CSS/JS（ES2017 模块）、现有 `web/js/util.js`/`api.js`；Python 3.8 标准库 + pytest（仅后端小改动与静态文件测试）。

**Spec:** `docs/superpowers/specs/2026-10-09-trial-simulator-design.md`（第三节「布阵」以 2026-10-09 修正后的结构为准；第四节接口；第六节前端）

## Global Constraints

- 只用原生 HTML/CSS/JS 与 Python 标准库；不引入第三方库、不用 CDN、不需要构建、不访问外网。
- 界面文字、代码注释、报错一律**简体中文**。
- Python 改动兼容 3.8。
- **禁止读取 `capture/`、`output/`；不联网；不要 git 提交。** 只在分配的工作树里改。
- DOM 的 `append`/`replaceChildren` 会把 `null` 插成文字「null」：传参前用 `.filter(Boolean)` 滤掉，或用 `util.el`（它会跳过 null）。
- `localStorage` 读写一律 `try/catch`，失败时照常工作（只是不记住）。
- 不改查看器已有页面的行为（`runs.js` 只加入口链接，其余文件不动）。

## Review Focus

1. **后端返回 400 带 `details` 列表**（布阵不合法：白板缺面板、人数超限、契约不在召唤表）→ 页面把每条原因逐条列出，不只显示「布阵不合法」。→ Task 2 `api.js` 的错误对象带 `details`；Task 9 结果/主界面显示；自检页覆盖。
2. **契约/召唤精灵占自己的格子、神使与主人同格**（Side 结构）→ 放契约精灵到已有主精灵的格子要拒绝并提示；删主精灵时连带删它的关联精灵和 extras。→ Task 3 `side.js` 自检用例。
3. **右阵编辑时格子镜像**（我方第 1 纵列在右、敌方第 1 纵列在左）→ 点击九宫格放精灵时格子编号要按所在阵营换算正确，导出代码后再导入回到同一格。→ Task 3 `gridSlot` 自检用例 + Task 6 浏览器核对。
4. **模拟资源加载失败（503）或背包不存在（404）** → 对应区域显示中文原因，其他功能可用。→ Task 4/8 浏览器核对（用 `--cache` 指向空目录且断网时会 503；执行者可用合成样例服务手动核对 404）。
5. **`localStorage` 不可用或存了旧格式数据** → 读取失败时用空阵容启动，不报 JS 错误。→ Task 4 `store.js` 自检用例。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `aoqi_sim/webserver.py`（改） | `_catalog` 每项加 `psychic_skill`、`hero_skill` |
| `tests/sim/test_webserver.py`（改） | catalog 新字段、sim 静态文件可访问 |
| `web/js/api.js`（改） | 新增 `postJSON` 与模拟接口封装；错误带 `details` |
| `web/js/main.js`（改） | 注册 `sim`、`sim/edit`、`sim/result` 路由 |
| `web/js/runs.js`（改） | 首页顶部加「试用模拟」入口 |
| `web/js/sim/consts.js`（新） | 属性、职业、阵型加成、关联种类等常量与名称 |
| `web/js/sim/side.js`（新） | Side 纯函数（放置、关联、extras、计数、格子换算） |
| `web/js/sim/side.selftest.html`（新） | side.js 浏览器自检 |
| `web/js/sim/store.js`（新） | 当前双方阵容、场景、批量参数；内存 + localStorage |
| `web/js/sim/store.selftest.html`（新） | store.js 自检（含 localStorage 坏数据） |
| `web/js/sim/grid.js`（新） | 3×3 布阵格子渲染（主界面小格、编辑器大格共用） |
| `web/js/sim/home.js`（新） | 试用主界面 `#/sim` |
| `web/js/sim/library.js`（新） | 精灵库（搜索、筛选、翻页） |
| `web/js/sim/editor.js`（新） | 布阵器 `#/sim/edit?side=0|1` |
| `web/js/sim/unit.js`（新） | 精灵 / 白板设置面板 |
| `web/js/sim/affix.js`（新） | 加成设置弹窗 |
| `web/js/sim/pvp.js`（新） | PVP：我方代码导入、敌方抓包导入 |
| `web/js/sim/result.js`（新） | 结果页 `#/sim/result?run=` |
| `web/app.css`（改） | 新增样式（追加在文件末尾） |

---

### Task 1: catalog 补字段、新增运行汇总接口

**Files:**
- Modify: `aoqi_sim/webserver.py`（`_catalog`，约 114 行）
- Test: `tests/sim/test_webserver.py`（追加）

**Interfaces:**
- Produces:
  - `/api/catalog` 每项多两个字段：`psychic_skill`（图鉴 `psychicsSkillNo`，0 或缺失时为 `null`）、`hero_skill`（`heroSkillNo`，同上）。
  - 新接口 `GET /api/sim-summary?run=<sim/web/runs/…>`：返回该运行目录下 `summary.json` 的原样内容（即 `/api/simulate` 当时的返回体）。`run` 必须以 `sim/web/runs/` 开头并经 `webdata.resolve` 校验（否则 400）；目录或文件不存在 → 404「找不到运行结果」。

- [ ] **Step 1: 写失败测试**（追加到 `tests/sim/test_webserver.py`，沿用该文件已有的 `sim_server`、`get` 辅助函数与 `trial_src`）

```python
def test_catalog_has_psychic_and_hero_skill(tmp_path):
    def loader():
        src = trial_src()
        src["dictionary"]["6982"]["psychicsSkillNo"] = 806477
        src["dictionary"]["6982"]["heroSkillNo"] = 306486
        return src, {}
    srv, base = sim_server(tmp_path, loader=loader)
    try:
        status, _, body = get(base + "/api/catalog")
        pets = {p["race_id"]: p for p in json.loads(body)["pets"]}
        assert status == 200
        assert pets[6982]["psychic_skill"] == 806477 and pets[6982]["hero_skill"] == 306486
        assert pets[166645]["psychic_skill"] is None and pets[166645]["hero_skill"] is None
    finally:
        srv.shutdown(); srv.server_close()


def test_sim_static_files_served(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        for name in ("consts.js", "side.js", "store.js", "grid.js", "home.js", "library.js", "editor.js",
                     "unit.js", "affix.js", "pvp.js", "result.js"):
            status, ctype, _ = get(base + "/js/sim/" + name)
            assert status == 200 and "javascript" in ctype, name
    finally:
        srv.shutdown(); srv.server_close()
```

（第二个测试要到 Task 9 全部文件就位才会通过；Task 1 只要求第一个通过，第二个在 Task 9 Step 末尾复核。）

```python
def test_sim_summary_endpoint(tmp_path):
    from tests.sim.test_lineup import WB, side
    srv, base = sim_server(tmp_path)
    try:
        body = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]),
                "right": side([{"p": 4, "r": 166645}], {"p4": WB}), "n": 1, "seed": 3}
        status, data = post(base + "/api/simulate", body)
        assert status == 200
        status, _, raw = get(base + "/api/sim-summary?run=" + data["run"])
        assert status == 200 and json.loads(raw)["run"] == data["run"] and json.loads(raw)["n"] == 1
        assert get(base + "/api/sim-summary?run=regress/x")[0] == 400
        assert get(base + "/api/sim-summary?run=sim/web/runs/none")[0] == 404
    finally:
        srv.shutdown(); srv.server_close()
```

- [ ] **Step 2: 跑测试确认第一个与第三个失败**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_webserver.py -k catalog_has_psychic`
Expected: FAIL（KeyError: 'psychic_skill'）

- [ ] **Step 3: 实现**（`_catalog` 里 `pets.append({...})` 的字典加两项）

```python
def _skill_no(pet, field):
    try:
        value = int(pet.get(field) or 0)
    except (TypeError, ValueError):
        return None
    return value or None
```

```python
        pets.append({"race_id": race, "base_race_id": int(pet.get("groupRaceId") or 0) or race, "name": name,
                     "element": pet.get("attributes"), "job": pet.get("job"), "sex": pet.get("sex"),
                     "has_template5": template_key(race, dictionary) in configs,
                     "is_whiteboard": race == WHITEBOARD_RACE,
                     "psychic_skill": _skill_no(pet, "psychicsSkillNo"),
                     "hero_skill": _skill_no(pet, "heroSkillNo")})
```

`/api/sim-summary`：在 GET 路由里 `/api/sim-runs` 旁边加分支，调用新函数：

```python
def _sim_summary(root, run):
    """GET /api/sim-summary：读某次运行的 summary.json（即 /api/simulate 的返回体）。"""
    if not isinstance(run, str) or not run.startswith("sim/web/runs/"):
        raise WebDataError("run 必须是 sim/web/runs/ 下的相对路径：%s" % run)
    path = os.path.join(webdata.resolve(root, run), "summary.json")
    if not os.path.isfile(path):
        raise NotFound("找不到运行结果：%s" % run)
    try:
        return _read_json(path)
    except (OSError, ValueError) as e:
        raise WebDataError("运行结果读取失败：%s" % e)
```

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 2: API 封装与路由注册

**Files:**
- Modify: `web/js/api.js`、`web/js/main.js`、`web/js/runs.js`

**Interfaces:**
- Produces（`api.js`）：
  - `export class ApiError extends Error`，属性 `status`（HTTP 状态码）、`details`（字符串数组，后端 400 的 `details`；没有则 `[]`）。`getJSON` 与新 `postJSON` 失败时都抛它。
  - `export async function postJSON(path, body)`
  - `api` 新增：`catalog()`、`presets()`、`plugins(kind)`、`heroSkills()`、`elementSkills()`、`summon(owner)`、`unitPreview(raceId)`、`roster()`、`captures()`、`opponents(pcap, port)`、`simBattle(run, i)`、`simRuns()`、`simSummary(run)`、`lineups()`、`saveLineups(data)`、`decodeCode(code)`、`encodeCode(formation)`、`simulate(body)`
- Produces（`main.js`）：路由键 `sim` → `sim/home.js`、`sim/edit` → `sim/editor.js`、`sim/result` → `sim/result.js`；每个模块导出 `async render(container, params)`。

- [ ] **Step 1: 改 `web/js/api.js`**（整体替换为下面内容；`api` 原有 4 个方法保留）

```js
// 接口封装：失败时抛 ApiError（带中文原因、HTTP 状态码与后端给出的逐条原因 details）
export class ApiError extends Error {
  constructor(message, status, details) {
    super(message);
    this.status = status;
    this.details = Array.isArray(details) ? details : [];
  }
}

async function parse(res) {
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON 响应 */ }
  if (!res.ok) {
    throw new ApiError((data && data.error) || ("请求失败：HTTP " + res.status), res.status, data && data.details);
  }
  return data;
}

export async function getJSON(path) {
  return parse(await fetch(path, { cache: "no-store" }));
}

export async function postJSON(path, body) {
  return parse(await fetch(path, {
    method: "POST", cache: "no-store",
    headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  }));
}

const q = encodeURIComponent;

export const api = {
  runs: () => getJSON("/api/runs"),
  summary: (run) => getJSON("/api/summary?run=" + q(run)),
  compare: (a, b) => getJSON("/api/compare?a=" + q(a) + "&b=" + q(b)),
  replay: (path) => getJSON("/api/replay?path=" + q(path)),
  catalog: () => getJSON("/api/catalog"),
  presets: () => getJSON("/api/presets"),
  plugins: (kind) => getJSON("/api/plugins?kind=" + q(kind)),
  heroSkills: () => getJSON("/api/hero-skills"),
  elementSkills: () => getJSON("/api/element-skills"),
  summon: (owner) => getJSON("/api/summon?owner=" + q(owner)),
  unitPreview: (raceId) => getJSON("/api/unit-preview?race_id=" + q(raceId)),
  roster: () => getJSON("/api/roster"),
  captures: () => getJSON("/api/captures"),
  opponents: (pcap, port) => getJSON("/api/opponents?pcap=" + q(pcap) + (port ? "&port=" + q(port) : "")),
  simBattle: (run, i) => getJSON("/api/sim-battle?run=" + q(run) + "&i=" + q(i)),
  simRuns: () => getJSON("/api/sim-runs"),
  simSummary: (run) => getJSON("/api/sim-summary?run=" + q(run)),
  lineups: () => getJSON("/api/lineups"),
  saveLineups: (data) => postJSON("/api/lineups", data),
  decodeCode: (code) => postJSON("/api/formation/decode", { code }),
  encodeCode: (formation) => postJSON("/api/formation/encode", { formation }),
  simulate: (body) => postJSON("/api/simulate", body),
};
```

- [ ] **Step 2: 改 `web/js/util.js` 的 `showError`**，让 ApiError 的 details 逐条显示（其余函数不动）：

```js
export function showError(container, err) {
  const details = err && Array.isArray(err.details) ? err.details : [];
  container.append(el("div", { class: "error" },
    "出错：" + (err && err.message ? err.message : err),
    details.length ? el("ul", {}, details.map((d) => el("li", {}, d))) : null));
}
```

- [ ] **Step 3: 改 `web/js/main.js`**：import 三个新模块并加入 `PAGES`。

```js
import * as simHome from "./sim/home.js";
import * as simEditor from "./sim/editor.js";
import * as simResult from "./sim/result.js";

const PAGES = { "": runs, "run": overview, "compare": compare, "replay": replayPage,
  "sim": simHome, "sim/edit": simEditor, "sim/result": simResult };
```

（`hash.split("?")` 得到的 name 可能含斜杠，如 `sim/edit`，现有写法已支持。）

- [ ] **Step 4: 改 `web/js/runs.js`**：在 `render` 开头 `c.append(...)` 第一行插入入口：

```js
  c.append(el("p", {}, el("a", { href: "#/sim", class: "big-link" }, "▶ 试用模拟"),
    el("span", { class: "muted" }, "　摆阵容、开关规则，批量运行并回放（结果仅供参考）")));
```

- [ ] **Step 5: 为让页面可加载，先建 `web/js/sim/home.js`、`editor.js`、`result.js` 最小版本**（各一行 `export async function render(c) { c.append("建设中"); }`，后续任务覆盖）。全量 pytest（不提交）。

---

### Task 3: Side 纯函数 `side.js` 与常量 `consts.js`

**Files:**
- Create: `web/js/sim/consts.js`、`web/js/sim/side.js`、`web/js/sim/side.selftest.html`

**Interfaces:**
- Produces（`consts.js`）：

```js
export const WHITEBOARD_RACE = 166645;
export const ELEMENTS = { "21": "神草", "22": "神水", "23": "神火", "24": "神暗", "25": "神光", "26": "神灵", "27": "神无极", "28": "神幻" };
export const JOB_KIND = { "2": "物理", "3": "魔法" };          // job 十位
export const JOB_ROLE = { "1": "神速", "2": "神攻", "3": "神平衡", "4": "神盾", "5": "神英雄", "6": "神召唤师",
  "7": "神巨人", "8": "通灵师", "9": "超级英雄" };            // job 个位
export const AFFIXES = ["无加成", "超物攻 +5%", "超魔攻 +5%", "双防 +10%", "暴击率 +15%", "防暴率 +20%",
  "命中率 +20%、抵抗之力 +20", "闪避率 +20%、强化之力 +50", "破击率 +20%", "格挡率 +20%"];
export const LINK_KINDS = { 契约: undefined, 召唤: 1, 神使: 2 };   // 阵型代码 ar
export const WB_RANGES = { "生命": [10000000, 1000000000], "超物攻": [100000, 3000000], "超魔攻": [100000, 3000000],
  "超物防": [100000, 3000000], "超魔防": [100000, 3000000] };
export const TRIAL_SCENE = "精灵试用";
export function jobLabel(job) {
  const s = String(job || "");
  return (JOB_KIND[s[0]] || "") + (JOB_ROLE[s[1]] || (s ? "职业" + s : ""));
}
```

- Produces（`side.js`，全部纯函数，修改都返回新的 Side，不改入参）：

| 函数 | 说明 |
|---|---|
| `emptySide()` | `{formation: {ps: [], sc: {}}, extras: {}, affix: 0, scene_plugins_off: [], scene_plugins_add: [], pvp: null}` |
| `normalizeSide(x)` | 任意输入 → 合法 Side（缺字段补默认、类型不对丢弃）；用于读 localStorage/保存的阵容 |
| `occupantsAt(side, slot)` | 该格的单位列表 `[{role: "main"|"link", entry, race, key}]`（`key` 是 extras 键 `p<格>`/`a<格>`；主精灵在前） |
| `placeMain(side, slot, race)` | 该格无主精灵且无契约/召唤关联精灵 → 新增 `{p: slot, r: race}`；有主精灵 → 替换其 `r` 并清掉 `extras["p"+slot]`；该格被别人的契约/召唤精灵占着 → 抛 `Error("该格已有<名称>的契约精灵")`（名称用 raceId） |
| `removeAt(side, slot)` | 该格有主精灵 → 删除该条目（含其 `a`/`ar`）以及 `extras` 里 `p<slot>` 与 `a<它的a.p>`；只有契约/召唤关联精灵 → 删掉主人条目的 `a`/`ar` 与 `extras["a"+slot]` |
| `setLink(side, ownerSlot, race, kind, linkSlot)` | `kind` 为 `契约`/`召唤`/`神使`；神使 `linkSlot` 强制等于 `ownerSlot`；契约/召唤的 `linkSlot` 必须是空格（没有主精灵、不是别人的关联格），否则抛错；主人没有主精灵抛错；写入 `entry.a = {p, r}`，`ar` 按 `LINK_KINDS`（契约时删除 `ar` 键） |
| `clearLink(side, ownerSlot)` | 删主人的 `a`/`ar` 与对应 extras |
| `setHero(side, id)`、`setPsychic(side, id)` | 写 `sc.h = {i}` / `sc.p = {i}`；`id` 为空时删除该键 |
| `setElementSkill(side, skillId, targetSlot)` | 写 `sc.ts = {s: [{s: [{p: targetSlot, i: 0}], i: skillId}]}`；`skillId` 为空时删 `ts` |
| `setExtra(side, key, patch)` | 合并 `extras[key]`；patch 里值为 `undefined` 的字段删除；合并后对象为空则删掉该键 |
| `togglePlugin(side, key, pluginId, mode)` | `mode` 为 `"add"`/`"remove"`：在 `plugins_add`/`plugins_remove` 里切换该 ID（同一 ID 不能同时出现在两个列表） |
| `counts(side)` | `{mains, links, servants, whiteboards}`（links 指契约/召唤，servants 指神使） |
| `lineupErrors(side, lineup)` | `lineup` 形如 `"6+1"` 或 `null`（null 时上限 9+9）：超限返回中文错误数组；白板超过 1 只也报 |
| `gridSlot(team, row, col)` | 画面第 row 行第 col 列（0 起）对应格子：team 0（我方，第 1 纵列在右）= `(2 - col) * 3 + row`；team 1（敌方，第 1 纵列在左）= `col * 3 + row` |
| `heroOf(side)`、`psychicOf(side)`、`elementSkillOf(side)` | 读出当前值（没有为 `null`；元能技返回 `{skillId, targetSlot}`） |

- [ ] **Step 1: 写 `web/js/sim/consts.js`**（内容如上）。

- [ ] **Step 2: 写自检页 `web/js/sim/side.selftest.html`**（先写测试）

```html
<!doctype html>
<meta charset="utf-8">
<title>Side 自检</title>
<pre id="out"></pre>
<script type="module">
import * as S from "./side.js";
const out = [];
const check = (name, ok) => out.push((ok ? "通过 " : "失败 ") + name);
const throws = (fn) => { try { fn(); return false; } catch (e) { return true; } };
let s = S.emptySide();
s = S.placeMain(s, 0, 6855);
s = S.placeMain(s, 1, 7355);
check("放主精灵", S.occupantsAt(s, 0)[0].race === 6855 && s.formation.ps.length === 2);
s = S.setLink(s, 0, 7272, "契约", 8);
check("契约占自己的格子", S.occupantsAt(s, 8)[0].role === "link" && s.formation.ps[0].a.p === 8 && !("ar" in s.formation.ps[0]));
check("契约格不能再放主精灵", throws(() => S.placeMain(s, 8, 6982)));
check("契约格不能当别人的契约格", throws(() => S.setLink(s, 1, 6982, "召唤", 8)));
s = S.setLink(s, 1, 7573, "神使", 5);
check("神使强制同格", s.formation.ps[1].a.p === 1 && s.formation.ps[1].ar === 2);
s = S.setExtra(s, "a8", { plugins_add: ["星神:诛敌不息"] });
s = S.removeAt(s, 0);
check("删主精灵连带删契约与 extras", S.occupantsAt(s, 8).length === 0 && !("a8" in s.extras) && s.formation.ps.length === 1);
s = S.placeMain(s, 4, 166645);
s = S.setExtra(s, "p4", { whiteboard: { "生命": 10000000 } });
s = S.placeMain(s, 4, 6982);
check("替换主精灵清掉旧 extras", !("p4" in s.extras) && S.occupantsAt(s, 4)[0].race === 6982);
s = S.togglePlugin(s, "p4", "星神:x", "add");
s = S.togglePlugin(s, "p4", "星神:x", "remove");
check("增减插件互斥", s.extras.p4.plugins_remove.includes("星神:x") && !(s.extras.p4.plugins_add || []).includes("星神:x"));
s = S.setHero(s, 306486); s = S.setPsychic(s, 806477); s = S.setElementSkill(s, 506496, 4);
check("英雄技/通灵技/元能技", S.heroOf(s) === 306486 && S.psychicOf(s) === 806477
  && S.elementSkillOf(s).targetSlot === 4 && s.formation.sc.ts.s[0].i === 506496);
s = S.setHero(s, null);
check("清英雄技", S.heroOf(s) === null && !("h" in s.formation.sc));
check("格子换算 我方", S.gridSlot(0, 0, 2) === 0 && S.gridSlot(0, 2, 0) === 8);
check("格子换算 敌方", S.gridSlot(1, 0, 0) === 0 && S.gridSlot(1, 2, 2) === 8);
let big = S.emptySide();
for (let i = 0; i < 7; i++) big = S.placeMain(big, i, 6982);
check("人数超限", S.lineupErrors(big, "6+1").length === 1 && S.lineupErrors(big, null).length === 0);
let wb = S.placeMain(S.placeMain(S.emptySide(), 0, 166645), 1, 166645);
check("白板最多 1 只", S.lineupErrors(wb, null).some((e) => e.includes("白板")));
check("不改入参", S.emptySide().formation.ps.length === 0 && S.placeMain(S.emptySide(), 0, 1) !== null);
check("规范化坏数据", S.normalizeSide({ formation: "坏", extras: [], affix: "x" }).formation.ps.length === 0
  && S.normalizeSide(null).affix === 0);
document.getElementById("out").textContent = out.join("\n");
</script>
```

- [ ] **Step 3: 写 `web/js/sim/side.js`**

```js
// 一方阵容 Side 的纯函数：结构与后端 aoqi_sim/lineup.py 一致（formation = 阵型代码解码结构 + extras 等附加项）。
// 契约、召唤精灵占自己的格子；神使与主人同格。所有函数返回新对象，不修改入参。
import { LINK_KINDS, WHITEBOARD_RACE } from "./consts.js";

const clone = (x) => JSON.parse(JSON.stringify(x));

export function emptySide() {
  return { formation: { ps: [], sc: {} }, extras: {}, affix: 0, scene_plugins_off: [], scene_plugins_add: [], pvp: null };
}

const isSlot = (v) => Number.isInteger(v) && v >= 0 && v <= 8;

export function normalizeSide(x) {
  const out = emptySide();
  if (!x || typeof x !== "object") return out;
  const f = x.formation && typeof x.formation === "object" ? x.formation : {};
  if (Array.isArray(f.ps)) {
    out.formation.ps = f.ps.filter((e) => e && isSlot(e.p) && Number.isInteger(e.r)).map((e) => {
      const item = { p: e.p, r: e.r };
      if (e.a && isSlot(e.a.p) && Number.isInteger(e.a.r)) {
        item.a = { p: e.a.p, r: e.a.r };
        if (e.ar === 1 || e.ar === 2) item.ar = e.ar;
      }
      return item;
    });
  }
  if (f.sc && typeof f.sc === "object" && !Array.isArray(f.sc)) out.formation.sc = clone(f.sc);
  if (x.extras && typeof x.extras === "object" && !Array.isArray(x.extras)) out.extras = clone(x.extras);
  if (Number.isInteger(x.affix) && x.affix >= 0 && x.affix <= 9) out.affix = x.affix;
  for (const k of ["scene_plugins_off", "scene_plugins_add"]) {
    if (Array.isArray(x[k])) out[k] = x[k].filter((v) => typeof v === "string");
  }
  if (x.pvp && typeof x.pvp === "object") out.pvp = clone(x.pvp);
  return out;
}

function mainIndex(side, slot) {
  return side.formation.ps.findIndex((e) => e.p === slot);
}

function linkOwnerIndex(side, slot) {
  // 位于 slot 的契约/召唤关联精灵（不含神使：神使与主人同格，由主精灵代表这一格）
  return side.formation.ps.findIndex((e) => e.a && e.a.p === slot && e.ar !== 2);
}

export function occupantsAt(side, slot) {
  const out = [];
  const mi = mainIndex(side, slot);
  if (mi >= 0) {
    const e = side.formation.ps[mi];
    out.push({ role: "main", entry: e, race: e.r, key: "p" + slot });
    if (e.a && e.ar === 2) out.push({ role: "link", entry: e, race: e.a.r, key: "a" + slot, kind: "神使" });
  }
  const li = linkOwnerIndex(side, slot);
  if (li >= 0) {
    const e = side.formation.ps[li];
    out.push({ role: "link", entry: e, race: e.a.r, key: "a" + slot, kind: e.ar === 1 ? "召唤" : "契约", ownerSlot: e.p });
  }
  return out;
}

export function placeMain(side, slot, race) {
  const s = clone(side);
  if (linkOwnerIndex(s, slot) >= 0) {
    throw new Error("该格已有 " + s.formation.ps[linkOwnerIndex(s, slot)].p + " 号格精灵的契约/召唤精灵");
  }
  const mi = mainIndex(s, slot);
  if (mi >= 0) {
    s.formation.ps[mi] = { p: slot, r: race };
    const old = side.formation.ps[mi];
    delete s.extras["p" + slot];
    if (old.a) delete s.extras["a" + old.a.p];
  } else {
    s.formation.ps.push({ p: slot, r: race });
  }
  return s;
}

export function removeAt(side, slot) {
  const s = clone(side);
  const mi = mainIndex(s, slot);
  if (mi >= 0) {
    const e = s.formation.ps[mi];
    if (e.a) delete s.extras["a" + e.a.p];
    delete s.extras["p" + slot];
    s.formation.ps.splice(mi, 1);
    return s;
  }
  const li = linkOwnerIndex(s, slot);
  if (li >= 0) {
    delete s.formation.ps[li].a;
    delete s.formation.ps[li].ar;
    delete s.extras["a" + slot];
  }
  return s;
}

export function clearLink(side, ownerSlot) {
  const s = clone(side);
  const mi = mainIndex(s, ownerSlot);
  if (mi < 0 || !s.formation.ps[mi].a) return s;
  delete s.extras["a" + s.formation.ps[mi].a.p];
  delete s.formation.ps[mi].a;
  delete s.formation.ps[mi].ar;
  return s;
}

export function setLink(side, ownerSlot, race, kind, linkSlot) {
  if (!(kind in LINK_KINDS)) throw new Error("关联种类只能是 契约、召唤、神使");
  let s = clearLink(side, ownerSlot);
  const mi = mainIndex(s, ownerSlot);
  if (mi < 0) throw new Error(ownerSlot + " 号格没有主精灵");
  const target = kind === "神使" ? ownerSlot : linkSlot;
  if (!isSlot(target)) throw new Error("契约/召唤精灵需要选一个空格");
  if (kind !== "神使" && (mainIndex(s, target) >= 0 || linkOwnerIndex(s, target) >= 0)) {
    throw new Error(target + " 号格不是空格");
  }
  const e = s.formation.ps[mi];
  e.a = { p: target, r: race };
  if (LINK_KINDS[kind] === undefined) delete e.ar; else e.ar = LINK_KINDS[kind];
  return s;
}

function setSc(side, key, value) {
  const s = clone(side);
  if (value === null || value === undefined || value === "") delete s.formation.sc[key];
  else s.formation.sc[key] = value;
  return s;
}

export const setHero = (side, id) => setSc(side, "h", id ? { i: Number(id) } : null);
export const setPsychic = (side, id) => setSc(side, "p", id ? { i: Number(id) } : null);
export function setElementSkill(side, skillId, targetSlot) {
  if (!skillId) return setSc(side, "ts", null);
  return setSc(side, "ts", { s: [{ s: [{ p: Number(targetSlot), i: 0 }], i: Number(skillId) }] });
}

export const heroOf = (side) => ((side.formation.sc || {}).h || {}).i || null;
export const psychicOf = (side) => ((side.formation.sc || {}).p || {}).i || null;
export function elementSkillOf(side) {
  const first = (((side.formation.sc || {}).ts || {}).s || [])[0];
  if (!first) return null;
  return { skillId: first.i, targetSlot: ((first.s || [])[0] || {}).p };
}

export function setExtra(side, key, patch) {
  const s = clone(side);
  const cur = Object.assign({}, s.extras[key] || {});
  for (const [k, v] of Object.entries(patch)) {
    if (v === undefined) delete cur[k]; else cur[k] = v;
  }
  if (Object.keys(cur).length) s.extras[key] = cur; else delete s.extras[key];
  return s;
}

export function togglePlugin(side, key, pluginId, mode) {
  const cur = (side.extras[key] || {});
  const add = new Set(cur.plugins_add || []);
  const remove = new Set(cur.plugins_remove || []);
  const [mine, other] = mode === "add" ? [add, remove] : [remove, add];
  if (mine.has(pluginId)) mine.delete(pluginId); else { mine.add(pluginId); other.delete(pluginId); }
  return setExtra(side, key, {
    plugins_add: add.size ? [...add] : undefined,
    plugins_remove: remove.size ? [...remove] : undefined,
  });
}

export function counts(side) {
  const out = { mains: 0, links: 0, servants: 0, whiteboards: 0 };
  for (const e of side.formation.ps) {
    out.mains += 1;
    if (e.r === WHITEBOARD_RACE) out.whiteboards += 1;
    if (e.a) {
      if (e.ar === 2) out.servants += 1; else out.links += 1;
      if (e.a.r === WHITEBOARD_RACE) out.whiteboards += 1;
    }
  }
  return out;
}

export function lineupErrors(side, lineup) {
  const c = counts(side);
  const [maxMain, maxLink] = lineup ? lineup.split("+").map(Number) : [9, 9];
  const errors = [];
  if (c.mains > maxMain) errors.push("主精灵最多 " + maxMain + " 只（现有 " + c.mains + " 只）");
  if (c.links > maxLink) errors.push("契约/召唤精灵最多 " + maxLink + " 只（现有 " + c.links + " 只）");
  if (c.whiteboards > 1) errors.push("白板精英每方最多 1 只");
  return errors;
}

export function gridSlot(team, row, col) {
  return team === 0 ? (2 - col) * 3 + row : col * 3 + row;
}
```

- [ ] **Step 4: 浏览器核对**：`PYTHONUTF8=1 python web_main.py --root tests/sim/fixtures/web` 后打开 `http://127.0.0.1:8765/js/sim/side.selftest.html`，全部「通过」。

- [ ] **Step 5: 全量 pytest**（不提交）

---

### Task 4: 当前阵容存储 `store.js` 与九宫格 `grid.js`

**Files:**
- Create: `web/js/sim/store.js`、`web/js/sim/store.selftest.html`、`web/js/sim/grid.js`

**Interfaces:**
- Produces（`store.js`）：
  - `getState()` → `{scene, n, seed, left, right, lastRequests}`（`scene` 默认 `"精灵试用"`、`n` 默认 10、`seed` 默认 `null`、`left`/`right` 为 Side、`lastRequests` 为 `{run路径: 请求体}`，最多保留 20 条）
  - `setState(patch)`：浅合并后写回内存并镜像到 `localStorage`（键 `aoqi-sim-state`）；`left`/`right` 先过 `normalizeSide`
  - `sideOf(team)`、`setSide(team, side)`
  - `rememberRequest(run, body)`、`requestOf(run)`
  - 模块加载时从 `localStorage` 读取；读取或解析失败 → 用默认值（不抛错）
  - `_resetForTest(storage)`：仅自检用，可传入假的 storage 对象（有 `getItem/setItem`）
- Produces（`grid.js`）：`renderGrid(team, side, opts)` 返回 DOM：3×3 网格，按 `gridSlot` 摆放；`opts = {size: "small"|"large", names: {raceId: 名称}, selected: slot|null, onCell(slot)}`；每格显示格子编号（`slot+1`）与该格单位名称（去掉「[灵初]」前缀，关联精灵加角标 契/召/神，白板加角标 白）。

- [ ] **Step 1: 写自检页 `web/js/sim/store.selftest.html`**

```html
<!doctype html>
<meta charset="utf-8">
<title>Store 自检</title>
<pre id="out"></pre>
<script type="module">
import * as St from "./store.js";
const out = [];
const check = (name, ok) => out.push((ok ? "通过 " : "失败 ") + name);
const mem = (init) => { const d = Object.assign({}, init); return { getItem: (k) => (k in d ? d[k] : null), setItem: (k, v) => { d[k] = v; }, d }; };
St._resetForTest(mem({ "aoqi-sim-state": "{坏的 JSON" }));
check("坏数据用默认值", St.getState().scene === "精灵试用" && St.getState().n === 10 && St.sideOf(0).formation.ps.length === 0);
const broken = { getItem: () => { throw new Error("禁用"); }, setItem: () => { throw new Error("禁用"); } };
St._resetForTest(broken);
St.setState({ n: 20 });
check("存储不可用照常工作", St.getState().n === 20);
const m = mem({});
St._resetForTest(m);
St.setSide(1, { formation: { ps: [{ p: 0, r: 166645 }] }, extras: { p0: { whiteboard: { "生命": 10000000 } } } });
check("写入并规范化", St.sideOf(1).formation.ps[0].r === 166645 && JSON.parse(m.d["aoqi-sim-state"]).right.formation.ps.length === 1);
for (let i = 0; i < 25; i++) St.rememberRequest("sim/web/runs/" + i, { i });
check("请求最多 20 条", Object.keys(St.getState().lastRequests).length === 20 && St.requestOf("sim/web/runs/24").i === 24 && !St.requestOf("sim/web/runs/0"));
St._resetForTest(mem({ "aoqi-sim-state": JSON.stringify({ left: { formation: "坏" }, n: "x" }) }));
check("旧格式字段丢弃", St.sideOf(0).formation.ps.length === 0 && St.getState().n === 10);
document.getElementById("out").textContent = out.join("\n");
</script>
```

- [ ] **Step 2: 写 `web/js/sim/store.js`**

```js
// 试用模拟器当前状态：内存为准，镜像到 localStorage（读写失败不影响使用）
import { emptySide, normalizeSide } from "./side.js";
import { TRIAL_SCENE } from "./consts.js";

const KEY = "aoqi-sim-state";
const MAX_REQUESTS = 20;
let storage = null;
try { storage = window.localStorage; } catch (e) { storage = null; }
let state = load();

function defaults() {
  return { scene: TRIAL_SCENE, n: 10, seed: null, left: emptySide(), right: emptySide(), lastRequests: {} };
}

function load() {
  const out = defaults();
  let raw = null;
  try { raw = storage ? storage.getItem(KEY) : null; } catch (e) { raw = null; }
  if (!raw) return out;
  let data = null;
  try { data = JSON.parse(raw); } catch (e) { return out; }
  if (!data || typeof data !== "object") return out;
  if (typeof data.scene === "string") out.scene = data.scene;
  if (Number.isInteger(data.n) && data.n >= 1 && data.n <= 200) out.n = data.n;
  if (Number.isInteger(data.seed)) out.seed = data.seed;
  out.left = normalizeSide(data.left);
  out.right = normalizeSide(data.right);
  if (data.lastRequests && typeof data.lastRequests === "object") out.lastRequests = data.lastRequests;
  return out;
}

function save() {
  try { if (storage) storage.setItem(KEY, JSON.stringify(state)); } catch (e) { /* 存不了就只留在内存 */ }
}

export const getState = () => state;

export function setState(patch) {
  const next = Object.assign({}, state, patch);
  if ("left" in patch) next.left = normalizeSide(patch.left);
  if ("right" in patch) next.right = normalizeSide(patch.right);
  state = next;
  save();
}

export const sideOf = (team) => (team === 0 ? state.left : state.right);
export const setSide = (team, side) => setState(team === 0 ? { left: side } : { right: side });

export function rememberRequest(run, body) {
  const entries = Object.entries(state.lastRequests).concat([[run, body]]).slice(-MAX_REQUESTS);
  setState({ lastRequests: Object.fromEntries(entries) });
}

export const requestOf = (run) => state.lastRequests[run] || null;

export function _resetForTest(fake) {
  storage = fake;
  state = load();
}
```

- [ ] **Step 3: 写 `web/js/sim/grid.js`**

```js
// 3×3 布阵格子：我方第 1 纵列在右、敌方在左（镜像），格子编号显示为 slot+1
import { el, shortName } from "../util.js";
import { WHITEBOARD_RACE } from "./consts.js";
import { gridSlot, occupantsAt } from "./side.js";

const LINK_BADGE = { 契约: "契", 召唤: "召", 神使: "神" };

export function renderGrid(team, side, opts) {
  const o = opts || {};
  const names = o.names || {};
  const g = el("div", { class: "sim-grid " + (o.size === "large" ? "sim-grid-large" : "sim-grid-small") });
  for (let row = 0; row < 3; row++) {
    for (let col = 0; col < 3; col++) {
      const slot = gridSlot(team, row, col);
      const occ = occupantsAt(side, slot);
      const cls = ["sim-cell"];
      if (o.selected === slot) cls.push("selected");
      if (!occ.length) cls.push("empty");
      const cell = el("div", { class: cls.join(" "), onclick: o.onCell ? () => o.onCell(slot) : null },
        el("span", { class: "slotno" }, String(slot + 1)),
        occ.map((u) => el("div", { class: "sim-unit" },
          shortName(names[u.race] || String(u.race)),
          u.race === WHITEBOARD_RACE ? el("span", { class: "badge" }, "白") : null,
          u.role === "link" ? el("span", { class: "badge" }, LINK_BADGE[u.kind] || "关") : null)));
      g.append(cell);
    }
  }
  return g;
}
```

- [ ] **Step 4: 浏览器核对** `http://127.0.0.1:8765/js/sim/store.selftest.html` 全部「通过」（`side.selftest.html` 仍全部通过）。

- [ ] **Step 5: 追加样式到 `web/app.css` 末尾**

```css
/* ---- 试用模拟器 ---- */
.big-link { font-size: 16px; font-weight: 600; }
.sim-top { display: flex; flex-wrap: wrap; gap: 12px; align-items: center; margin-bottom: 12px; }
.sim-sides { display: grid; grid-template-columns: 1fr auto 1fr; gap: 16px; align-items: start; }
@media (max-width: 900px) { .sim-sides { grid-template-columns: 1fr; } }
.sim-card { background: var(--panel); border: 1px solid var(--line); padding: 10px; }
.sim-grid { display: grid; grid-template-columns: repeat(3, minmax(0, 1fr)); gap: 4px; }
.sim-grid-small .sim-cell { min-height: 48px; font-size: 12px; }
.sim-grid-large .sim-cell { min-height: 84px; }
.sim-cell { border: 1px dashed var(--line); padding: 4px; position: relative; cursor: pointer; overflow: hidden; min-width: 0; }
.sim-cell.selected { outline: 2px solid var(--accent); }
.sim-cell.empty .slotno { font-size: 20px; position: static; display: block; text-align: center; color: var(--muted); }
.sim-cell .slotno { position: absolute; right: 4px; top: 2px; color: var(--muted); font-size: 11px; }
.sim-unit { white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.sim-editor { display: grid; grid-template-columns: 180px minmax(0, 1fr) 340px; gap: 12px; align-items: start; }
@media (max-width: 1000px) { .sim-editor { grid-template-columns: 1fr; } }
.sim-side-panel > * { margin-bottom: 10px; }
.sim-lib-list { display: grid; grid-template-columns: repeat(2, minmax(0, 1fr)); gap: 4px; max-height: 60vh; overflow: auto; }
.sim-lib-item { border: 1px solid var(--line); padding: 4px 6px; cursor: pointer; font-size: 12px; }
.sim-lib-item:hover { border-color: var(--accent); }
.sim-modal-back { position: fixed; inset: 0; background: rgba(0, 0, 0, 0.45); display: flex; align-items: center; justify-content: center; z-index: 20; }
.sim-modal { background: var(--panel); border: 1px solid var(--line); padding: 14px; width: min(560px, 94vw); max-height: 86vh; overflow: auto; }
.sim-modal h3 { margin: 0 0 10px; }
.sim-slider { display: grid; grid-template-columns: 70px 1fr 130px; gap: 8px; align-items: center; margin: 6px 0; }
.sim-warn { border: 1px solid var(--warn); color: var(--warn); padding: 6px 10px; margin: 6px 0; }
```

- [ ] **Step 6: 全量 pytest**（不提交）

---

### Task 5: 精灵库 `library.js`

**Files:**
- Create: `web/js/sim/library.js`

**Interfaces:**
- Consumes: `api.catalog()`、`consts.ELEMENTS/jobLabel`
- Produces: `async createLibrary(container, opts)`；`opts = {onPick(pet), roster: null | [{instance_id, race_id, name, power_max}]}`；返回 `{refresh()}`。显示：搜索框（按名称包含匹配，忽略「[灵初]」前缀）、属性下拉（全部 + `ELEMENTS`）、职业下拉（全部 + catalog 中出现过的 `job` 值，显示 `jobLabel`）、「只看白板」勾选、「隐藏无模板」勾选（默认勾，`has_template5` 为假且不是白板的隐藏）、每页 20 条翻页；每项显示名称、属性名、职业名，没有模板 5 的显示「无模板」角标。`roster` 不为空时（PVP 我方）改为列出背包精灵（名称 + 战斗力），点击回调传 `{race_id, instance_id, name}`。catalog 结果缓存在模块变量里，只取一次。

- [ ] **Step 1: 实现**

```js
// 精灵库：灵初图鉴（含白板）或 PVP 背包；搜索、属性/职业筛选、翻页
import { api } from "../api.js";
import { el, shortName } from "../util.js";
import { ELEMENTS, jobLabel } from "./consts.js";

const PAGE = 20;
let catalogCache = null;

export async function loadCatalog() {
  if (!catalogCache) catalogCache = (await api.catalog()).pets;
  return catalogCache;
}

export async function createLibrary(container, opts) {
  const o = opts || {};
  const pets = o.roster ? null : await loadCatalog();
  const st = { text: "", element: "", job: "", whiteboardOnly: false, hideNoTemplate: true, page: 0 };
  const listBox = el("div", { class: "sim-lib-list" });
  const pager = el("div", { class: "controls" });

  const jobs = pets ? [...new Set(pets.map((p) => p.job).filter(Boolean))].sort() : [];
  const search = el("input", { type: "search", placeholder: "输入汉字搜索精灵", oninput: (e) => { st.text = e.target.value.trim(); st.page = 0; draw(); } });
  const filters = pets ? el("div", { class: "controls" },
    el("select", { onchange: (e) => { st.element = e.target.value; st.page = 0; draw(); } },
      el("option", { value: "" }, "全部属性"), Object.entries(ELEMENTS).map(([k, v]) => el("option", { value: k }, v))),
    el("select", { onchange: (e) => { st.job = e.target.value; st.page = 0; draw(); } },
      el("option", { value: "" }, "全部职业"), jobs.map((j) => el("option", { value: j }, jobLabel(j)))),
    el("label", {}, el("input", { type: "checkbox", onchange: (e) => { st.whiteboardOnly = e.target.checked; st.page = 0; draw(); } }), "只看白板"),
    el("label", {}, el("input", { type: "checkbox", checked: true, onchange: (e) => { st.hideNoTemplate = e.target.checked; st.page = 0; draw(); } }), "隐藏无模板")) : null;

  function items() {
    if (o.roster) {
      return o.roster.filter((p) => !st.text || String(p.name || "").includes(st.text))
        .map((p) => ({ key: p.instance_id, label: shortName(p.name), sub: "战斗力 " + (p.power_max || "—"), pick: { race_id: p.race_id, instance_id: p.instance_id, name: p.name } }));
    }
    return pets.filter((p) => (!st.text || shortName(p.name).includes(st.text))
        && (!st.element || p.element === st.element) && (!st.job || p.job === st.job)
        && (!st.whiteboardOnly || p.is_whiteboard) && (!st.hideNoTemplate || p.has_template5 || p.is_whiteboard))
      .map((p) => ({ key: p.race_id, label: shortName(p.name), sub: (ELEMENTS[p.element] || "") + " " + jobLabel(p.job),
        noTemplate: !p.has_template5 && !p.is_whiteboard, pick: p }));
  }

  function draw() {
    const all = items();
    const pages = Math.max(1, Math.ceil(all.length / PAGE));
    st.page = Math.min(st.page, pages - 1);
    listBox.replaceChildren(...all.slice(st.page * PAGE, st.page * PAGE + PAGE).map((it) =>
      el("div", { class: "sim-lib-item", title: String(it.key), onclick: () => o.onPick && o.onPick(it.pick) },
        el("div", {}, it.label, it.noTemplate ? el("span", { class: "badge" }, "无模板") : null),
        el("div", { class: "muted" }, it.sub))));
    if (!all.length) listBox.append(el("div", { class: "muted" }, "没有符合条件的精灵"));
    pager.replaceChildren(
      el("button", { onclick: () => { if (st.page > 0) { st.page -= 1; draw(); } } }, "◀"),
      el("span", {}, (st.page + 1) + " / " + pages + "（共 " + all.length + " 只）"),
      el("button", { onclick: () => { if (st.page < pages - 1) { st.page += 1; draw(); } } }, "▶"));
  }

  container.replaceChildren(...[search, filters, listBox, pager].filter(Boolean));
  draw();
  return { refresh: draw };
}
```

- [ ] **Step 2: 浏览器核对**：Task 6 的编辑器接入后一并核对（样例服务 `--root tests/sim/fixtures/web` 时 catalog 需要官方资源：本机有缓存或可联网才能出数据；否则显示 503 中文原因，这本身就是要核对的一项）。

- [ ] **Step 3: 全量 pytest**（不提交）

---

### Task 6: 布阵器 `editor.js` 与设置面板 `unit.js`

**Files:**
- Create: `web/js/sim/editor.js`（覆盖 Task 2 的最小版本）、`web/js/sim/unit.js`

**Interfaces:**
- Consumes: `store.sideOf/setSide/getState`、`side.*`、`grid.renderGrid`、`library.createLibrary/loadCatalog`、`api.heroSkills/elementSkills/summon/unitPreview/plugins/decodeCode/encodeCode/presets`、`affix.openAffix`（Task 7）、`pvp.renderPvpLeft`（Task 8）
- Produces：
  - `editor.render(c, params)`：`params.get("side")` 为 `"0"` 或 `"1"`。
  - `unit.openUnit(team, slot, occupant, onChange)`：弹窗。普通精灵：取 `api.unitPreview(race)` 显示模板 5 面板（生命、速度、四项超属性、暴击率、防暴率、命中率、闪避率、破击率、格挡率，数值千分位）与自动装配的养成插件（每个插件一行，「去掉」勾选 → `togglePlugin(..., "remove")`）；「添加插件」下拉（`api.plugins("养成")`，选中后 `togglePlugin(..., "add")`，已添加的可点 × 取消）；没有模板 5（404）时显示中文原因。白板：五个 `<input type=range>` + 数值框（范围 `WB_RANGES`，步长 生命 1000000、其余 10000），属性下拉（`ELEMENTS`，默认 27），攻击类型单选（物理/魔法，默认魔法），改动即 `setExtra(side, key, {whiteboard: {...}})`。弹窗底部「下阵」「关闭」。每次修改调用 `onChange(newSide)`。

**页面布局（三栏，见规格第六节）：**

左栏（`sim-side-panel`）：
1. **通灵技**：下拉，选项 = 本方阵上（主精灵与关联精灵）`psychic_skill` 不为空的精灵，显示「精灵名（技能号）」；首项「不指定」。变更 → `setPsychic`。
2. **英雄技**：下拉，`api.heroSkills()`，首项「无」；变更 → `setHero`。
3. **契约兽**：选主人（本方主精灵下拉）→ 关系种类单选（契约/召唤/神使）→ 契约精灵下拉（`api.summon(主人raceId)` 的 contracts；神使时改为全部灵初精灵可选，因为神使不走召唤表）→ 契约/召唤再选目标空格（下拉列出空格编号）→「设定」按钮调用 `setLink`；已有关联时显示当前关联与「解除」按钮（`clearLink`）。`setLink` 抛错时在本栏显示错误文字。
4. **元能技**：技能下拉（`api.elementSkills()`，未建模的加「（部分建模）」）+ 目标格下拉（本方有精灵的格子）→ `setElementSkill`。
5. **幻元技**：灰色禁用文字「第一版不做」。
6. **加成**：显示当前阵型加成名 +「设置」按钮 → `affix.openAffix(team)`。

中栏：
- 大号九宫格 `renderGrid(team, side, {size: "large", selected, names, onCell})`：点格子 → 选中；已选中格子再点且有单位 → 打开 `unit.openUnit`（格子有多个单位时先弹出小菜单选哪一个）。
- 按钮行：「导入代码」（弹出文本框，`api.decodeCode` → 用返回的 formation 替换本方 `formation`，extras 清空）、「导出代码」（`api.encodeCode(side.formation)`，显示代码与「待游戏验证」提示、复制按钮）、「下阵」（`removeAt` 选中格）、「清空本方」（确认后 `emptySide()` 但保留 `affix`/场景开关）、「返回主界面」（`#/sim`）。
- 下方显示 `lineupErrors(side, 当前场景的 lineup)` 的错误（黄框）。

右栏：
- PVP 场景且 `team === 0`：`pvp.renderPvpLeft(rightCol)`（Task 8）。
- PVP 场景且 `team === 1`：显示「敌方阵容来自抓包，请回主界面「从抓包导入对手」」。
- 其他：精灵库 `createLibrary(rightCol, {onPick})`；`onPick(pet)`：有选中格 → `placeMain`（抛错显示在页面）并自动选中下一个空格；没有选中格 → 提示「先点一个格子」。

`names` 来自 `loadCatalog()`（`{race_id: name}`）。每次修改：`setSide(team, newSide)` 后整页重绘（`render` 内部的 `redraw()`，保留 `selected` 状态）。

- [ ] **Step 1: 实现 `web/js/sim/unit.js`**（模态框结构用 `.sim-modal-back > .sim-modal`，点背景关闭）

```js
// 精灵 / 白板设置面板
import { api } from "../api.js";
import { el, fmt, shortName } from "../util.js";
import { ELEMENTS, WB_RANGES, WHITEBOARD_RACE } from "./consts.js";
import { removeAt, setExtra, togglePlugin } from "./side.js";
import { sideOf } from "./store.js";

const PANEL_KEYS = ["生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防", "暴击率", "防暴率", "命中率", "闪避率", "破击率", "格挡率"];

export function openModal(title, build) {
  const box = el("div", { class: "sim-modal" });
  const back = el("div", { class: "sim-modal-back", onclick: (e) => { if (e.target === back) close(); } }, box);
  function close() { back.remove(); }
  box.append(el("h3", {}, title));
  build(box, close);
  document.body.append(back);
  return close;
}

export function openUnit(team, slot, occ, onChange) {
  const isWb = occ.race === WHITEBOARD_RACE;
  openModal((isWb ? "白板精英" : "精灵设置") + "（" + (slot + 1) + " 号格）", (box, close) => {
    const body = el("div", {});
    box.append(body, el("div", { class: "controls" },
      el("button", { onclick: () => { onChange(removeAt(sideOf(team), slot)); close(); } }, "下阵"),
      el("button", { onclick: close }, "关闭")));
    if (isWb) drawWhiteboard(body, team, occ, onChange);
    else drawSpirit(body, team, occ, onChange);
  });
}

function drawWhiteboard(body, team, occ, onChange) {
  const cur = Object.assign({ "生命": 10000000, "超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
    element: "27", attack_kind: "魔" }, ((sideOf(team).extras[occ.key] || {}).whiteboard) || {});
  const commit = () => onChange(setExtra(sideOf(team), occ.key, { whiteboard: Object.assign({}, cur) }));
  for (const [k, [lo, hi]] of Object.entries(WB_RANGES)) {
    const step = k === "生命" ? 1000000 : 10000;
    const num = el("input", { type: "number", min: lo, max: hi, step, value: cur[k] });
    const rng = el("input", { type: "range", min: lo, max: hi, step, value: cur[k] });
    const set = (v) => { const n = Math.min(hi, Math.max(lo, Number(v) || lo)); cur[k] = n; num.value = n; rng.value = n; commit(); };
    num.addEventListener("change", (e) => set(e.target.value));
    rng.addEventListener("input", (e) => set(e.target.value));
    body.append(el("div", { class: "sim-slider" }, el("span", {}, k), rng, num));
  }
  body.append(el("div", { class: "controls" }, "属性：",
    el("select", { onchange: (e) => { cur.element = e.target.value; commit(); } },
      Object.entries(ELEMENTS).map(([k, v]) => el("option", { value: k, selected: cur.element === k }, v))),
    "　攻击类型：",
    ["物", "魔"].map((k) => el("label", {}, el("input", { type: "radio", name: "wbkind", checked: cur.attack_kind === k,
      onchange: () => { cur.attack_kind = k; commit(); } }), k === "物" ? "物理" : "魔法"))));
  body.append(el("div", { class: "muted" }, "生命 1000 万～10 亿，四项攻防各 10 万～300 万；开战生命另加约 5544 基础。"));
  commit();
}

async function drawSpirit(body, team, occ, onChange) {
  body.append(el("div", { class: "muted" }, "加载模板 5 面板…"));
  let preview;
  try { preview = await api.unitPreview(occ.race); } catch (err) {
    body.replaceChildren(el("div", { class: "error" }, err.message));
    return;
  }
  let library = [];
  try { library = (await api.plugins("养成")).plugins; } catch (err) { library = []; }
  const draw = () => {
    const extra = sideOf(team).extras[occ.key] || {};
    const removed = new Set(extra.plugins_remove || []);
    const added = extra.plugins_add || [];
    body.replaceChildren(
      el("table", {}, PANEL_KEYS.map((k) => el("tr", {}, el("td", {}, k), el("td", { class: "num" }, fmt(preview.panel[k]))))),
      el("h4", {}, "自动装配的养成插件（勾选＝去掉）"),
      preview.plugins.length ? preview.plugins.map((pid) => el("label", { style: "display:block" },
        el("input", { type: "checkbox", checked: removed.has(pid), onchange: () => { onChange(togglePlugin(sideOf(team), occ.key, pid, "remove")); draw(); } }), pid))
        : el("div", { class: "muted" }, "无"),
      preview.unmodeled.length ? el("div", { class: "sim-warn" }, "未建模：" + preview.unmodeled.join("、")) : null,
      el("h4", {}, "额外添加"),
      added.map((pid) => el("div", {}, pid, " ", el("a", { onclick: () => { onChange(togglePlugin(sideOf(team), occ.key, pid, "add")); draw(); } }, "×"))),
      el("select", { onchange: (e) => { if (e.target.value) { onChange(togglePlugin(sideOf(team), occ.key, e.target.value, "add")); draw(); } } },
        el("option", { value: "" }, "选择要添加的插件…"),
        library.filter((p) => !preview.plugins.includes(p.id) && !added.includes(p.id))
          .map((p) => el("option", { value: p.id }, p.id + (p.name ? "（" + p.name + "）" : "")))));
  };
  draw();
}
```

- [ ] **Step 2: 实现 `web/js/sim/editor.js`**

```js
// 布阵器：左栏技能与加成、中间 3×3、右侧精灵库（PVP 我方换成代码导入）
import { api } from "../api.js";
import { el, shortName, showError } from "../util.js";
import { AFFIXES, TRIAL_SCENE } from "./consts.js";
import * as S from "./side.js";
import { getState, setSide, sideOf } from "./store.js";
import { renderGrid } from "./grid.js";
import { createLibrary, loadCatalog } from "./library.js";
import { openModal, openUnit } from "./unit.js";
import { openAffix } from "./affix.js";
import { renderPvpLeft } from "./pvp.js";

export async function render(c, params) {
  const team = params.get("side") === "1" ? 1 : 0;
  const catalog = await loadCatalog();
  const names = Object.fromEntries(catalog.map((p) => [p.race_id, p.name]));
  const byRace = Object.fromEntries(catalog.map((p) => [p.race_id, p]));
  let heroSkills = [], elementSkills = [], scenes = [];
  try { heroSkills = (await api.heroSkills()).skills; } catch (e) { /* 留空 */ }
  try { elementSkills = (await api.elementSkills()).skills; } catch (e) { /* 留空 */ }
  try { scenes = (await api.presets()).scenes; } catch (e) { /* 留空 */ }
  let selected = null;
  const msg = el("div", {});
  const left = el("div", { class: "sim-side-panel sim-card" });
  const mid = el("div", {});
  const right = el("div", { class: "sim-card" });
  c.replaceChildren(el("h2", {}, (team === 0 ? "左阵（我方）" : "右阵（敌方）") + " 布阵　",
    el("a", { href: "#/sim" }, "← 返回主界面")), msg, el("div", { class: "sim-editor" }, left, mid, right));

  const scene = () => scenes.find((s) => s.name === getState().scene) || { name: TRIAL_SCENE, lineup: null };
  const isPvp = () => getState().scene !== TRIAL_SCENE;
  const change = (side) => { setSide(team, side); redraw(); };
  const fail = (err) => { msg.replaceChildren(); showError(msg, err); };

  function drawLeft() {
    const side = sideOf(team);
    const occupants = [];
    for (let slot = 0; slot < 9; slot++) S.occupantsAt(side, slot).forEach((o) => occupants.push(Object.assign({ slot }, o)));
    const psychics = occupants.filter((o) => (byRace[o.race] || {}).psychic_skill);
    const mains = side.formation.ps;
    const linkState = { owner: mains.length ? mains[0].p : null, kind: "契约", race: null, target: null };
    const linkBox = el("div", {});
    async function drawLink() {
      const owner = mains.find((e) => e.p === linkState.owner);
      let options = [];
      if (owner && linkState.kind !== "神使") {
        try { options = (await api.summon(owner.r)).contracts; } catch (err) { options = []; }
      } else if (owner) {
        options = catalog.filter((p) => p.has_template5).map((p) => ({ race_id: p.race_id, name: p.name }));
      }
      const empty = [];
      for (let slot = 0; slot < 9; slot++) if (!S.occupantsAt(side, slot).length) empty.push(slot);
      const current = owner && owner.a ? "当前：" + shortName(names[owner.a.r] || owner.a.r) + "（" + (owner.ar === 1 ? "召唤" : owner.ar === 2 ? "神使" : "契约") + "，" + (owner.a.p + 1) + " 号格）" : "当前：无";
      linkBox.replaceChildren(
        el("div", {}, "主人：", el("select", { onchange: (e) => { linkState.owner = Number(e.target.value); drawLink(); } },
          mains.map((e) => el("option", { value: e.p, selected: e.p === linkState.owner }, (e.p + 1) + " 号 " + shortName(names[e.r] || e.r))))),
        el("div", {}, ["契约", "召唤", "神使"].map((k) => el("label", {}, el("input", { type: "radio", name: "linkkind", checked: linkState.kind === k,
          onchange: () => { linkState.kind = k; drawLink(); } }), k))),
        el("select", { onchange: (e) => { linkState.race = Number(e.target.value) || null; } },
          el("option", { value: "" }, options.length ? "选择精灵…" : "（召唤表里没有可选精灵）"),
          options.map((o) => el("option", { value: o.race_id }, shortName(o.name) + (o.coeff ? "（系数 " + o.coeff + "）" : "")))),
        linkState.kind !== "神使" ? el("select", { onchange: (e) => { linkState.target = Number(e.target.value); } },
          el("option", { value: "" }, "放到哪个空格…"), empty.map((s) => el("option", { value: s }, (s + 1) + " 号格"))) : null,
        el("button", { onclick: () => {
          if (!linkState.race) { fail(new Error("先选择契约精灵")); return; }
          try { change(S.setLink(sideOf(team), linkState.owner, linkState.race, linkState.kind, linkState.target)); }
          catch (err) { fail(err); }
        } }, "设定"),
        el("div", { class: "muted" }, current),
        owner && owner.a ? el("button", { onclick: () => change(S.clearLink(sideOf(team), owner.p)) }, "解除") : null);
    }
    const ele = S.elementSkillOf(side) || {};
    left.replaceChildren(
      el("div", {}, el("b", {}, "通灵技"), el("select", { onchange: (e) => change(S.setPsychic(sideOf(team), e.target.value || null)) },
        el("option", { value: "" }, "不指定"),
        psychics.map((o) => { const sid = byRace[o.race].psychic_skill;
          return el("option", { value: sid, selected: S.psychicOf(side) === sid }, shortName(names[o.race]) + "（" + sid + "）"); }))),
      el("div", {}, el("b", {}, "英雄技"), el("select", { onchange: (e) => change(S.setHero(sideOf(team), e.target.value || null)) },
        el("option", { value: "" }, "无"),
        heroSkills.map((s) => el("option", { value: s.id, selected: S.heroOf(side) === s.id }, s.name + "（" + s.id + "）")))),
      el("div", {}, el("b", {}, "契约兽"), mains.length ? linkBox : el("div", { class: "muted" }, "先放主精灵")),
      el("div", {}, el("b", {}, "元能技"),
        el("select", { onchange: (e) => change(S.setElementSkill(sideOf(team), e.target.value || null, ele.targetSlot != null ? ele.targetSlot : (mains[0] || {}).p)) },
          el("option", { value: "" }, "无"),
          elementSkills.map((s) => el("option", { value: s.id, selected: ele.skillId === s.id }, s.name + (s.modeled ? "" : "（部分建模）")))),
        ele.skillId ? el("select", { onchange: (e) => change(S.setElementSkill(sideOf(team), ele.skillId, Number(e.target.value))) },
          occupants.map((o) => el("option", { value: o.slot, selected: ele.targetSlot === o.slot }, "目标 " + (o.slot + 1) + " 号格"))) : null),
      el("div", { class: "muted" }, el("b", {}, "幻元技"), "　第一版不做"),
      el("div", {}, el("b", {}, "加成"), "　" + AFFIXES[side.affix || 0] + "　", el("button", { onclick: () => openAffix(team, redraw) }, "设置")));
    if (mains.length) drawLink();
  }

  function drawMid() {
    const side = sideOf(team);
    const errors = S.lineupErrors(side, scene().lineup);
    mid.replaceChildren(
      renderGrid(team, side, { size: "large", selected, names, onCell: (slot) => {
        const occ = S.occupantsAt(side, slot);
        if (selected === slot && occ.length) {
          if (occ.length === 1) openUnit(team, slot, occ[0], change);
          else openModal("选择单位", (box, close) => box.append(...occ.map((o) =>
            el("button", { onclick: () => { close(); openUnit(team, slot, o, change); } }, shortName(names[o.race] || o.race)))));
        }
        selected = slot; redraw();
      } }),
      el("div", { class: "controls" },
        el("button", { onclick: importCode }, "导入代码"),
        el("button", { onclick: exportCode }, "导出代码"),
        el("button", { onclick: () => { if (selected != null) change(S.removeAt(sideOf(team), selected)); } }, "下阵"),
        el("button", { onclick: () => { if (confirm("清空本方阵容？")) { const keep = sideOf(team);
          change(Object.assign(S.emptySide(), { affix: keep.affix, scene_plugins_off: keep.scene_plugins_off, scene_plugins_add: keep.scene_plugins_add })); } } }, "清空本方")),
      errors.length ? el("div", { class: "sim-warn" }, errors.join("；")) : null,
      el("div", { class: "muted" }, "点格子选中，再点右侧精灵放入；再点一次已选中的格子打开设置。"));
  }

  function importCode() {
    openModal("导入阵型代码", (box, close) => {
      const ta = el("textarea", { rows: 4, style: "width:100%" });
      box.append(ta, el("div", { class: "controls" }, el("button", { onclick: async () => {
        try { const data = await api.decodeCode(ta.value); const s = sideOf(team);
          change(Object.assign(S.emptySide(), { formation: { ps: data.formation.ps || [], sc: data.formation.sc || {} },
            affix: s.affix, scene_plugins_off: s.scene_plugins_off, scene_plugins_add: s.scene_plugins_add })); close(); }
        catch (err) { showError(box, err); }
      } }, "导入"), el("button", { onclick: close }, "取消")));
    });
  }

  async function exportCode() {
    try {
      const data = await api.encodeCode(sideOf(team).formation);
      openModal("阵型代码", (box, close) => {
        const ta = el("textarea", { rows: 4, style: "width:100%", readonly: true }, data.code);
        box.append(ta, el("div", { class: "sim-warn" }, data.note || "导出代码待游戏验证"),
          el("div", { class: "controls" }, el("button", { onclick: () => { ta.select(); try { document.execCommand("copy"); } catch (e) { /* 手动复制 */ } } }, "复制"),
            el("button", { onclick: close }, "关闭")));
      });
    } catch (err) { fail(err); }
  }

  async function drawRight() {
    if (isPvp() && team === 0) { await renderPvpLeft(right, redraw); return; }
    if (isPvp() && team === 1) { right.replaceChildren(el("div", { class: "muted" }, "敌方阵容来自抓包，请回主界面「从抓包导入对手」。")); return; }
    await createLibrary(right, { onPick: (pet) => {
      if (selected == null) { msg.replaceChildren(el("div", { class: "sim-warn" }, "先点一个格子")); return; }
      try {
        const next = S.placeMain(sideOf(team), selected, pet.race_id);
        setSide(team, next);
        for (let s = 0; s < 9; s++) if (!S.occupantsAt(next, s).length) { selected = s; break; }
        msg.replaceChildren(); drawLeft(); drawMid();
      } catch (err) { fail(err); }
    } });
  }

  function redraw() { drawLeft(); drawMid(); }
  redraw();
  await drawRight();
}
```

- [ ] **Step 3: 浏览器核对**（需要官方资源；本机有 `cache/` 或能联网时）：打开 `#/sim/edit?side=0`：搜索「秩序」放到 1 号格；选 2 号格放白板，再点一次打开白板面板改生命；给 1 号格设契约到 9 号格（契约精灵下拉有内容）；导出代码 → 清空本方 → 导入刚才的代码，阵容复原；右阵 `#/sim/edit?side=1` 放同一只精灵，确认画面上它出现在左上（敌方第 1 纵列在左）。资源不可用时，页面显示 503 中文原因而不是空白。

- [ ] **Step 4: 全量 pytest**（不提交）

---

### Task 7: 加成设置弹窗 `affix.js`

**Files:**
- Create: `web/js/sim/affix.js`

**Interfaces:**
- Consumes: `store.sideOf/setSide/getState`、`api.presets/plugins`、`unit.openModal`
- Produces: `openAffix(team, onDone)`：弹窗含
  - 阵型加成单选 `AFFIXES`（0–9）→ `side.affix`；
  - 场景插件：当前场景（`getState().scene`）在 `api.presets()` 里的 `plugins[team]` 逐项一个勾选框（默认勾=启用，取消勾 → 加入 `scene_plugins_off`）；
  - 「追加插件」下拉（`api.plugins("场景")`，选中 → 加入 `scene_plugins_add`，已追加的可点 × 移除）；
  - 「完成」→ `setSide(team, ...)` 后调用 `onDone()`。

- [ ] **Step 1: 实现**

```js
// 加成设置：阵型加成 10 选 1 + 场景插件开关与追加
import { api } from "../api.js";
import { el } from "../util.js";
import { AFFIXES } from "./consts.js";
import { getState, setSide, sideOf } from "./store.js";
import { openModal } from "./unit.js";

export function openAffix(team, onDone) {
  openModal((team === 0 ? "左阵" : "右阵") + "加成设置", async (box, close) => {
    const side = JSON.parse(JSON.stringify(sideOf(team)));
    let scenePlugins = [], library = [];
    try { const sc = (await api.presets()).scenes.find((s) => s.name === getState().scene); scenePlugins = sc ? sc.plugins[String(team)] : []; } catch (e) { /* 留空 */ }
    try { library = (await api.plugins("场景")).plugins; } catch (e) { /* 留空 */ }
    const body = el("div", {});
    const draw = () => body.replaceChildren(
      el("h4", {}, "阵型加成"),
      AFFIXES.map((name, i) => el("label", { style: "display:block" }, el("input", { type: "radio", name: "affix", checked: side.affix === i,
        onchange: () => { side.affix = i; } }), name)),
      el("h4", {}, "场景规则（" + getState().scene + "）"),
      scenePlugins.length ? scenePlugins.map((pid) => el("label", { style: "display:block" },
        el("input", { type: "checkbox", checked: !side.scene_plugins_off.includes(pid), onchange: (e) => {
          side.scene_plugins_off = side.scene_plugins_off.filter((x) => x !== pid);
          if (!e.target.checked) side.scene_plugins_off.push(pid);
        } }), pid)) : el("div", { class: "muted" }, "当前场景没有预设插件"),
      el("h4", {}, "追加插件"),
      side.scene_plugins_add.map((pid) => el("div", {}, pid, " ", el("a", { onclick: () => {
        side.scene_plugins_add = side.scene_plugins_add.filter((x) => x !== pid); draw(); } }, "×"))),
      el("select", { onchange: (e) => { const v = e.target.value; if (v && !side.scene_plugins_add.includes(v)) { side.scene_plugins_add.push(v); draw(); } } },
        el("option", { value: "" }, library.length ? "选择场景插件…" : "（没有可追加的场景插件）"),
        library.map((p) => el("option", { value: p.id }, p.id + (p.name ? "（" + p.name + "）" : "")))));
    draw();
    box.append(body, el("div", { class: "controls" },
      el("button", { onclick: () => { setSide(team, side); close(); if (onDone) onDone(); } }, "完成"),
      el("button", { onclick: close }, "取消")));
  });
}
```

- [ ] **Step 2: 浏览器核对**：编辑器左栏「加成 → 设置」，选「超物攻 +5%」完成后左栏显示变化；切到排位赛场景（主界面）后再打开，场景规则列出预设插件（若预设无插件显示「当前场景没有预设插件」）。

- [ ] **Step 3: 全量 pytest**（不提交）

---

### Task 8: PVP 导入 `pvp.js`

**Files:**
- Create: `web/js/sim/pvp.js`

**Interfaces:**
- Consumes: `api.decodeCode/roster/captures/opponents`、`store`、`side`、`unit.openModal`、`library.createLibrary`
- Produces：
  - `renderPvpLeft(container, onDone)`：我方（PVP）右栏内容：阵型代码文本框 +「导入」（`api.decodeCode` → `left.formation` 替换为解码结果，`left.pvp = {code, instance_choice: {}}`），下方「背包」列表（`api.roster()`；404 时显示「找不到背包导出，请先运行 roster_main.py 导出背包」），列表只读展示，并提示「同一本体有多只时默认用战斗力最高的」。
  - `openOpponentImport(onDone)`：弹窗：抓包下拉（`api.captures()`，显示文件名、大小 MB、时间；没有文件时提示）、端口输入框（默认 8001）、「读取对手」→ `api.opponents(name, port)` → 列出对手（玩家名、UID、阵型站位预览用 `grid.renderGrid(1, {formation}, ...)`、警告条数）→ 点「使用」：`right` 设为 `normalizeSide({formation, pvp: {pcap: name, uid, port}, affix: extra.affix})`，关闭弹窗，`onDone()`。

- [ ] **Step 1: 实现**

```js
// PVP：我方阵型代码 + 背包；敌方从抓包里的「查看对手」消息导入
import { api } from "../api.js";
import { el, fmt, shortName, showError } from "../util.js";
import { normalizeSide } from "./side.js";
import { setSide, sideOf } from "./store.js";
import { openModal } from "./unit.js";
import { renderGrid } from "./grid.js";
import { loadCatalog } from "./library.js";

export async function renderPvpLeft(container, onDone) {
  const left = sideOf(0);
  const ta = el("textarea", { rows: 4, style: "width:100%", placeholder: "粘贴我方阵型代码（AQ…LEGEND）" }, (left.pvp && left.pvp.code) || "");
  const msg = el("div", {});
  const rosterBox = el("div", { class: "muted" }, "读取背包…");
  container.replaceChildren(el("h4", {}, "我方：阵型代码 + 背包"), ta,
    el("div", { class: "controls" }, el("button", { onclick: async () => {
      msg.replaceChildren();
      try {
        const data = await api.decodeCode(ta.value);
        setSide(0, normalizeSide(Object.assign({}, sideOf(0), { formation: data.formation, extras: {},
          pvp: { code: ta.value.trim(), instance_choice: {} } })));
        if (onDone) onDone();
      } catch (err) { showError(msg, err); }
    } }, "导入")), msg, el("h4", {}, "背包"), rosterBox);
  try {
    const pets = (await api.roster()).pets;
    rosterBox.replaceChildren(el("div", { class: "muted" }, "共 " + pets.length + " 只；同一本体有多只时默认用战斗力最高的。"),
      el("div", { class: "sim-lib-list" }, pets.map((p) => el("div", { class: "sim-lib-item" },
        shortName(p.name), el("div", { class: "muted" }, "战斗力 " + fmt(p.power_max))))));
  } catch (err) { rosterBox.replaceChildren(); showError(rosterBox, err); }
}

export function openOpponentImport(onDone) {
  openModal("从抓包导入对手", async (box, close) => {
    const listBox = el("div", {});
    const port = el("input", { type: "number", value: 8001, style: "width:90px" });
    const select = el("select", {});
    box.append(el("div", { class: "controls" }, "抓包：", select, "　游戏端口：", port,
      el("button", { onclick: read }, "读取对手")), listBox, el("div", { class: "controls" }, el("button", { onclick: close }, "关闭")));
    try {
      const files = (await api.captures()).files;
      if (!files.length) select.append(el("option", { value: "" }, "capture/ 下没有抓包文件"));
      files.forEach((f) => select.append(el("option", { value: f.name },
        f.name + "（" + (f.size / 1048576).toFixed(1) + " MB，" + new Date(f.mtime * 1000).toLocaleString("zh-CN", { hour12: false }) + "）")));
    } catch (err) { showError(listBox, err); }
    async function read() {
      listBox.replaceChildren(el("div", { class: "muted" }, "解析中…"));
      try {
        const names = Object.fromEntries((await loadCatalog()).map((p) => [p.race_id, p.name]));
        const opps = (await api.opponents(select.value, port.value)).opponents;
        listBox.replaceChildren(...opps.map((o) => el("div", { class: "sim-card" },
          el("div", {}, el("b", {}, o.name || "（无名）"), "　UID " + o.uid + (o.warnings.length ? "　警告 " + o.warnings.length + " 条" : "")),
          renderGrid(1, normalizeSide({ formation: o.formation }), { size: "small", names }),
          el("button", { onclick: () => {
            setSide(1, normalizeSide({ formation: o.formation, affix: (o.extra || {}).affix || 0,
              pvp: { pcap: select.value, uid: o.uid, port: Number(port.value) || 8001 } }));
            close(); if (onDone) onDone();
          } }, "使用这个对手"))));
      } catch (err) { listBox.replaceChildren(); showError(listBox, err); }
    }
  });
}
```

- [ ] **Step 2: 浏览器核对**：主界面切到「排位赛」→ 左阵「布阵」显示代码导入与背包（背包不存在时显示中文提示）；右阵「从抓包导入对手」弹窗列出 `capture/` 文件（执行者不能读 `capture/`：只核对「没有抓包文件」的提示与错误显示；真实抓包由 Claude 验收）。

- [ ] **Step 3: 全量 pytest**（不提交）

---

### Task 9: 主界面 `home.js` 与结果页 `result.js`

**Files:**
- Create: `web/js/sim/home.js`、`web/js/sim/result.js`（覆盖最小版本）
- Test: `tests/sim/test_webserver.py` 的 `test_sim_static_files_served`（Task 1 已写）此时应通过

**Interfaces:**
- Consumes: 前面所有模块；`api.presets/simulate/lineups/saveLineups/simRuns/simBattle/unitPreview`；`replay.mountReplay`
- Produces：
  - `home.render(c)`：顶部场景下拉（`api.presets().scenes`，变更写 `store.scene`）、批量场数（1–200，默认 10）、种子（空 = 随机）；左右两张卡片（`renderGrid(team, side, {size: "small", names})`、英雄技号或「无」、全阵速度（对本方每个非白板单位取 `api.unitPreview(race).panel.速度` 求和，取不到的跳过并在数字后加「*」；结果缓存在模块 `Map` 里）、阵型加成名、`lineupErrors` 黄框；按钮：试用场景「布阵」「加成设置」；PVP 场景左阵「布阵」（进编辑器，右栏是代码导入）「加成设置」，右阵「从抓包导入对手」（`pvp.openOpponentImport(redraw)`）与「加成设置」；中间「开始战斗」：任一方有 `lineupErrors`、或 PVP 时左阵没有 `pvp.code`/右阵没有 `pvp.pcap`，按钮禁用并在 `title` 写原因。点击 → 按钮变「运行中…」禁用 → `api.simulate({scene, left, right, n, seed})` → `store.rememberRequest(result.run, body)` → `location.hash = "#/sim/result?run=" + 编码后的 run`；失败用 `showError` 显示（含 details）。底部：已保存阵容槽 `左阵 1–5`、`右阵 1–5`（`api.lineups()`；有内容的显示主精灵数，点「载入」→ `setSide`，「存到此槽」→ 改对应项后 `api.saveLineups`）；最下方「历次运行」：`api.simRuns()` 前 10 条（时间、场景、场数、胜场），点击进结果页。页面顶部固定提示「独立运行结果未经整场验证，仅供参考」。
  - `result.render(c, params)`：`run = params.get("run")`，数据取 `api.simSummary(run)`（Task 1 的新接口，内容即当时 `/api/simulate` 的返回体）；读取失败用 `showError` 显示。内容：
    1. 汇总条：场景、场数、种子、左胜/右胜与胜率、平均回合、平均存活 `[左, 右]`、失败场数；固定提示「独立运行结果未经整场验证，仅供参考」。
    2. 「不支持」：`summary.unsupported_total > 0` 时黄框，点开列出 `unsupported_by_unit`（键 → 次数）。
    3. 警告：`warnings` 非空时折叠列出。
    4. 单位统计表：阵营、单位、存活率（百分比）、平均输出、平均承伤、平均出手、平均死亡回合；点表头按该列排序（再点倒序）。
    5. 各场列表：序号、种子、胜方（左/右/—）、原因、回合、存活 `左:右`、不支持数、错误；每行「回放」按钮 → 页面下方容器显示「加载中…」→ `api.simBattle(run, i)` → `mountReplay(容器, {units, log, checks: [], damage_samples: [], battle_id: "第 " + (i+1) + " 场", status: 胜负文字}, {module: null, title: "回放"})`；失败场次不显示回放按钮。
    6. 「复制为试用实验单」：用 `store.requestOf(run)` 生成纯文本（场景、场数、种子、双方逐格「N 号格：名称（关联种类）」、白板五项与属性/攻击类型、增减插件、英雄技、通灵技、元能技、阵型加成名、场景插件开关、导出的阵型代码——逐方调用 `api.encodeCode`，失败写「无法导出」）；`navigator.clipboard.writeText`，失败则弹出文本框供手动复制。取不到请求时按钮禁用并提示「原始布阵不可用（只在本浏览器运行过的结果可复制）」。

- [ ] **Step 1: 实现 `web/js/sim/home.js`**

```js
// 试用主界面：场景、批量参数、左右阵卡片、开始战斗、已存阵容、历次运行
import { api } from "../api.js";
import { el, fmt, shortName, showError } from "../util.js";
import { AFFIXES, TRIAL_SCENE } from "./consts.js";
import { lineupErrors, normalizeSide } from "./side.js";
import { getState, rememberRequest, setSide, setState, sideOf } from "./store.js";
import { renderGrid } from "./grid.js";
import { loadCatalog } from "./library.js";
import { openAffix } from "./affix.js";
import { openOpponentImport } from "./pvp.js";

const speedCache = new Map();

async function teamSpeed(side) {
  let total = 0, partial = false;
  const races = [];
  side.formation.ps.forEach((e) => { races.push(e.r); if (e.a) races.push(e.a.r); });
  for (const r of races) {
    if (r === 166645) continue;
    if (!speedCache.has(r)) {
      try { speedCache.set(r, (await api.unitPreview(r)).panel["速度"] || 0); } catch (e) { speedCache.set(r, null); }
    }
    const v = speedCache.get(r);
    if (v == null) partial = true; else total += v;
  }
  return fmt(Math.round(total)) + (partial ? "*" : "");
}

export async function render(c) {
  let scenes = [{ name: TRIAL_SCENE, lineup: null, plugins: { "0": [], "1": [] } }];
  let names = {};
  const top = el("div", {});
  c.replaceChildren(el("h2", {}, "试用模拟　", el("a", { href: "#/" }, "← 返回查看器")),
    el("div", { class: "notice" }, "独立运行结果未经整场验证，仅供参考"), top);
  try { scenes = (await api.presets()).scenes; names = Object.fromEntries((await loadCatalog()).map((p) => [p.race_id, p.name])); }
  catch (err) { showError(top, err); return; }
  const body = el("div", {});
  top.append(body);

  async function draw() {
    const st = getState();
    const scene = scenes.find((s) => s.name === st.scene) || scenes[0];
    const pvp = scene.name !== TRIAL_SCENE;
    const reasons = [];
    for (const team of [0, 1]) lineupErrors(sideOf(team), scene.lineup).forEach((e) => reasons.push((team ? "右阵：" : "左阵：") + e));
    if (pvp && !(sideOf(0).pvp && sideOf(0).pvp.code)) reasons.push("左阵：先导入我方阵型代码");
    if (pvp && !(sideOf(1).pvp && sideOf(1).pvp.pcap)) reasons.push("右阵：先从抓包导入对手");
    if (!sideOf(0).formation.ps.length || !sideOf(1).formation.ps.length) reasons.push("双方都要至少上阵 1 只");
    const msg = el("div", {});
    const startBtn = el("button", { class: "big-link", disabled: reasons.length > 0, title: reasons.join("；"), onclick: async () => {
      const body2 = { scene: st.scene, left: sideOf(0), right: sideOf(1), n: st.n, seed: st.seed };
      startBtn.disabled = true; startBtn.textContent = "运行中…"; msg.replaceChildren();
      try {
        const result = await api.simulate(body2);
        rememberRequest(result.run, body2);
        location.hash = "#/sim/result?run=" + encodeURIComponent(result.run);
      } catch (err) { showError(msg, err); startBtn.disabled = false; startBtn.textContent = "开始战斗"; }
    } }, "开始战斗");
    const card = async (team) => {
      const side = sideOf(team);
      const buttons = [];
      if (!pvp || team === 0) buttons.push(el("button", { onclick: () => { location.hash = "#/sim/edit?side=" + team; } }, "布阵"));
      if (pvp && team === 1) buttons.push(el("button", { onclick: () => openOpponentImport(draw) }, "从抓包导入对手"));
      buttons.push(el("button", { onclick: () => openAffix(team, draw) }, "加成设置"));
      const errors = lineupErrors(side, scene.lineup);
      return el("div", { class: "sim-card" },
        el("h3", {}, team === 0 ? "左阵（我方）" : "右阵（敌方）"),
        renderGrid(team, side, { size: "small", names }),
        el("div", {}, "英雄技：" + ((side.formation.sc.h || {}).i || "无") + "　全阵速度：" + (await teamSpeed(side))),
        el("div", {}, "阵型加成：" + AFFIXES[side.affix || 0] + (pvp && team === 0 ? "（PVP 我方加成暂不生效）" : "")
          + (side.pvp && side.pvp.uid ? "　对手 UID " + side.pvp.uid : "")),
        errors.length ? el("div", { class: "sim-warn" }, errors.join("；")) : null,
        el("div", { class: "controls" }, buttons));
    };
    const [leftCard, rightCard] = [await card(0), await card(1)];
    let saved = { left: [null, null, null, null, null], right: [null, null, null, null, null] };
    try { saved = await api.lineups(); } catch (e) { /* 读不到就显示空槽 */ }
    const slots = (key, team) => el("div", {}, (team ? "右阵" : "左阵") + "：", saved[key].map((s, i) => el("span", { class: "chip" },
      (i + 1) + "号 " + (s ? s.formation.ps.length + " 只" : "空") + " ",
      s ? el("a", { onclick: () => { setSide(team, normalizeSide(s)); draw(); } }, "载入") : null, " ",
      el("a", { onclick: async () => { saved[key][i] = sideOf(team); try { await api.saveLineups(saved); draw(); } catch (err) { showError(msg, err); } } }, "存到此槽"))));
    let runs = [];
    try { runs = (await api.simRuns()).runs.slice(0, 10); } catch (e) { runs = []; }
    body.replaceChildren(
      el("div", { class: "sim-top" },
        "场景：", el("select", { onchange: (e) => { setState({ scene: e.target.value }); draw(); } },
          scenes.map((s) => el("option", { value: s.name, selected: s.name === st.scene }, s.name))),
        "批量：", el("input", { type: "number", min: 1, max: 200, value: st.n, style: "width:70px",
          onchange: (e) => { const n = Math.min(200, Math.max(1, parseInt(e.target.value, 10) || 10)); setState({ n }); draw(); } }), "场",
        "种子：", el("input", { type: "number", value: st.seed == null ? "" : st.seed, placeholder: "随机", style: "width:110px",
          onchange: (e) => { const v = e.target.value.trim(); setState({ seed: v === "" ? null : parseInt(v, 10) }); } })),
      el("div", { class: "sim-sides" }, leftCard, el("div", { style: "align-self:center;text-align:center" }, startBtn,
        reasons.length ? el("div", { class: "muted" }, reasons.join("；")) : null), rightCard),
      msg,
      el("h3", {}, "已保存阵容"), slots("left", 0), slots("right", 1),
      el("h3", {}, "历次运行"),
      runs.length ? el("table", {}, el("tr", {}, el("th", {}, "运行"), el("th", {}, "场景"), el("th", {}, "场数"), el("th", {}, "左胜 / 右胜")),
        runs.map((r) => el("tr", {}, el("td", {}, el("a", { href: "#/sim/result?run=" + encodeURIComponent(r.run) }, r.run.split("/").pop())),
          el("td", {}, r.scene || "—"), el("td", { class: "num" }, r.n), el("td", { class: "num" }, (r.wins || ["—", "—"]).join(" / "))))) :
        el("div", { class: "muted" }, "还没有运行过"));
  }
  await draw();
}
```

- [ ] **Step 2: 实现 `web/js/sim/result.js`**

```js
// 结果页：汇总、不支持、单位统计、各场列表与回放、复制试用实验单
import { api } from "../api.js";
import { el, fmt, pct, shortName, showError } from "../util.js";
import { mountReplay } from "../replay.js";
import { AFFIXES, ELEMENTS, WHITEBOARD_RACE } from "./consts.js";
import { occupantsAt } from "./side.js";
import { requestOf } from "./store.js";
import { loadCatalog } from "./library.js";

async function experimentText(req) {
  const names = Object.fromEntries((await loadCatalog()).map((p) => [p.race_id, shortName(p.name)]));
  const lines = ["场景：" + req.scene + "　场数：" + req.n + "　种子：" + (req.seed == null ? "随机" : req.seed)];
  for (const [team, side] of [[0, req.left], [1, req.right]]) {
    lines.push("", (team ? "右阵（敌方）" : "左阵（我方）") + "　阵型加成：" + AFFIXES[side.affix || 0]);
    for (let slot = 0; slot < 9; slot++) {
      occupantsAt(side, slot).forEach((o) => {
        const extra = side.extras[o.key] || {};
        let line = "  " + (slot + 1) + " 号格：" + (names[o.race] || o.race) + (o.role === "link" ? "（" + o.kind + "）" : "");
        if (o.race === WHITEBOARD_RACE && extra.whiteboard) {
          const w = extra.whiteboard;
          line += "　生命 " + fmt(w["生命"]) + "，物攻 " + fmt(w["超物攻"]) + "，魔攻 " + fmt(w["超魔攻"]) + "，物防 " + fmt(w["超物防"]) + "，魔防 " + fmt(w["超魔防"])
            + "，" + (ELEMENTS[w.element] || "神无极") + "，" + (w.attack_kind === "物" ? "物理" : "魔法");
        }
        if ((extra.plugins_add || []).length) line += "　加插件 " + extra.plugins_add.join("、");
        if ((extra.plugins_remove || []).length) line += "　去插件 " + extra.plugins_remove.join("、");
        lines.push(line);
      });
    }
    const sc = side.formation.sc || {};
    lines.push("  英雄技 " + ((sc.h || {}).i || "无") + "　通灵技 " + ((sc.p || {}).i || "不指定")
      + "　元能技 " + (((sc.ts || {}).s || [])[0] ? sc.ts.s[0].i + "（目标 " + (sc.ts.s[0].s[0].p + 1) + " 号格）" : "无"));
    if (side.scene_plugins_off.length) lines.push("  关闭场景插件：" + side.scene_plugins_off.join("、"));
    if (side.scene_plugins_add.length) lines.push("  追加场景插件：" + side.scene_plugins_add.join("、"));
    try { lines.push("  阵型代码：" + (await api.encodeCode(side.formation)).code + "（待游戏验证）"); }
    catch (e) { lines.push("  阵型代码：无法导出"); }
  }
  return lines.join("\n");
}

export async function render(c, params) {
  const run = params.get("run");
  c.replaceChildren(el("h2", {}, "模拟结果　", el("a", { href: "#/sim" }, "← 返回试用模拟")),
    el("div", { class: "notice" }, "独立运行结果未经整场验证，仅供参考"));
  let data;
  try { data = await api.simSummary(run); } catch (err) { showError(c, err); return; }
  const s = data.summary;
  {
    const n = data.n - s.failed;
    c.append(el("div", { class: "sim-card" },
      "场景 " + data.scene + "　共 " + data.n + " 场　种子 " + data.seed + "　左胜 " + s.wins[0] + "（" + pct(s.wins[0], n) + "）　右胜 " + s.wins[1]
        + "（" + pct(s.wins[1], n) + "）　平均回合 " + fmt(s.avg_rounds) + "　平均存活 " + (s.avg_alive || []).map(fmt).join(" : ")
        + (s.failed ? "　失败 " + s.failed + " 场" : "")));
    if (s.unsupported_total > 0) {
      c.append(el("details", { class: "sim-warn" }, el("summary", {}, "有 " + s.unsupported_total + " 处「不支持」的机制，结果可能失真（点开查看）"),
        el("ul", {}, Object.entries(s.unsupported_by_unit).map(([k, v]) => el("li", {}, k + "：" + v + " 次")))));
    }
    if ((data.warnings || []).length) {
      c.append(el("details", {}, el("summary", {}, "构建输入时的警告 " + data.warnings.length + " 条"), el("ul", {}, data.warnings.map((w) => el("li", {}, w)))));
    }
    const cols = [["team", "阵营"], ["name", "单位"], ["alive_rate", "存活率"], ["avg_damage_dealt", "平均输出"], ["avg_damage_taken", "平均承伤"],
      ["avg_actions", "平均出手"], ["avg_death_round", "平均死亡回合"]];
    let sortKey = null, desc = true;
    const tableBox = el("div", { class: "scroll" });
    const drawTable = () => {
      const rows = data.units.slice();
      if (sortKey) rows.sort((a, b) => ((a[sortKey] ?? -1) - (b[sortKey] ?? -1)) * (desc ? -1 : 1));
      tableBox.replaceChildren(el("table", {}, el("tr", {}, cols.map(([k, label]) => el("th", { class: "num", style: "cursor:pointer",
        onclick: () => { desc = sortKey === k ? !desc : true; sortKey = k; drawTable(); } }, label))),
        rows.map((u) => el("tr", {}, el("td", {}, u.team ? "右" : "左"), el("td", {}, shortName(u.name)),
          el("td", { class: "num" }, u.alive_rate == null ? "—" : (u.alive_rate * 100).toFixed(0) + "%"),
          el("td", { class: "num" }, fmt(Math.round(u.avg_damage_dealt || 0))), el("td", { class: "num" }, fmt(Math.round(u.avg_damage_taken || 0))),
          el("td", { class: "num" }, fmt(u.avg_actions)), el("td", { class: "num" }, fmt(u.avg_death_round))))));
    };
    c.append(el("h3", {}, "单位统计（成功场次平均）"), tableBox);
    drawTable();
  }
  const replayBox = el("div", {});
  const battles = data.battles || [];
  {
    c.append(el("h3", {}, "各场"), el("table", {}, el("tr", {}, ["#", "种子", "胜方", "原因", "回合", "存活", "不支持", ""].map((h) => el("th", {}, h))),
      battles.map((b) => el("tr", {}, el("td", {}, b.i + 1), el("td", {}, b.seed), el("td", {}, b.winner === 0 ? "左" : b.winner === 1 ? "右" : "—"),
        el("td", {}, b.error || b.reason || "—"), el("td", { class: "num" }, b.rounds ?? "—"), el("td", {}, b.alive ? b.alive.join(" : ") : "—"),
        el("td", { class: "num" }, b.unsupported), el("td", {}, b.error ? null : el("button", { onclick: () => showBattle(b.i) }, "回放"))))));
  }
  const req = requestOf(run);
  c.append(el("div", { class: "controls" }, el("button", { disabled: !req, title: req ? "" : "原始布阵不可用（只在本浏览器运行过的结果可复制）",
    onclick: async () => {
      const text = await experimentText(req);
      try { await navigator.clipboard.writeText(text); alert("已复制试用实验单"); }
      catch (e) { const ta = el("textarea", { rows: 12, style: "width:100%" }, text); c.append(ta); ta.select(); }
    } }, "复制为试用实验单")), replayBox);

  async function showBattle(i) {
    replayBox.replaceChildren(el("div", { class: "muted" }, "加载第 " + (i + 1) + " 场…"));
    try {
      const b = await api.simBattle(run, i);
      replayBox.replaceChildren();
      mountReplay(replayBox, { units: b.units, log: b.log, checks: [], damage_samples: [],
        battle_id: "第 " + (i + 1) + " 场", status: (b.winner === 0 ? "左胜" : b.winner === 1 ? "右胜" : "—") + "（" + (b.reason || "") + "）" },
        { module: null, title: "回放" });
      replayBox.scrollIntoView({ behavior: "smooth" });
    } catch (err) { replayBox.replaceChildren(); showError(replayBox, err); }
  }
}
```

- [ ] **Step 3: 跑 `test_sim_static_files_served`** 与全量 pytest，全部通过。

- [ ] **Step 4: 浏览器核对**（有官方资源时）：`#/sim` 放 1 只精灵对白板，批量 3 场「开始战斗」→ 跳到结果页，有汇总、单位统计（点表头能排序）、3 行各场；点「回放」出现九宫格与时间轴；「复制为试用实验单」生成文本；回主界面「历次运行」出现这次；左阵存到 1 号槽，刷新页面后「载入」能恢复。故意让右阵放 2 只白板，「开始战斗」应禁用并在旁边写原因；把白板生命改到范围外（直接改 localStorage 或用开发者工具）后运行，后端 400 的 details 逐条列出。

- [ ] **Step 5: 汇报**（不提交）：改动清单、pytest 结果、两个自检页结果、浏览器核对结果、与计划不一致处、已知未完成项。

---

## 自查记录（计划作者）

- 规格第六节覆盖：主界面（场景、批量、种子、两张卡片、速度、开始战斗、已存阵容）→ Task 9；布阵器三栏（通灵技、英雄技、契约兽、元能技、幻元技灰、加成；九宫格；精灵库；导入/导出；下阵）→ Task 5/6；加成设置 → Task 7；PVP（代码 + 背包、抓包导入对手）→ Task 8；结果页（汇总、不支持、单位统计排序、各场、回放、实验单）→ Task 9；首页入口 → Task 2。
- 规格之外的细化：catalog 加 `psychic_skill`/`hero_skill`（通灵技下拉需要）；新增 `GET /api/sim-summary`（结果页读 `summary.json`，刷新、从历次运行进入都能看完整统计）。
- 已知不做：PVP 我方阵型加成、我方增减养成插件（后端 `/api/simulate` 尚未接 `left_extras`/我方 affix，第 1 批遗留）；拼音搜索；幻元技；战力。
