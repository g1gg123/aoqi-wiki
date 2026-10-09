# 战报重放查看器（第一版）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **本计划的执行者是 DeepSeek Harness**：按任务顺序做，每个任务做完跑该任务的测试和全量测试；**不要提交**（原模板里的 commit 步骤一律改为「跑测试」），全部完成后汇报改动清单、测试结果、已知未完成项。

**Goal:** 做一个本地网页，查看回归总览、对比两次回归、逐步查看单场重放（差异列表 + 九宫格 + 时间轴 + 详情）。

**Architecture:** `web_main.py` 用标准库 `http.server` 起服务（只监听 127.0.0.1）；`aoqi_sim/webdata.py` 是纯函数（扫描目录、汇总、对比、读重放、路径校验）；`aoqi_sim/webserver.py` 把 URL 转给 webdata 并提供 `web/` 下的静态文件；前端是原生 HTML/CSS/JS（ES 模块，hash 路由），局面折叠在 `web/js/state.js`（纯函数）。引擎只改 `replay.py` 两处：日志事件带 `record`、`MAX_DIFFS` 提到 500。

**Tech Stack:** Python 3.8 标准库（`http.server`、`json`、`os`、`urllib`）、pytest；原生 JS（ES2017，浏览器原生模块）、CSS 变量。

**Spec:** `docs/superpowers/specs/2026-10-09-replay-viewer-design.md`（先通读一遍，接口与页面细节以规格为准）

## Global Constraints

- 只用 Python 标准库 + 原生 HTML/CSS/JS；不引入第三方库、不需要构建、不访问外网（不要用 CDN）。
- 代码兼容 **Python 3.8**：不用 `list[int]` 这类运行时泛型注解，不用 `match`，不用 `str.removeprefix`。
- 代码注释、日志、报错、界面文字一律**简体中文**。
- **禁止读取 `capture/`、`output/` 目录；不联网；不要 git 提交。** 只在 `codex/web-viewer` 分支的工作树里改。
- 服务只监听 `127.0.0.1`；默认端口 8765；`--root` 默认是程序所在目录下的 `output`。
- 所有接口路径参数都是相对 `--root` 的路径，越界（绝对路径、含 `..`、规范化后不在 root 内）→ 400。
- 测试命令：`PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider`（`tests/client` 偶发 Windows access violation，重跑即可）。
- 不改 `aoqi_sim/replay.py` 以外的引擎代码。

## Review Focus

1. **`input` 路径指向 root 外或文件不存在**（真实数据里 `input` 是另一台机器/目录的绝对路径很常见）→ 单场页照常打开，九宫格处显示中文原因。→ Task 5 测试 `test_load_replay_units_outside_root` / `test_load_replay_units_missing`。
2. **回归目录里某场 `replay.json` 损坏或缺 `checks`**（回归中途被中断）→ 总览照常显示其他场次，坏的场次列在 `errors`。→ Task 3 测试 `test_summarize_run_bad_case_goes_to_errors`。
3. **旧版 `replay.json` 的日志没有 `record` 字段** → 页面提示并按 `(round, turn)` 近似定位，不报 JS 错误。→ Task 7 的 `fixture` 里保留一份「旧版」单份重放，Task 11 手动核对。
4. **日志里出现 `units` 中没有的 uid**（引擎新建的伴生单位）或单位 `initial` 为 `null`（合成数据）→ 局面折叠不崩，单位放进「未定位单位」或按面板生命兜底。→ Task 9 的 `state.js` 自检脚本 `web/js/state.selftest.html`。
5. **端口被占用** → 中文报错并以退出码 1 退出，而不是抛 Python 回溯。→ Task 6 测试 `test_main_port_in_use`。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `aoqi_sim/replay.py`（改） | 日志事件加 `record`；`MAX_DIFFS = 500` |
| `aoqi_sim/webdata.py`（新） | `WebDataError`、`resolve`、`list_runs`、`summarize_run`、`compare_runs`、`load_replay` |
| `aoqi_sim/webserver.py`（新） | `make_handler(root, web_dir)`、`serve(root, port, web_dir)` |
| `web_main.py`（新） | 命令行入口 |
| `tools/regress_summary.py`（改） | 改为调用 `webdata.summarize_run`，输出不变 |
| `tools/compare_replay_checks.py`（改） | 改为调用 `webdata.compare_runs`，输出不变 |
| `tests/sim/fixtures/web/build_fixture.py`（新） | 用真实 `replay()` 生成合成样例 |
| `tests/sim/fixtures/web/**`（生成并提交） | 合成回归目录 `regress/demo/out/{case-a,case-b}`、`regress/demo2/out/…`、单份重放 `sim/single`、旧版 `old/legacy`、输入 `inputs/` |
| `web/index.html`、`web/app.css` | 外壳与样式 |
| `web/js/api.js`、`main.js` | fetch 封装、hash 路由 |
| `web/js/runs.js`、`overview.js`、`compare.js` | 首页、总览、对比 |
| `web/js/state.js`、`state.selftest.html` | 局面折叠（纯函数）与浏览器自检页 |
| `web/js/board.js`、`timeline.js`、`detail.js`、`replay.js` | 九宫格、时间轴、详情面板、单场页组装 |
| `tests/sim/test_replay_record.py`、`test_webdata.py`、`test_webserver.py`（新） | 测试 |

---

### Task 1: 重放日志带战报记录号，差异上限 500

**Files:**
- Modify: `aoqi_sim/replay.py`（`MAX_DIFFS` 定义处约第 27 行；`replay()` 主循环 `for position, rec in enumerate(actions):` 约第 497 行；函数末尾 `return {...}` 前）
- Test: `tests/sim/test_replay_record.py`

**Interfaces:**
- Produces: `replay()` 返回的 `log` 中每个事件都有键 `record`（int 或 `None`）；`MAX_DIFFS == 500`。

- [ ] **Step 1: 写失败测试**

```python
"""重放日志的战报记录号与差异上限（合成数据）。"""
from aoqi_sim import replay as replay_mod
from aoqi_sim.replay import replay
from tests.sim.simbuild import make_input, make_unit
from tests.sim.test_replay import battle, good_records, rec


def _units():
    return [make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0, hp=10 ** 6)]


def test_every_log_event_has_record():
    result = replay(make_input(_units()), battle(good_records()), {})
    assert result["log"]
    assert all("record" in e for e in result["log"])


def test_opening_events_have_no_record_and_actions_have_their_own():
    result = replay(make_input(_units()), battle(good_records()), {})
    opening = [e for e in result["log"] if e["type"] == "开战"]
    assert opening and all(e["record"] is None for e in opening)
    actions = [e for e in result["log"] if e["type"] == "出手"]
    assert [e["record"] for e in actions] == [1, 2, 3]
    for e in result["log"]:
        if e["type"] == "伤害":
            assert e["record"] in (1, 2, 3)


def test_max_diffs_is_500():
    assert replay_mod.MAX_DIFFS == 500


def test_check_keeps_more_than_20_differences():
    check = replay_mod._Check("x", "测试")
    for i in range(30):
        check.check(False, {"record": i}, 1, 2)
    assert len(check.result()["differences"]) == 30
```

- [ ] **Step 2: 跑测试确认失败**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_replay_record.py`
Expected: 4 个都 FAIL（`KeyError`/断言失败）

- [ ] **Step 3: 实现**

把 `MAX_DIFFS = 20` 改为：

```python
MAX_DIFFS = 500                                  # 每个检查模块最多保存的差异条数（查看器要能列出全部）
```

在 `replay()` 里 `eng.begin()` 之后、`for position, rec in enumerate(actions):` 之前加：

```python
    # 查看器按战报记录号把日志与差异对齐：每处理完一条记录，把这段新增的日志标上它的记录号；
    # 开战到第一条记录之前的日志标 None。暂存后执行的通灵等效果记在执行时所在的那条记录上（近似）。
    tag_state = {"tagged": 0, "record": None}

    def tag_log(next_record):
        for event in eng.log[tag_state["tagged"]:]:
            event.setdefault("record", tag_state["record"])
        tag_state["tagged"] = len(eng.log)
        tag_state["record"] = next_record
```

在循环体第一行（`where = ...` 之前）加：

```python
        tag_log(rec.get("index"))
```

在函数末尾 `_close_psychic_soul_window(...)` 之后、`return {` 之前加：

```python
    tag_log(None)
```

说明：循环体开头调用时，先把**上一条**记录期间新增的日志标成上一条的记录号，再把「当前记录号」切换为这一条；`continue` 分支因此也被覆盖。

- [ ] **Step 4: 跑测试确认通过**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_replay_record.py tests/sim/test_replay.py tests/sim/test_damage_samples.py`
Expected: 全部 PASS

- [ ] **Step 5: 全量测试**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider`
Expected: 全部 PASS（不提交）

---

### Task 2: webdata 路径校验与目录扫描

**Files:**
- Create: `aoqi_sim/webdata.py`
- Test: `tests/sim/test_webdata.py`

**Interfaces:**
- Produces:
  - `class WebDataError(ValueError)`
  - `resolve(root: str, rel: str) -> str`：返回规范化绝对路径；越界抛 `WebDataError`
  - `list_runs(root: str) -> dict`：`{"regressions": [...], "replays": [...]}`，字段见规格第三节。
    **识别规则（细化规格）**：回归目录 = 自身没有 `replay.json`，且（有 `summary.json` 且 ≥1 个场次子目录，或 ≥2 个场次子目录）；单份重放 = 含 `replay.json` 且父目录没有 `summary.json` 的目录（所以 `output/sim/trial-35/replay-1` 这类既在分组「sim/trial-35」里，也单独列出）。

- [ ] **Step 1: 写失败测试**

```python
"""查看器数据层（合成目录）。"""
import json
import os

import pytest

from aoqi_sim import webdata
from aoqi_sim.webdata import WebDataError


def write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False)


def checks(*items):
    """items: (key, name, matched, checked)。"""
    return [{"key": k, "name": n, "matched": m, "checked": c, "skipped": {}, "differences": []}
            for k, n, m, c in items]


def make_replay(path, items, **extra):
    data = {"status": "诊断（对照模式）", "battle_id": 1, "checks": checks(*items),
            "damage_samples": [], "log": [], "diagnostics": [], "input": None, "inspection": None}
    data.update(extra)
    write_json(os.path.join(path, "replay.json"), data)


@pytest.fixture
def root(tmp_path):
    r = str(tmp_path)
    run = os.path.join(r, "regress", "r1", "out")
    make_replay(os.path.join(run, "c1"), [("damage_single", "伤害（单目标）", 8, 10), ("vigour", "气势", 5, 5)])
    make_replay(os.path.join(run, "c2"), [("damage_single", "伤害（单目标）", 1, 4), ("vigour", "气势", 3, 6)])
    write_json(os.path.join(run, "summary.json"), {"c1": [8, 10, 9], "c2": [1, 4, 4]})
    make_replay(os.path.join(r, "sim", "one"), [("vigour", "气势", 1, 1)])
    return r


def test_resolve_accepts_inside(root):
    assert webdata.resolve(root, "sim/one") == os.path.join(os.path.realpath(root), "sim", "one")


@pytest.mark.parametrize("bad", ["../x", "sim/../../x", "/etc", "C:/Windows", "C:\\Windows", ""])
def test_resolve_rejects_outside(root, bad):
    with pytest.raises(WebDataError):
        webdata.resolve(root, bad)


def test_list_runs(root):
    runs = webdata.list_runs(root)
    assert [r["path"] for r in runs["regressions"]] == ["regress/r1/out"]
    reg = runs["regressions"][0]
    assert (reg["cases"], reg["exact"], reg["total"], reg["fit"]) == (2, 9, 14, 13)
    assert [r["path"] for r in runs["replays"]] == ["sim/one"]


def test_list_runs_old_summary_has_no_fit(root):
    write_json(os.path.join(root, "regress", "r1", "out", "summary.json"), {"c1": [8, 10], "c2": [1, 4]})
    reg = webdata.list_runs(root)["regressions"][0]
    assert (reg["exact"], reg["total"], reg["fit"]) == (9, 14, None)


def test_list_runs_without_summary(root):
    os.remove(os.path.join(root, "regress", "r1", "out", "summary.json"))
    runs = webdata.list_runs(root)
    reg = runs["regressions"][0]
    assert (reg["exact"], reg["total"], reg["fit"]) == (None, None, None)
    # 没有 summary.json 的分组，其中各场也作为单份重放列出
    assert {r["path"] for r in runs["replays"]} == {"sim/one", "regress/r1/out/c1", "regress/r1/out/c2"}


def test_single_child_without_summary_is_not_regression(root):
    make_replay(os.path.join(root, "solo", "x"), [("vigour", "气势", 1, 1)])
    runs = webdata.list_runs(root)
    assert "solo" not in [r["path"] for r in runs["regressions"]]
    assert "solo/x" in [r["path"] for r in runs["replays"]]
```

- [ ] **Step 2: 跑测试确认失败**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_webdata.py`
Expected: FAIL（`ModuleNotFoundError: aoqi_sim.webdata`）

- [ ] **Step 3: 实现**

```python
"""战报重放查看器的数据层：路径校验、扫描回归目录、汇总、对比、读单场重放。

全部是纯函数（只读文件），不依赖 HTTP；webserver.py 把 URL 转到这里。
"""
import json
import os

SCAN_DEPTH = 5                                   # 扫描目录的最大深度
SKIP_DIRS = ("inputs",)                          # 回归的重建输入目录，不含 replay.json，跳过以省时间


class WebDataError(ValueError):
    """请求参数不合法（越界路径等），对应 HTTP 400。"""


def resolve(root, rel):
    """把相对 root 的路径转成绝对路径；拒绝空路径、绝对路径、含 .. 的路径和越界路径。"""
    if not isinstance(rel, str) or not rel.strip():
        raise WebDataError("路径不能为空")
    text = rel.replace("\\", "/")
    if text.startswith("/") or (len(text) > 1 and text[1] == ":"):
        raise WebDataError("只接受相对路径：%s" % rel)
    if ".." in text.split("/"):
        raise WebDataError("路径不能包含 ..：%s" % rel)
    base = os.path.realpath(root)
    full = os.path.realpath(os.path.join(base, *[p for p in text.split("/") if p]))
    if full != base and not full.startswith(base + os.sep):
        raise WebDataError("路径越界：%s" % rel)
    return full


def _rel(root, path):
    return os.path.relpath(path, os.path.realpath(root)).replace(os.sep, "/")


def _read_json(path):
    with open(path, encoding="utf-8") as f:
        return json.load(f)


def _summary_totals(run_dir):
    """读 tools/trial_regress.py 写的 summary.json：{场次: [逐点相等, 样本数(, 含区间)]}。"""
    path = os.path.join(run_dir, "summary.json")
    if not os.path.exists(path):
        return None, None, None
    data = _read_json(path)
    exact = sum(v[0] for v in data.values())
    total = sum(v[1] for v in data.values())
    fit = sum(v[2] for v in data.values()) if all(len(v) >= 3 for v in data.values()) else None
    return exact, total, fit


def _case_dirs(run_dir):
    """回归目录下含 replay.json 的直接子目录名，按名称排序。"""
    return sorted(name for name in os.listdir(run_dir)
                  if os.path.isfile(os.path.join(run_dir, name, "replay.json")))


def list_runs(root):
    """扫描 root：回归目录（子目录含 replay.json）与单份重放（自身含 replay.json），各按修改时间倒序。"""
    base = os.path.realpath(root)
    regressions, replays = [], []
    for current, dirs, files in os.walk(base):
        depth = 0 if current == base else _rel(base, current).count("/") + 1
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS) if depth < SCAN_DEPTH else []
        if "replay.json" in files:
            continue
        cases = _case_dirs(current)
        has_summary = os.path.exists(os.path.join(current, "summary.json"))
        if (has_summary and cases) or len(cases) >= 2:
            exact, total, fit = _summary_totals(current)
            regressions.append({"path": _rel(base, current), "mtime": os.path.getmtime(current),
                                "cases": len(cases), "exact": exact, "total": total, "fit": fit})
    for current, dirs, files in os.walk(base):
        depth = 0 if current == base else _rel(base, current).count("/") + 1
        dirs[:] = sorted(d for d in dirs if d not in SKIP_DIRS) if depth < SCAN_DEPTH else []
        parent_summary = os.path.exists(os.path.join(os.path.dirname(current), "summary.json"))
        if "replay.json" in files and not parent_summary:
            replays.append({"path": _rel(base, current),
                            "mtime": os.path.getmtime(os.path.join(current, "replay.json"))})
    regressions.sort(key=lambda r: -r["mtime"])
    replays.sort(key=lambda r: -r["mtime"])
    return {"regressions": regressions, "replays": replays}
```

- [ ] **Step 4: 跑测试确认通过**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_webdata.py`
Expected: PASS

- [ ] **Step 5: 全量测试**（不提交）

---

### Task 3: 回归汇总 `summarize_run`，`tools/regress_summary.py` 改为调用它

**Files:**
- Modify: `aoqi_sim/webdata.py`
- Modify: `tools/regress_summary.py`（整体改写，命令行输出与 `module-summary.json` 格式保持不变）
- Test: `tests/sim/test_webdata.py`

**Interfaces:**
- Consumes: Task 2 的 `resolve`、`_read_json`、`_case_dirs`、`_summary_totals`
- Produces: `summarize_run(run_dir: str) -> dict`（参数是**绝对路径**；webserver 先 `resolve`）：
  `{"cases": [场次], "modules": [{"key","name","matched","checked","lost","rate","worst": [{"case","matched","checked","lost"}]}],  # 按 lost 降序`
  `"matrix": {场次: {key: [matched, checked]}}, "totals": {"exact","total","fit"}, "errors": {场次: 原因}}`

- [ ] **Step 1: 写失败测试**（追加到 `tests/sim/test_webdata.py`）

```python
def test_summarize_run(root):
    s = webdata.summarize_run(os.path.join(root, "regress", "r1", "out"))
    assert s["cases"] == ["c1", "c2"]
    assert [m["key"] for m in s["modules"]] == ["damage_single", "vigour"]     # 失分 5 > 3
    first = s["modules"][0]
    assert (first["matched"], first["checked"], first["lost"], first["rate"]) == (9, 14, 5, 0.6429)
    assert [w["case"] for w in first["worst"]] == ["c2", "c1"]
    assert s["matrix"]["c2"]["vigour"] == [3, 6]
    assert s["totals"] == {"exact": 9, "total": 14, "fit": 13}
    assert s["errors"] == {}


def test_summarize_run_bad_case_goes_to_errors(root):
    run = os.path.join(root, "regress", "r1", "out")
    os.makedirs(os.path.join(run, "c3"))
    with open(os.path.join(run, "c3", "replay.json"), "w", encoding="utf-8") as f:
        f.write("{坏")
    s = webdata.summarize_run(run)
    assert s["cases"] == ["c1", "c2"] and "c3" in s["errors"]


def test_regress_summary_tool_output_unchanged(root, capsys):
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))
    import regress_summary
    run = os.path.join(root, "regress", "r1", "out")
    sys.argv = ["regress_summary.py", run]
    regress_summary.main()
    out = capsys.readouterr().out
    assert out.startswith("场次 2")
    data = json.load(open(os.path.join(run, "module-summary.json"), encoding="utf-8"))
    assert data["order"] == ["伤害（单目标）", "气势"]
    assert data["modules"]["气势"]["lost"] == 3
```

- [ ] **Step 2: 跑测试确认失败**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_webdata.py`
Expected: 新增 3 个 FAIL

- [ ] **Step 3: 实现**（追加到 `webdata.py`）

```python
def _load_case_checks(run_dir):
    """读每场 replay.json 的 checks；读失败的场次进 errors。"""
    cases, errors = {}, {}
    for name in _case_dirs(run_dir):
        try:
            data = _read_json(os.path.join(run_dir, name, "replay.json"))
            checks = data["checks"]
            if not isinstance(checks, list):
                raise ValueError("checks 不是列表")
            cases[name] = checks
        except (OSError, ValueError, KeyError, TypeError) as e:
            errors[name] = "读取失败：%s" % e
    return cases, errors


def summarize_run(run_dir):
    """一次回归：各模块在全部场次的一致/检验，按失分降序；另给场次 × 模块矩阵与伤害总数。"""
    cases, errors = _load_case_checks(run_dir)
    modules, matrix = {}, {}
    for name, checks in cases.items():
        row = matrix.setdefault(name, {})
        for c in checks:
            key = c.get("key") or c["name"]
            m = modules.setdefault(key, {"key": key, "name": c["name"], "matched": 0, "checked": 0, "worst": []})
            matched, checked = c.get("matched") or 0, c.get("checked") or 0
            m["matched"] += matched
            m["checked"] += checked
            row[key] = [matched, checked]
            if checked > matched:
                m["worst"].append({"case": name, "matched": matched, "checked": checked, "lost": checked - matched})
    for m in modules.values():
        m["lost"] = m["checked"] - m["matched"]
        m["rate"] = round(m["matched"] / m["checked"], 4) if m["checked"] else None
        m["worst"].sort(key=lambda x: -x["lost"])
    ordered = sorted(modules.values(), key=lambda m: -m["lost"])   # sorted 稳定：同失分保留首次出现顺序
    exact, total, fit = _summary_totals(run_dir)
    return {"cases": sorted(cases), "modules": ordered, "matrix": matrix,
            "totals": {"exact": exact, "total": total, "fit": fit}, "errors": errors}
```

`tools/regress_summary.py` 整体改为：

```python
"""汇总一次 tools/trial_regress.py 输出：各检查模块在全部场次的「一致/检验」，按失分（检验 − 一致）排序。

用法：python tools/regress_summary.py <回归输出目录> [--top N]
输出：终端表格，另写 <回归输出目录>/module-summary.json。
每个模块列出失分最多的 N 场（默认 5），作为排期依据：失分最多的模块先修。
逻辑在 aoqi_sim/webdata.summarize_run（查看器共用）。
"""
import json, os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from aoqi_sim.webdata import summarize_run  # noqa: E402


def main():
    root = os.path.abspath(sys.argv[1])
    top = int(sys.argv[sys.argv.index("--top") + 1]) if "--top" in sys.argv else 5
    s = summarize_run(root)
    print("场次", len(s["cases"]))
    print("%-16s %8s %8s %6s %7s" % ("模块", "一致", "检验", "失分", "一致率"))
    for m in s["modules"]:
        rate = "-" if m["rate"] is None else "%.1f%%" % (m["rate"] * 100)
        print("%-16s %8d %8d %6d %7s" % (m["name"], m["matched"], m["checked"], m["lost"], rate))
    print()
    for m in s["modules"]:
        if not m["lost"]:
            continue
        worst = "，".join("%s %d/%d" % (c["case"], c["matched"], c["checked"]) for c in m["worst"][:top])
        print("%s 失分最多：%s" % (m["name"], worst))
    out = {"cases": len(s["cases"]), "order": [m["name"] for m in s["modules"]],
           "modules": {m["name"]: {"key": m["key"], "matched": m["matched"], "checked": m["checked"],
                                   "cases": m["worst"], "lost": m["lost"], "rate": m["rate"]}
                       for m in s["modules"]}}
    with open(os.path.join(root, "module-summary.json"), "w", encoding="utf-8") as f:
        json.dump(out, f, ensure_ascii=False, indent=1)


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: 跑测试确认通过**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_webdata.py`
Expected: PASS

- [ ] **Step 5: 全量测试**（不提交）

---

### Task 4: 两次回归对比 `compare_runs`，`tools/compare_replay_checks.py` 改为调用它

**Files:**
- Modify: `aoqi_sim/webdata.py`
- Modify: `tools/compare_replay_checks.py`（整体改写，输出格式不变）
- Test: `tests/sim/test_webdata.py`

**Interfaces:**
- Consumes: `_load_case_checks`、`_summary_totals`
- Produces: `compare_runs(a_dir: str, b_dir: str) -> dict`（绝对路径）：
  `{"a": {"exact","total","fit"}, "b": {...}, "changes": [{"case","key","name","a": [m,c] 或 None,"b": [m,c] 或 None}], "only_a": [...], "only_b": [...]}`
  `changes` 顺序：先退步（b 的一致率 < a 的一致率；一边为 None 不算退步），再其他；同类按 |b 一致 − a 一致| 降序，再按场次名、模块 key。webserver 在外层补 `"path"`。

- [ ] **Step 1: 写失败测试**

```python
def _second_run(root):
    run = os.path.join(root, "regress", "r2", "out")
    make_replay(os.path.join(run, "c1"), [("damage_single", "伤害（单目标）", 10, 10), ("vigour", "气势", 5, 5)])
    make_replay(os.path.join(run, "c2"), [("damage_single", "伤害（单目标）", 1, 4), ("vigour", "气势", 1, 6),
                                         ("damage_range", "伤害区间（随机增伤）", 2, 2)])
    make_replay(os.path.join(run, "c4"), [("vigour", "气势", 1, 1)])
    return run


def test_compare_runs(root):
    a = os.path.join(root, "regress", "r1", "out")
    c = webdata.compare_runs(a, _second_run(root))
    rows = [(x["case"], x["key"], x["a"], x["b"]) for x in c["changes"]]
    assert rows[0] == ("c2", "vigour", [3, 6], [1, 6])                  # 退步排最前
    assert ("c1", "damage_single", [8, 10], [10, 10]) in rows
    assert ("c2", "damage_range", None, [2, 2]) in rows
    assert all(x["case"] != "c1" or x["key"] != "vigour" for x in c["changes"])   # 没变化的不列
    assert c["only_a"] == [] and c["only_b"] == ["c4"]
    assert c["a"] == {"exact": 9, "total": 14, "fit": 13}


def test_compare_tool_output_unchanged(root, capsys):
    import sys
    sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "..", "tools"))
    import compare_replay_checks
    a = os.path.join(root, "regress", "r1", "out")
    b = _second_run(root)
    compare_replay_checks.main([a, b])
    lines = capsys.readouterr().out.strip().splitlines()
    assert "c2 伤害（单目标） 1/4 → 1/4" not in lines
    assert "c2 气势 3/6 → 1/6" in lines
    assert "c1 伤害（单目标） 8/10 → 10/10" in lines
```

- [ ] **Step 2: 跑测试确认失败**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_webdata.py`
Expected: 新增 2 个 FAIL

- [ ] **Step 3: 实现**（追加到 `webdata.py`）

```python
def _totals(run_dir):
    exact, total, fit = _summary_totals(run_dir)
    return {"exact": exact, "total": total, "fit": fit}


def _rate_of(pair):
    return pair[0] / pair[1] if pair and pair[1] else None


def compare_runs(a_dir, b_dir):
    """两次回归逐场、逐模块对比，只列一致数或检验数有变化的项；退步排在前面。"""
    a_cases, _ = _load_case_checks(a_dir)
    b_cases, _ = _load_case_checks(b_dir)
    changes = []
    for case in sorted(set(a_cases) & set(b_cases)):
        a_map = {(c.get("key") or c["name"]): c for c in a_cases[case]}
        b_map = {(c.get("key") or c["name"]): c for c in b_cases[case]}
        for key in list(a_map) + [k for k in b_map if k not in a_map]:
            x, y = a_map.get(key), b_map.get(key)
            pa = [x.get("matched") or 0, x.get("checked") or 0] if x else None
            pb = [y.get("matched") or 0, y.get("checked") or 0] if y else None
            if pa == pb:
                continue
            changes.append({"case": case, "key": key, "name": (y or x)["name"], "a": pa, "b": pb})

    def order(item):
        ra, rb = _rate_of(item["a"]), _rate_of(item["b"])
        worse = ra is not None and rb is not None and rb < ra
        diff = abs((item["b"] or [0])[0] - (item["a"] or [0])[0])
        return (0 if worse else 1, -diff, item["case"], item["key"])

    changes.sort(key=order)
    return {"a": _totals(a_dir), "b": _totals(b_dir), "changes": changes,
            "only_a": sorted(set(a_cases) - set(b_cases)), "only_b": sorted(set(b_cases) - set(a_cases))}
```

`tools/compare_replay_checks.py` 整体改为（保持原打印格式「场次 模块名 a一致/a检验 → b一致/b检验」，原脚本只打印旧目录里有的模块，这里保持）：

```python
"""对比两次 tools/trial_regress.py 输出目录里每场 replay.json 的各检查模块一致数，只打印有变化的。

用法：python tools/compare_replay_checks.py <旧输出目录> <新输出目录>
逻辑在 aoqi_sim/webdata.compare_runs（查看器共用）。
"""
import os, sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
from aoqi_sim.webdata import compare_runs  # noqa: E402


def main(argv=None):
    a_root, b_root = (argv or sys.argv[1:])[:2]
    result = compare_runs(os.path.abspath(a_root), os.path.abspath(b_root))
    for item in sorted(result["changes"], key=lambda x: (x["case"], x["key"])):
        if item["a"] is None:
            continue
        b = item["b"] or [None, None]
        print(item["case"], item["name"], "%s/%s → %s/%s" % (item["a"][0], item["a"][1], b[0], b[1]))


if __name__ == "__main__":
    main()
```

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 5: 读单场重放 `load_replay`

**Files:**
- Modify: `aoqi_sim/webdata.py`
- Test: `tests/sim/test_webdata.py`

**Interfaces:**
- Produces: `load_replay(root: str, replay_dir: str, program_dir: str) -> dict`：`replay_dir` 为绝对路径（已 `resolve`）。返回 `replay.json` 原样内容加 `"units"`（列表或 `None`）与 `"units_error"`（字符串或 `None`）。`input` 为相对路径时先相对 `replay_dir`、再相对 `program_dir` 找；结果必须在 root 内。每个单位只取 `uid, team, fighter_id, race_id, name, slot, element, relation, tags, initial`，再加 `max_hp`（`panel["生命"]`，无面板为 `None`）。
- `replay.json` 不存在 → `FileNotFoundError`（webserver 转 404）；JSON 坏 → `ValueError`（转 500）。

- [ ] **Step 1: 写失败测试**

```python
UNIT = {"uid": "0:1", "team": 0, "fighter_id": 1, "race_id": 7, "name": "[灵初]甲", "slot": 0,
        "element": "22", "relation": None, "tags": [], "initial": {"max_hp": 100, "hp": 100, "vigour": 50},
        "panel": {"生命": 100, "超物攻": 9}, "skills": {}, "plugins": ["x"]}


def test_load_replay_units_relative_input(root):
    write_json(os.path.join(root, "sim", "inputs", "a.json"), {"units": [UNIT]})
    make_replay(os.path.join(root, "sim", "two"), [], input="../inputs/a.json")
    r = webdata.load_replay(root, os.path.join(root, "sim", "two"), root)
    assert r["units_error"] is None
    assert r["units"] == [{"uid": "0:1", "team": 0, "fighter_id": 1, "race_id": 7, "name": "[灵初]甲",
                           "slot": 0, "element": "22", "relation": None, "tags": [],
                           "initial": {"max_hp": 100, "hp": 100, "vigour": 50}, "max_hp": 100}]
    assert r["checks"] == []


def test_load_replay_units_absolute_input_inside_root(root):
    path = os.path.join(root, "sim", "inputs", "b.json")
    write_json(path, {"units": [UNIT]})
    make_replay(os.path.join(root, "sim", "three"), [], input=path)
    assert webdata.load_replay(root, os.path.join(root, "sim", "three"), root)["units"][0]["uid"] == "0:1"


def test_load_replay_units_outside_root(root, tmp_path_factory):
    other = str(tmp_path_factory.mktemp("elsewhere"))
    path = os.path.join(other, "c.json")
    write_json(path, {"units": [UNIT]})
    make_replay(os.path.join(root, "sim", "four"), [], input=path)
    r = webdata.load_replay(root, os.path.join(root, "sim", "four"), root)
    assert r["units"] is None and "不在" in r["units_error"]


def test_load_replay_units_missing(root):
    make_replay(os.path.join(root, "sim", "five"), [], input="nope.json")
    r = webdata.load_replay(root, os.path.join(root, "sim", "five"), root)
    assert r["units"] is None and "找不到" in r["units_error"]


def test_load_replay_without_input_field(root):
    r = webdata.load_replay(root, os.path.join(root, "sim", "one"), root)
    assert r["units"] is None and r["units_error"]


def test_load_replay_missing_file(root):
    with pytest.raises(FileNotFoundError):
        webdata.load_replay(root, os.path.join(root, "sim"), root)
```

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**（追加到 `webdata.py`）

```python
UNIT_FIELDS = ("uid", "team", "fighter_id", "race_id", "name", "slot", "element", "relation", "tags", "initial")


def _inside(root, path):
    base = os.path.realpath(root)
    full = os.path.realpath(path)
    return full == base or full.startswith(base + os.sep)


def _find_input(root, replay_dir, program_dir, ref):
    """找 replay.json 的 input 文件；返回 (路径, 错误原因)。"""
    if not ref:
        return None, "重放结果没有记录输入文件，九宫格无法显示开战状态"
    candidates = [ref] if os.path.isabs(ref) else [os.path.join(replay_dir, ref), os.path.join(program_dir, ref)]
    for path in candidates:
        if os.path.isfile(path):
            if not _inside(root, path):
                return None, "输入文件不在查看器根目录内：%s" % ref
            return path, None
    return None, "找不到输入文件：%s" % ref


def load_replay(root, replay_dir, program_dir):
    """单场 replay.json 原样返回，另加 units（输入文件中的单位静态信息）与 units_error。"""
    data = _read_json(os.path.join(replay_dir, "replay.json"))
    path, error = _find_input(root, replay_dir, program_dir, data.get("input"))
    units = None
    if path is not None:
        try:
            raw = _read_json(path).get("units") or []
            units = []
            for u in raw:
                item = {k: u.get(k) for k in UNIT_FIELDS}
                item["max_hp"] = (u.get("panel") or {}).get("生命")
                units.append(item)
        except (OSError, ValueError, AttributeError) as e:
            units, error = None, "输入文件读取失败：%s" % e
    data["units"], data["units_error"] = units, error
    return data
```

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 6: HTTP 服务与入口

**Files:**
- Create: `aoqi_sim/webserver.py`、`web_main.py`
- Create（占位，Task 8 会写完整内容）：`web/index.html`，内容先写 `<!doctype html><meta charset="utf-8"><title>重放查看器</title>`
- Test: `tests/sim/test_webserver.py`

**Interfaces:**
- Consumes: `webdata.resolve/list_runs/summarize_run/compare_runs/load_replay/WebDataError`
- Produces:
  - `make_server(root: str, port: int, web_dir: str, program_dir: str) -> http.server.ThreadingHTTPServer`（绑定 `127.0.0.1`，`port=0` 时随机端口）
  - `web_main.main(argv=None) -> int`
  - 接口：`/api/runs`、`/api/summary?run=`、`/api/compare?a=&b=`、`/api/replay?path=`；`/` 与 `/<静态文件>` 来自 `web_dir`
  - 返回 JSON：`Content-Type: application/json; charset=utf-8`，`ensure_ascii=False`；摘要接口结果里补 `"run": 相对路径`，对比接口 `a`/`b` 里补 `"path"`

- [ ] **Step 1: 写失败测试**

```python
"""查看器 HTTP 服务（随机端口，合成目录）。"""
import json
import os
import socket
import threading
import urllib.error
import urllib.request

import pytest

from aoqi_sim.webserver import make_server
from tests.sim.test_webdata import make_replay, write_json

PROGRAM_DIR = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
WEB_DIR = os.path.join(PROGRAM_DIR, "web")


@pytest.fixture
def server(tmp_path):
    root = str(tmp_path)
    run = os.path.join(root, "regress", "r1", "out")
    make_replay(os.path.join(run, "c1"), [("vigour", "气势", 1, 2)])
    write_json(os.path.join(run, "summary.json"), {"c1": [1, 1, 1]})
    srv = make_server(root, 0, WEB_DIR, root)
    thread = threading.Thread(target=srv.serve_forever, daemon=True)
    thread.start()
    yield "http://127.0.0.1:%d" % srv.server_address[1]
    srv.shutdown()
    srv.server_close()


def get(url):
    try:
        with urllib.request.urlopen(url) as r:
            return r.status, r.headers.get("Content-Type"), r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.headers.get("Content-Type"), e.read().decode("utf-8")


def test_index(server):
    status, ctype, body = get(server + "/")
    assert status == 200 and "text/html" in ctype and "<title>" in body


def test_api_runs(server):
    status, ctype, body = get(server + "/api/runs")
    assert status == 200 and ctype.startswith("application/json")
    assert json.loads(body)["regressions"][0]["path"] == "regress/r1/out"


def test_api_summary(server):
    status, _, body = get(server + "/api/summary?run=regress/r1/out")
    data = json.loads(body)
    assert status == 200 and data["run"] == "regress/r1/out" and data["modules"][0]["key"] == "vigour"


def test_api_compare(server):
    status, _, body = get(server + "/api/compare?a=regress/r1/out&b=regress/r1/out")
    data = json.loads(body)
    assert status == 200 and data["changes"] == [] and data["a"]["path"] == "regress/r1/out"


def test_api_replay(server):
    status, _, body = get(server + "/api/replay?path=regress/r1/out/c1")
    data = json.loads(body)
    assert status == 200 and data["checks"][0]["key"] == "vigour" and data["units"] is None


@pytest.mark.parametrize("url,code", [
    ("/api/replay?path=../x", 400), ("/api/replay", 400), ("/api/replay?path=regress", 404),
    ("/api/nope", 404), ("/nope.js", 404), ("/../secret", 404)])
def test_errors(server, url, code):
    status, ctype, body = get(server + url)
    assert status == code
    if url.startswith("/api/"):
        assert "error" in json.loads(body)


def test_main_port_in_use(tmp_path, capsys):
    import web_main
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    sock.listen(1)
    try:
        code = web_main.main(["--root", str(tmp_path), "--port", str(sock.getsockname()[1])])
    finally:
        sock.close()
    assert code == 1 and "端口" in capsys.readouterr().err
```

说明：端口被另一个 socket `listen` 时绑定抛 `OSError`，`main` 捕获后打印中文错误到 stderr 并返回 1。端口可用时 `main` 会阻塞在 `serve_forever`，所以测试只测占用的情况。

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现 `aoqi_sim/webserver.py`**

```python
"""战报重放查看器的 HTTP 层：只读接口转给 webdata，静态文件来自 web/。只监听 127.0.0.1。"""
import json
import mimetypes
import os
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlparse

from . import webdata
from .webdata import WebDataError

TYPES = {".html": "text/html; charset=utf-8", ".js": "text/javascript; charset=utf-8",
         ".css": "text/css; charset=utf-8", ".json": "application/json; charset=utf-8",
         ".svg": "image/svg+xml", ".png": "image/png"}


class NotFound(Exception):
    pass


def make_handler(root, web_dir, program_dir):
    def param(query, name):
        values = query.get(name)
        if not values or not values[0]:
            raise WebDataError("缺少参数 %s" % name)
        return values[0]

    def existing_dir(rel, need_replay):
        path = webdata.resolve(root, rel)
        marker = os.path.join(path, "replay.json") if need_replay else path
        if not (os.path.isdir(path) and os.path.exists(marker)):
            raise NotFound("找不到：%s" % rel)
        return path

    def api(path, query):
        if path == "/api/runs":
            return webdata.list_runs(root)
        if path == "/api/summary":
            rel = param(query, "run")
            result = webdata.summarize_run(existing_dir(rel, False))
            result["run"] = rel
            return result
        if path == "/api/compare":
            a, b = param(query, "a"), param(query, "b")
            result = webdata.compare_runs(existing_dir(a, False), existing_dir(b, False))
            result["a"]["path"], result["b"]["path"] = a, b
            return result
        if path == "/api/replay":
            rel = param(query, "path")
            return webdata.load_replay(root, existing_dir(rel, True), program_dir)
        raise NotFound("未知接口：%s" % path)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):          # 不刷屏
            pass

        def _send(self, code, ctype, body):
            data = body if isinstance(body, bytes) else body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(data)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(data)

        def _json(self, code, obj):
            self._send(code, TYPES[".json"], json.dumps(obj, ensure_ascii=False, default=str))

        def do_GET(self):
            url = urlparse(self.path)
            if url.path.startswith("/api/"):
                try:
                    self._json(200, api(url.path, parse_qs(url.query)))
                except WebDataError as e:
                    self._json(400, {"error": str(e)})
                except (NotFound, FileNotFoundError) as e:
                    self._json(404, {"error": str(e)})
                except ValueError as e:
                    self._json(500, {"error": "JSON 解析失败：%s" % e})
                return
            self._static(url.path)

        def _static(self, path):
            rel = "index.html" if path in ("", "/") else path.lstrip("/")
            try:
                full = webdata.resolve(web_dir, rel)
            except WebDataError:
                self._send(404, "text/plain; charset=utf-8", "找不到")
                return
            if not os.path.isfile(full):
                self._send(404, "text/plain; charset=utf-8", "找不到")
                return
            ext = os.path.splitext(full)[1].lower()
            ctype = TYPES.get(ext) or mimetypes.guess_type(full)[0] or "application/octet-stream"
            with open(full, "rb") as f:
                self._send(200, ctype, f.read())

    return Handler


class _Server(ThreadingHTTPServer):
    allow_reuse_address = False                  # 端口被占用时必须绑定失败（web_main 据此报错退出）
    daemon_threads = True


def make_server(root, port, web_dir, program_dir):
    return _Server(("127.0.0.1", port), make_handler(root, web_dir, program_dir))
```

- [ ] **Step 4: 实现 `web_main.py`**

```python
"""战报重放查看器：本地网页查看回归总览、两次回归对比与单场重放。

用法：python web_main.py [--port 8765] [--root output]
--root 默认是程序所在目录下的 output（管理员 PowerShell 的默认目录是 system32，所以相对程序目录）。
"""
import argparse
import os
import sys

from aoqi_sim.webserver import make_server

PROGRAM_DIR = os.path.dirname(os.path.abspath(__file__))


def main(argv=None):
    p = argparse.ArgumentParser(description="战报重放查看器（只读，只监听本机）")
    p.add_argument("--port", type=int, default=8765, help="端口，默认 8765")
    p.add_argument("--root", default=None, help="数据根目录，默认是程序目录下的 output")
    a = p.parse_args(argv)
    root = a.root if a.root is not None else os.path.join(PROGRAM_DIR, "output")
    root = root if os.path.isabs(root) else os.path.join(PROGRAM_DIR, root)
    if not os.path.isdir(root):
        print("数据根目录不存在：%s" % root, file=sys.stderr)
        return 1
    try:
        server = make_server(root, a.port, os.path.join(PROGRAM_DIR, "web"), PROGRAM_DIR)
    except OSError as e:
        print("端口 %d 无法使用（可能已被占用）：%s" % (a.port, e), file=sys.stderr)
        return 1
    print("重放查看器已启动：http://127.0.0.1:%d/ （数据根目录 %s，按 Ctrl+C 停止）"
          % (server.server_address[1], root))
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        server.server_close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
```

注意：`--root` 是相对路径时相对**程序目录**（与 `roster_main.py` 一致）。测试 `test_main_port_in_use` 传的是 `tmp_path` 绝对路径。

- [ ] **Step 5: 跑测试确认通过**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/sim/test_webserver.py`
Expected: PASS

- [ ] **Step 6: 全量测试**（不提交）

---

### Task 7: 合成样例（前端联调用）

**Files:**
- Create: `tests/sim/fixtures/web/build_fixture.py`
- Generate & keep: `tests/sim/fixtures/web/inputs/case-a.json`、`case-b.json`；`regress/demo/out/case-a/replay.json`、`case-b/replay.json`、`summary.json`；`regress/demo2/out/...`（第二次回归，供对比页）；`sim/single/replay.json`；`old/legacy/replay.json`（去掉日志 `record` 字段的旧版；放在不同父目录，免得两份单独重放被识别成一个分组）
- Test: `tests/sim/test_webdata.py` 追加一条用样例跑 `list_runs` 的测试

**Interfaces:**
- Consumes: `aoqi_sim.replay.replay`、`tests.sim.simbuild.make_input/make_unit`、`tests.sim.test_replay.battle/rec`
- Produces: 前端联调命令 `python web_main.py --root tests/sim/fixtures/web`

- [ ] **Step 1: 写生成脚本**

```python
"""生成查看器前端联调用的合成样例：python tests/sim/fixtures/web/build_fixture.py

用真实 replay() 跑合成战斗，保证 replay.json 的结构与引擎一致；引擎改动后可重新生成。
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, "..", "..", "..", ".."))

from aoqi_sim.plugins import load_plugin  # noqa: E402
from aoqi_sim.replay import replay  # noqa: E402
from tests.sim.simbuild import make_input, make_unit  # noqa: E402
from tests.sim.test_replay import battle, rec  # noqa: E402

RANDOM_UP = {"测试:随机增伤": load_plugin({"id": "测试:随机增伤", "name": "随机增伤", "status": "待验证",
                                         "triggers": [{"when": "开战", "target": "自身",
                                                       "do": [{"effect": "随机增伤", "min": 0.1, "max": 0.3}]}]})}


def units():
    return [make_unit(0, 1, 0, name="[灵初]甲", plugins=["测试:随机增伤"]), make_unit(0, 3, 4, name="[灵初]丙"),
            make_unit(1, 2, 0, hp=10 ** 6, name="[灵初]乙"), make_unit(1, 4, 7, hp=10 ** 6, name="[灵初]丁")]


def records(shift):
    """4 条记录：伤害与气势各有对得上、对不上的；shift 改变第 4 条的伤害，制造两次回归的差别。"""
    return [rec(1, (0, 1), 101, [((1, 2), 600, 999400)], turn=1, queues={0: [3], 1: [2, 4]}, avg=100),
            rec(2, (1, 2), 102, [((0, 1), 500, 500)], turn=1, queues={0: [3], 1: [4]}, avg=90),
            rec(3, (0, 3), 103, [((1, 4), 500, 999500)], turn=2, queues={0: [], 1: [4]}, avg=100),
            rec(4, (1, 4), 104, [((0, 3), 480 + shift, 520 - shift)], turn=2, queues={0: [], 1: []}, avg=100)]


def dump(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, indent=1, default=str)


def run_case(out_dir, input_name, shift, legacy=False):
    inp = make_input(units())
    dump(os.path.join(HERE, "inputs", input_name), inp)
    r = replay(inp, battle(records(shift)), RANDOM_UP)
    r["input"] = os.path.relpath(os.path.join(HERE, "inputs", input_name), out_dir).replace(os.sep, "/")
    r["inspection"] = "（合成样例，无战报文件）"
    if legacy:
        for e in r["log"]:
            e.pop("record", None)
    dump(os.path.join(out_dir, "replay.json"), r)
    exact = sum(1 for s in r["damage_samples"] if s.get("predicted") is not None and not s.get("skip")
                and abs(s["actual"] - s["predicted"]) < 0.5)
    fit = sum(1 for s in r["damage_samples"] if s.get("predicted") is not None and not s.get("skip")
              and (abs(s["actual"] - s["predicted"]) < 0.5
                   or (s.get("range") and s["range"][0] <= s["actual"] <= s["range"][1])))
    total = sum(1 for s in r["damage_samples"] if s.get("predicted") is not None and not s.get("skip"))
    return [exact, total, fit]


def main():
    for run, shift in (("demo", 0), ("demo2", 20)):
        out = os.path.join(HERE, "regress", run, "out")
        summary = {name: run_case(os.path.join(out, name), name + ".json", shift if name == "case-b" else 0)
                   for name in ("case-a", "case-b")}
        dump(os.path.join(out, "summary.json"), summary)
    run_case(os.path.join(HERE, "sim", "single"), "single.json", 0)
    run_case(os.path.join(HERE, "old", "legacy"), "legacy.json", 0, legacy=True)
    print("样例已生成：%s" % HERE)


if __name__ == "__main__":
    main()
```

- [ ] **Step 2: 运行生成脚本**

Run: `PYTHONUTF8=1 python tests/sim/fixtures/web/build_fixture.py`
Expected: 打印「样例已生成」，`tests/sim/fixtures/web/` 下出现上面列出的文件。打开 `regress/demo/out/case-a/replay.json` 确认 `log` 有 `record` 字段、`damage_samples` 有 `range`。若 `records()` 里的伤害值让所有样本都「逐点相等」或全都对不上，调整伤害数值，使每场至少各有 1 条伤害对上、1 条对不上，且 `damage_range` 至少有 1 条检验。

- [ ] **Step 3: 写测试**（追加到 `tests/sim/test_webdata.py`）

```python
FIXTURE = os.path.join(os.path.dirname(os.path.abspath(__file__)), "fixtures", "web")


def test_fixture_is_listed_and_loadable():
    runs = webdata.list_runs(FIXTURE)
    assert {r["path"] for r in runs["regressions"]} == {"regress/demo/out", "regress/demo2/out"}
    assert {r["path"] for r in runs["replays"]} == {"sim/single", "old/legacy"}
    data = webdata.load_replay(FIXTURE, webdata.resolve(FIXTURE, "regress/demo/out/case-a"), FIXTURE)
    assert data["units_error"] is None and len(data["units"]) == 4
    assert all("record" in e for e in data["log"])
    assert webdata.compare_runs(webdata.resolve(FIXTURE, "regress/demo/out"),
                                webdata.resolve(FIXTURE, "regress/demo2/out"))["changes"]
```

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 8: 前端外壳、路由、API 封装、首页

**Files:**
- Create: `web/index.html`（覆盖 Task 6 占位）、`web/app.css`、`web/js/api.js`、`web/js/main.js`、`web/js/runs.js`、`web/js/util.js`

**Interfaces:**
- Produces（后续前端任务使用）：
  - `api.js`：`export async function getJSON(path)` → 成功返回对象；HTTP 非 2xx 时抛 `Error(服务端 error 字段或状态码说明)`
  - `util.js`：`export function el(tag, attrs, ...children)`（创建元素；`attrs` 里 `class`、`onclick` 等；children 为字符串或节点）、`export function fmt(n)`（千分位，`null`/`undefined` 显示「—」）、`export function rateClass(matched, checked)`（返回 `"rate-full"`、`"rate-good"`、`"rate-mid"`、`"rate-bad"` 或 `"rate-none"`：checked 为 0 → none；100% → full；≥95% → good；≥80% → mid；否则 bad）、`export function shortName(name)`（去掉开头的 `[灵初]`）、`export function pct(m, c)`（`"97.6%"`，c 为 0 → `"—"`）
  - `main.js`：`route()` 按 `location.hash` 分派：`#/` → `runs.render(app)`；`#/run?run=` → `overview.render(app, params)`；`#/compare?a=&b=` → `compare.render(app, params)`；`#/replay?path=&module=` → `replay.render(app, params)`；`params` 是 `URLSearchParams`；渲染出错时在页面显示红色错误框（文字为错误信息）。每个页面模块导出 `render(container, params)`（async）。

- [ ] **Step 1: 写 `web/index.html`**

```html
<!doctype html>
<html lang="zh-CN">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>重放查看器</title>
<link rel="stylesheet" href="app.css">
</head>
<body>
<header class="topbar"><a href="#/">重放查看器</a><span class="hint">只读 · 数据来自本机 output/</span></header>
<main id="app">加载中…</main>
<script type="module" src="js/main.js"></script>
</body>
</html>
```

- [ ] **Step 2: 写 `web/app.css`**

```css
:root {
  --bg: #f7f7f5; --panel: #ffffff; --text: #1d1d1f; --muted: #6b6b70; --line: #e2e2e0;
  --accent: #2f6fde; --full: transparent; --good: #e3f4e6; --mid: #fbf2d5; --bad: #fbe1df;
  --worse: #fbe1df; --better: #e3f4e6; --warn: #c2410c; --hp: #3fa34d; --shield: #4f8fe6; --dead: #b9b9bd;
  font-family: "Microsoft YaHei", "PingFang SC", system-ui, sans-serif; font-size: 14px;
}
@media (prefers-color-scheme: dark) {
  :root { --bg: #17181b; --panel: #202226; --text: #e8e8ea; --muted: #9a9aa2; --line: #33353b;
    --accent: #6b9cff; --good: #1f3a26; --mid: #3a3420; --bad: #43221f; --worse: #43221f; --better: #1f3a26;
    --warn: #fb923c; --dead: #55565c; }
}
* { box-sizing: border-box; }
body { margin: 0; background: var(--bg); color: var(--text); }
a { color: var(--accent); text-decoration: none; cursor: pointer; }
a:hover { text-decoration: underline; }
.topbar { display: flex; gap: 16px; align-items: baseline; padding: 10px 16px; border-bottom: 1px solid var(--line);
  background: var(--panel); position: sticky; top: 0; z-index: 5; }
.topbar a { font-weight: 600; font-size: 16px; color: var(--text); }
.hint, .muted { color: var(--muted); font-size: 12px; }
main { padding: 16px; }
h2 { font-size: 16px; margin: 18px 0 8px; }
table { border-collapse: collapse; background: var(--panel); }
th, td { border: 1px solid var(--line); padding: 4px 8px; text-align: left; white-space: nowrap; }
th { background: var(--bg); font-weight: 600; position: sticky; top: 0; }
td.num, th.num { text-align: right; font-variant-numeric: tabular-nums; }
.scroll { overflow: auto; max-width: 100%; }
.rate-full { background: var(--full); } .rate-good { background: var(--good); }
.rate-mid { background: var(--mid); } .rate-bad { background: var(--bad); } .rate-none { color: var(--muted); }
tr.worse td { background: var(--worse); } tr.better td { background: var(--better); }
.pos { color: #16a34a; } .neg { color: #dc2626; }
.error { border: 1px solid #dc2626; color: #dc2626; padding: 8px 12px; background: var(--panel); margin: 8px 0; }
.notice { border: 1px solid var(--warn); color: var(--warn); padding: 6px 10px; margin: 6px 0; }
.bar { display: inline-block; height: 8px; background: var(--accent); vertical-align: middle; }
button { font: inherit; padding: 4px 10px; cursor: pointer; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin: 8px 0; }
.chip { border: 1px solid var(--line); border-radius: 12px; padding: 2px 10px; cursor: pointer; font-size: 12px; }
.chip.active { outline: 2px solid var(--accent); }
/* 单场页三栏 */
.replay { display: grid; grid-template-columns: 300px minmax(560px, 1fr) 340px; gap: 12px; align-items: start; }
@media (max-width: 1200px) { .replay { grid-template-columns: 1fr; } }
.pane { background: var(--panel); border: 1px solid var(--line); padding: 8px; }
.difflist { max-height: 78vh; overflow: auto; }
.diff { padding: 6px; border-bottom: 1px solid var(--line); cursor: pointer; font-size: 12px; }
.diff.selected { background: var(--mid); }
.diff .mod { color: var(--muted); }
/* 九宫格 */
.boards { display: flex; gap: 24px; justify-content: center; }
.board { display: grid; grid-template-columns: repeat(3, 120px); grid-template-rows: repeat(3, auto); gap: 6px; }
.cell { min-height: 92px; border: 1px dashed var(--line); padding: 4px; font-size: 12px; position: relative; }
.cell .slotno { position: absolute; right: 4px; top: 2px; color: var(--muted); font-size: 11px; }
.unit { padding: 2px; border-radius: 4px; cursor: pointer; }
.unit + .unit { border-top: 1px solid var(--line); }
.unit.dead { color: var(--dead); }
.unit.actor { outline: 2px solid var(--accent); }
.unit.target { background: var(--mid); }
.hpbar { height: 6px; background: var(--line); margin: 2px 0; }
.hpbar > i { display: block; height: 100%; background: var(--hp); }
.badge { font-size: 10px; border: 1px solid var(--muted); border-radius: 3px; padding: 0 3px; margin-left: 3px; }
.resources { margin-top: 8px; font-size: 12px; display: flex; justify-content: space-between; }
/* 时间轴 */
.controls { display: flex; gap: 6px; align-items: center; margin: 8px 0; }
.controls input[type=range] { flex: 1; }
.timeline { max-height: 40vh; overflow: auto; font-size: 12px; }
.group-head { font-weight: 600; padding: 4px; background: var(--bg); position: sticky; top: 0; }
.event { padding: 2px 6px; cursor: pointer; }
.event.selected { background: var(--mid); }
.event.flag::before { content: "⚠ "; color: var(--warn); }
.detail table { width: 100%; } .detail td { white-space: normal; word-break: break-all; }
```

- [ ] **Step 3: 写 `web/js/util.js`**

```js
// 通用小工具：建元素、数字格式、一致率着色
export function el(tag, attrs, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === null || v === undefined || v === false) continue;
    if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "class") node.className = v;
    else if (k === "style") node.style.cssText = v;
    else node.setAttribute(k, v === true ? "" : v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : String(c));
  }
  return node;
}

export function fmt(n) {
  if (n === null || n === undefined || Number.isNaN(n)) return "—";
  if (typeof n !== "number") return String(n);
  return Number.isInteger(n) ? n.toLocaleString("zh-CN") : n.toLocaleString("zh-CN", { maximumFractionDigits: 4 });
}

export function pct(m, c) {
  return c ? (m / c * 100).toFixed(1) + "%" : "—";
}

export function rateClass(m, c) {
  if (!c) return "rate-none";
  const r = m / c;
  if (r >= 1) return "rate-full";
  if (r >= 0.95) return "rate-good";
  if (r >= 0.8) return "rate-mid";
  return "rate-bad";
}

export function shortName(name) {
  return String(name || "").replace(/^\[灵初\]/, "");
}

export function showError(container, err) {
  container.append(el("div", { class: "error" }, "出错：" + (err && err.message ? err.message : err)));
}
```

- [ ] **Step 4: 写 `web/js/api.js`**

```js
// 只读接口封装：失败时抛出带中文原因的错误
export async function getJSON(path) {
  const res = await fetch(path, { cache: "no-store" });
  let data = null;
  try { data = await res.json(); } catch (e) { /* 非 JSON 响应 */ }
  if (!res.ok) throw new Error((data && data.error) || ("请求失败：HTTP " + res.status));
  return data;
}

export const api = {
  runs: () => getJSON("/api/runs"),
  summary: (run) => getJSON("/api/summary?run=" + encodeURIComponent(run)),
  compare: (a, b) => getJSON("/api/compare?a=" + encodeURIComponent(a) + "&b=" + encodeURIComponent(b)),
  replay: (path) => getJSON("/api/replay?path=" + encodeURIComponent(path)),
};
```

- [ ] **Step 5: 写 `web/js/main.js`**

```js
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
```

（`overview.js`、`compare.js`、`replay.js` 在 Task 9～11 写；本任务先各写一个最小版本，导出 `export async function render(c) { c.append("建设中"); }`，保证页面能加载。）

- [ ] **Step 6: 写 `web/js/runs.js`**

```js
// 首页：回归输出与单份重放列表；勾选两个回归可对比
import { api } from "./api.js";
import { el, fmt } from "./util.js";

function when(t) {
  return new Date(t * 1000).toLocaleString("zh-CN", { hour12: false });
}

export async function render(c) {
  const data = await api.runs();
  const picked = [];
  const btn = el("button", { disabled: true, onclick: () => {
    location.hash = "#/compare?a=" + encodeURIComponent(picked[0]) + "&b=" + encodeURIComponent(picked[1]);
  } }, "对比所选两个回归");
  const update = () => { btn.disabled = picked.length !== 2; };

  c.append(el("h2", {}, "回归输出 ", el("span", { class: "muted" }, "（勾选两个后对比；先勾的作为 A）")), btn);
  const rows = data.regressions.map((r) => el("tr", {},
    el("td", {}, el("input", { type: "checkbox", onchange: (e) => {
      if (e.target.checked) picked.push(r.path); else picked.splice(picked.indexOf(r.path), 1);
      update();
    } })),
    el("td", {}, el("a", { href: "#/run?run=" + encodeURIComponent(r.path) }, r.path)),
    el("td", {}, when(r.mtime)),
    el("td", { class: "num" }, fmt(r.cases)),
    el("td", { class: "num" }, r.total === null ? "—" : fmt(r.exact) + " / " + fmt(r.total)),
    el("td", { class: "num" }, r.fit === null ? "—" : fmt(r.fit) + " / " + fmt(r.total))));
  c.append(el("div", { class: "scroll" }, el("table", {},
    el("tr", {}, el("th", {}, ""), el("th", {}, "目录"), el("th", {}, "时间"), el("th", { class: "num" }, "场次"),
      el("th", { class: "num" }, "伤害逐点相等"), el("th", { class: "num" }, "含随机区间")),
    rows.length ? rows : el("tr", {}, el("td", { colspan: 6, class: "muted" }, "没有找到回归输出")))));

  c.append(el("h2", {}, "单份重放"));
  const singles = data.replays.map((r) => el("tr", {},
    el("td", {}, el("a", { href: "#/replay?path=" + encodeURIComponent(r.path) }, r.path)),
    el("td", {}, when(r.mtime))));
  c.append(el("div", { class: "scroll" }, el("table", {},
    el("tr", {}, el("th", {}, "目录"), el("th", {}, "时间")),
    singles.length ? singles : el("tr", {}, el("td", { colspan: 2, class: "muted" }, "没有找到单份重放")))));
}
```

- [ ] **Step 7: 手动核对**

Run: `PYTHONUTF8=1 python web_main.py --root tests/sim/fixtures/web`，浏览器打开 `http://127.0.0.1:8765/`
Expected: 首页列出 `regress/demo/out`、`regress/demo2/out`（含伤害数字）与 `sim/single`、`old/legacy`；勾两个回归后按钮可用；浏览器控制台无报错。

- [ ] **Step 8: 全量测试**（不提交）

---

### Task 9: 回归总览页与对比页

**Files:**
- Create: `web/js/overview.js`、`web/js/compare.js`（覆盖 Task 8 的最小版本）

**Interfaces:**
- Consumes: `api.summary/compare`、`util.el/fmt/pct/rateClass`
- Produces: 链接格式 `#/replay?path=<run>/<case>[&module=<key>]`

- [ ] **Step 1: 写 `web/js/overview.js`**

```js
// 回归总览：模块失分排序 + 场次 × 模块矩阵
import { api } from "./api.js";
import { el, fmt, pct, rateClass } from "./util.js";

function replayLink(run, cs, key) {
  return "#/replay?path=" + encodeURIComponent(run + "/" + cs) + (key ? "&module=" + encodeURIComponent(key) : "");
}

export async function render(c, params) {
  const run = params.get("run");
  const s = await api.summary(run);
  const t = s.totals;
  c.append(el("h2", {}, run),
    el("div", {}, "场次 " + s.cases.length + "　伤害逐点相等 " + (t.total === null ? "—" : fmt(t.exact) + " / " + fmt(t.total)) +
      "　含随机区间 " + (t.fit === null ? "—" : fmt(t.fit) + " / " + fmt(t.total))));
  const errs = Object.entries(s.errors || {});
  if (errs.length) c.append(el("div", { class: "error" }, "读取失败的场次：" + errs.map(([k, v]) => k + "（" + v + "）").join("；")));

  let sortKey = null;
  const matrixBox = el("div", { class: "scroll", style: "max-height:60vh" });
  const drawMatrix = () => {
    const cases = s.cases.slice();
    if (sortKey) {
      const lost = (cs) => { const p = (s.matrix[cs] || {})[sortKey]; return p ? p[1] - p[0] : 0; };
      cases.sort((a, b) => lost(b) - lost(a) || a.localeCompare(b));
    }
    const head = el("tr", {}, el("th", {}, "场次"), s.modules.map((m) =>
      el("th", { class: "num", style: m.key === sortKey ? "outline:2px solid var(--accent)" : null }, m.name)));
    const rows = cases.map((cs) => el("tr", {},
      el("td", {}, el("a", { href: replayLink(run, cs) }, cs)),
      s.modules.map((m) => {
        const p = (s.matrix[cs] || {})[m.key];
        if (!p || !p[1]) return el("td", { class: "num rate-none" }, "—");
        return el("td", { class: "num " + rateClass(p[0], p[1]) },
          el("a", { href: replayLink(run, cs, m.key), style: "color:inherit" }, p[0] + "/" + p[1]));
      })));
    matrixBox.replaceChildren(el("table", {}, head, rows));
  };

  const modRows = s.modules.map((m) => el("tr", {},
    el("td", {}, el("a", { onclick: () => { sortKey = m.key; drawMatrix(); } }, m.name)),
    el("td", { class: "num" }, fmt(m.matched)), el("td", { class: "num" }, fmt(m.checked)),
    el("td", { class: "num" }, fmt(m.lost)),
    el("td", { class: "num" }, pct(m.matched, m.checked), " ",
      el("span", { class: "bar", style: "width:" + (m.checked ? Math.round(m.matched / m.checked * 80) : 0) + "px" }))));
  c.append(el("h2", {}, "各模块失分 ", el("span", { class: "muted" }, "（点模块名，下表按该模块失分排序）")),
    el("table", {}, el("tr", {}, el("th", {}, "模块"), el("th", { class: "num" }, "一致"), el("th", { class: "num" }, "检验"),
      el("th", { class: "num" }, "失分"), el("th", { class: "num" }, "一致率")), modRows));
  c.append(el("h2", {}, "场次 × 模块"), matrixBox);
  drawMatrix();
}
```

- [ ] **Step 2: 写 `web/js/compare.js`**

```js
// 两次回归对比：只列有变化的场次与模块，退步在前
import { api } from "./api.js";
import { el, fmt, pct } from "./util.js";

function totalsLine(label, t) {
  return el("tr", {}, el("td", {}, label), el("td", {}, t.path),
    el("td", { class: "num" }, t.total === null ? "—" : fmt(t.exact) + " / " + fmt(t.total)),
    el("td", { class: "num" }, t.fit === null ? "—" : fmt(t.fit) + " / " + fmt(t.total)));
}

function signed(n) {
  if (n === null || n === undefined) return el("span", {}, "—");
  return el("span", { class: n > 0 ? "pos" : n < 0 ? "neg" : "" }, (n > 0 ? "+" : "") + fmt(n));
}

export async function render(c, params) {
  const a = params.get("a"), b = params.get("b");
  const r = await api.compare(a, b);
  const diff = (k) => (r.a[k] === null || r.b[k] === null ? null : r.b[k] - r.a[k]);
  c.append(el("h2", {}, "两次回归对比"),
    el("table", {}, el("tr", {}, el("th", {}, ""), el("th", {}, "目录"), el("th", { class: "num" }, "伤害逐点相等"),
      el("th", { class: "num" }, "含随机区间")), totalsLine("A", r.a), totalsLine("B", r.b),
      el("tr", {}, el("td", {}, "B − A"), el("td", {}, ""), el("td", { class: "num" }, signed(diff("exact"))),
        el("td", { class: "num" }, signed(diff("fit"))))));

  if (!r.changes.length) {
    c.append(el("p", {}, "两次回归各模块完全相同"));
  } else {
    const fmtPair = (p) => (p ? p[0] + "/" + p[1] : "—");
    const rows = r.changes.map((x) => {
      const ra = x.a && x.a[1] ? x.a[0] / x.a[1] : null, rb = x.b && x.b[1] ? x.b[0] / x.b[1] : null;
      const cls = ra !== null && rb !== null ? (rb < ra ? "worse" : rb > ra ? "better" : "") : "";
      const go = () => { location.hash = "#/replay?path=" + encodeURIComponent(b + "/" + x.case) + "&module=" + encodeURIComponent(x.key); };
      return el("tr", { class: cls, onclick: go, style: "cursor:pointer" },
        el("td", {}, x.case), el("td", {}, x.name), el("td", { class: "num" }, fmtPair(x.a)),
        el("td", { class: "num" }, fmtPair(x.b)),
        el("td", { class: "num" }, signed((x.b ? x.b[0] : 0) - (x.a ? x.a[0] : 0))),
        el("td", { class: "num" }, ra === null || rb === null ? "—" : ((rb - ra) * 100).toFixed(1) + "%"));
    });
    c.append(el("h2", {}, "有变化的项 ", el("span", { class: "muted" }, "（共 " + r.changes.length + " 项；点一行打开 B 的这一场）")),
      el("div", { class: "scroll" }, el("table", {}, el("tr", {}, el("th", {}, "场次"), el("th", {}, "模块"),
        el("th", { class: "num" }, "A"), el("th", { class: "num" }, "B"), el("th", { class: "num" }, "一致数差"),
        el("th", { class: "num" }, "一致率差")), rows)));
  }
  if (r.only_a.length) c.append(el("p", {}, "只在 A 中的场次：" + r.only_a.join("、")));
  if (r.only_b.length) c.append(el("p", {}, "只在 B 中的场次：" + r.only_b.join("、")));
}
```

- [ ] **Step 3: 手动核对**（样例服务）：首页点 `regress/demo/out` → 模块表、矩阵正常，点模块名矩阵重排；勾 demo 与 demo2 对比 → 至少一行变化（case-b），点行跳单场页 URL 正确；控制台无报错。

- [ ] **Step 4: 全量测试**（不提交）

---

### Task 10: 局面折叠 `state.js` 与浏览器自检页

**Files:**
- Create: `web/js/state.js`、`web/js/state.selftest.html`

**Interfaces:**
- Produces:
  - `export function initialState(units)`：返回 `{units: {uid: U}, resources: {0: {}, 1: {}}, unplaced: []}`；`U = {uid, team, slot, name, race_id, relation, tags, maxHp, hp, shield, vigour, alive, statuses: {名: 份数}, counters: {名: 值}, companion: false}`。`initial` 为 `null` 时：`maxHp = hp = max_hp(面板生命) || 0`、`vigour = 0`、`shield = 0`；有 `initial` 时 `maxHp = initial.max_hp ?? max_hp`、`hp = initial.hp ?? maxHp`、`vigour = initial.vigour ?? 0`、`shield = initial.shield ?? 0`；`alive = hp > 0`。
  - `export function applyEvent(state, e)`：按规格第五节 4「局面折叠」规则就地修改 state。日志中出现未知 uid 时新建单位（`slot: null`，名称为 uid，`maxHp = hp`），并放进 `unplaced`。`伴生` 事件把 `e.unit` 标为 `companion = true`。
  - `export function foldState(units, log, uptoIndex)`：从 `initialState(units || [])` 开始依次应用 `log[0..uptoIndex]`（含），返回 state；`uptoIndex < 0` 返回初始状态。
  - `export function summarize(e, nameOf)`：一条事件的中文摘要（时间轴用），`nameOf(uid)` 返回显示名。

- [ ] **Step 1: 写 `web/js/state.js`**

```js
// 局面折叠（纯函数，无 DOM）：从输入的开战状态起，按日志事件累加到任意一步。
// 已知近似：状态事件不带层数与剩余时长，状态只记「名称 × 份数」。
const TEAM_OF = (uid) => Number(String(uid).split(":")[0]);

function makeUnit(u) {
  const ini = u.initial || null;
  const maxHp = ini && ini.max_hp != null ? ini.max_hp : (u.max_hp || 0);
  const hp = ini && ini.hp != null ? ini.hp : maxHp;
  return {
    uid: u.uid, team: u.team != null ? u.team : TEAM_OF(u.uid), slot: u.slot != null ? u.slot : null,
    name: u.name || u.uid, race_id: u.race_id, relation: u.relation || null, tags: u.tags || [],
    maxHp, hp, shield: ini && ini.shield != null ? ini.shield : 0, vigour: ini && ini.vigour != null ? ini.vigour : 0,
    alive: hp > 0, statuses: {}, counters: {}, companion: false,
  };
}

export function initialState(units) {
  const state = { units: {}, resources: { 0: {}, 1: {} }, unplaced: [] };
  for (const u of units || []) {
    state.units[u.uid] = makeUnit(u);
    if (state.units[u.uid].slot === null) state.unplaced.push(u.uid);
  }
  return state;
}

function unit(state, uid) {
  if (uid === null || uid === undefined) return null;
  if (!state.units[uid]) {
    state.units[uid] = makeUnit({ uid, name: uid });
    state.unplaced.push(uid);
  }
  return state.units[uid];
}

export function applyEvent(state, e) {
  switch (e.type) {
    case "伤害": {
      const t = unit(state, e.target);
      if (!t) break;
      if (e.hp_after != null) t.hp = e.hp_after;
      if (e.shield_damage) t.shield = Math.max(0, t.shield - e.shield_damage);
      break;
    }
    case "回血": { const u = unit(state, e.unit); if (u && e.after != null) u.hp = e.after; break; }
    case "气势": { const u = unit(state, e.unit); if (u && e.after != null) u.vigour = e.after; break; }
    case "灵盾": { const u = unit(state, e.unit); if (u && e.after != null) u.shield = e.after; break; }
    case "同步": {
      const u = unit(state, e.unit);
      if (!u) break;
      if (e.hp != null) u.hp = e.hp;
      if (e.shield != null) u.shield = e.shield;
      if (e.vigour != null) u.vigour = e.vigour;
      if (e.alive != null) u.alive = !!e.alive;
      break;
    }
    case "死亡": { const u = unit(state, e.unit); if (u) u.alive = false; break; }
    case "复生": { const u = unit(state, e.unit); if (u) { u.alive = true; if (e.hp != null) u.hp = e.hp; } break; }
    case "状态": { const u = unit(state, e.unit); if (u) u.statuses[e.name] = (u.statuses[e.name] || 0) + 1; break; }
    case "状态结束": {
      const u = unit(state, e.unit);
      if (u && u.statuses[e.name]) { u.statuses[e.name] -= 1; if (u.statuses[e.name] <= 0) delete u.statuses[e.name]; }
      break;
    }
    case "计数": { const u = unit(state, e.unit); if (u) u.counters[e.name] = e.after; break; }
    case "阵营资源": {
      const team = Number(e.team);
      (state.resources[team] = state.resources[team] || {})[e.resource] = e.after;
      break;
    }
    case "伴生": { const u = unit(state, e.unit); if (u) u.companion = true; break; }
    default: break;
  }
  return state;
}

export function foldState(units, log, uptoIndex) {
  const state = initialState(units);
  const n = Math.min(uptoIndex, (log || []).length - 1);
  for (let i = 0; i <= n; i++) applyEvent(state, log[i]);
  return state;
}

const KIND = { normal: "普攻", ultimate: "超杀" };

export function summarize(e, nameOf) {
  const n = (uid) => nameOf(uid);
  const num = (v) => (v === null || v === undefined ? "—" : Math.round(v).toLocaleString("zh-CN"));
  switch (e.type) {
    case "出手": return "出手 " + n(e.actor) + " " + (KIND[e.kind] || e.kind || "") + "（气势 " + num(e.vigour) + "）" + (e.extra ? " 额外：" + e.extra : "");
    case "伤害": return "伤害 " + n(e.actor) + " → " + n(e.target) + " 实际 " + num(e.value) + " 预测 " + num(e.predicted) +
      (e.critical ? " 暴击" : "") + (e.block ? " 格挡" : "");
    case "状态": return "状态 + [" + e.name + "] " + n(e.unit) + (e.outcome === "stacked" ? "（叠加）" : "");
    case "状态结束": return "状态 − [" + e.name + "] " + n(e.unit);
    case "气势": return "气势 " + n(e.unit) + " " + num(e.before) + "→" + num(e.after);
    case "回血": return "回血 " + n(e.unit) + " " + num(e.before) + "→" + num(e.after);
    case "灵盾": return "灵盾 " + n(e.unit) + " +" + num(e.value) + " = " + num(e.after);
    case "死亡": return "死亡 " + n(e.unit) + (e.by ? "（" + n(e.by) + "）" : "");
    case "复生": return "复生 " + n(e.unit) + " 生命 " + num(e.hp);
    case "同步": return "同步 " + n(e.unit) + " 生命 " + num(e.hp) + " 灵盾 " + num(e.shield) + " 气势 " + num(e.vigour);
    case "计数": return "计数 " + n(e.unit) + " " + e.name + " " + num(e.before) + "→" + num(e.after);
    case "阵营资源": return "阵营 " + e.team + " " + e.resource + " " + num(e.before) + "→" + num(e.after);
    case "通灵": return "通灵 " + n(e.unit) + " 消耗 " + num(e.consumed) + "（第 " + e.nth + " 次）";
    case "不支持": return "不支持：" + e.message;
    default: {
      const rest = Object.entries(e).filter(([k]) => !["type", "seq", "round", "turn", "record", "source"].includes(k))
        .map(([k, v]) => k + "=" + (typeof v === "object" ? JSON.stringify(v) : v)).join(" ");
      return e.type + " " + rest;
    }
  }
}
```

- [ ] **Step 2: 写 `web/js/state.selftest.html`**（浏览器打开即自检，结果显示在页面上）

```html
<!doctype html>
<meta charset="utf-8">
<title>局面折叠自检</title>
<pre id="out"></pre>
<script type="module">
import { foldState, summarize } from "./state.js";
const out = [];
const check = (name, ok) => out.push((ok ? "通过 " : "失败 ") + name);
const units = [
  { uid: "0:1", team: 0, slot: 0, name: "甲", initial: { max_hp: 100, hp: 100, vigour: 50 } },
  { uid: "1:2", team: 1, slot: 4, name: "乙", initial: null, max_hp: 80 },
];
const log = [
  { type: "开战" },
  { type: "伤害", actor: "0:1", target: "1:2", hp_after: 60, shield_damage: 0, value: 20, predicted: 20 },
  { type: "灵盾", unit: "0:1", value: 30, after: 30 },
  { type: "伤害", actor: "1:2", target: "0:1", hp_after: 90, shield_damage: 25, value: 35, predicted: 30 },
  { type: "状态", unit: "0:1", name: "免疫", outcome: "added" },
  { type: "状态", unit: "0:1", name: "免疫", outcome: "stacked" },
  { type: "状态结束", unit: "0:1", name: "免疫" },
  { type: "伴生", unit: "1:9", kind: "异灵", owner: "1:2" },
  { type: "阵营资源", team: 0, resource: "通灵之魂", before: 0, after: 4 },
  { type: "同步", unit: "1:2", hp: 0, shield: 0, vigour: 0, alive: false },
];
let s = foldState(units, log, -1);
check("初始：initial 为空按面板生命", s.units["1:2"].hp === 80 && s.units["1:2"].maxHp === 80 && s.units["1:2"].vigour === 0);
s = foldState(units, log, 3);
check("伤害扣灵盾与生命", s.units["0:1"].shield === 5 && s.units["0:1"].hp === 90 && s.units["1:2"].hp === 60);
s = foldState(units, log, 6);
check("状态份数", s.units["0:1"].statuses["免疫"] === 1);
s = foldState(units, log, 9);
check("未知 uid 进未定位", s.unplaced.includes("1:9") && s.units["1:9"].companion === true);
check("阵营资源", s.resources[0]["通灵之魂"] === 4);
check("同步以战报为准", s.units["1:2"].alive === false && s.units["1:2"].hp === 0);
check("越界下标不报错", foldState(units, log, 999).units["1:2"].alive === false);
check("摘要", summarize(log[1], (u) => u).startsWith("伤害 0:1 → 1:2"));
document.getElementById("out").textContent = out.join("\n");
</script>
```

- [ ] **Step 3: 手动核对**：样例服务运行时打开 `http://127.0.0.1:8765/js/state.selftest.html`，全部显示「通过」。

- [ ] **Step 4: 全量测试**（不提交）

---

### Task 11: 九宫格、时间轴、详情面板与单场页

**Files:**
- Create: `web/js/board.js`、`web/js/timeline.js`、`web/js/detail.js`、`web/js/replay.js`（覆盖 Task 8 最小版本）

**Interfaces:**
- Consumes: `state.foldState/summarize`、`util.*`、`api.replay`
- Produces（可复用组件，第二阶段模拟器直接用；只依赖传入的数据，不读 URL）：
  - `board.js`：`export function renderBoard(container, state, highlight, onUnitClick)`；`highlight = {actor: uid|null, targets: Set<uid>}`
  - `timeline.js`：`export function createTimeline(container, log, nameOf, opts)` 返回 `{select(index), current()}`；`opts = {onSelect(index), flagged(index) -> bool, hidden: Set<事件类型>, legacy: bool}`
  - `detail.js`：`export function renderDetail(container, item)`；`item = {kind: "event"|"unit"|"diff", data, sample?}`
  - `replay.js`：`export async function render(container, params)`；另导出 `export function mountReplay(container, data, options)`（`data` 为 `/api/replay` 的返回；`options = {module: key|null}`），`render` 只负责取数后调用它

- [ ] **Step 1: 写 `web/js/board.js`**

```js
// 九宫格：横排 = slot % 3（第 0 横排在上），纵列 = slot // 3（第 1 纵列 = 0/1/2 格，最靠近敌方）。
// 我方第 1 纵列在最右（靠中线），敌方第 1 纵列在最左（镜像）。
import { el, fmt, shortName } from "./util.js";

const CONTRACT_KINDS = { "契约": "契", "召唤": "召", "神使": "神" };

function unitView(u, highlight, onClick) {
  const cls = ["unit"];
  if (!u.alive) cls.push("dead");
  if (highlight && highlight.actor === u.uid) cls.push("actor");
  if (highlight && highlight.targets && highlight.targets.has(u.uid)) cls.push("target");
  const badges = [];
  const kind = u.relation && u.relation.kind;
  if (kind && CONTRACT_KINDS[kind]) badges.push(el("span", { class: "badge" }, CONTRACT_KINDS[kind]));
  if (u.companion) badges.push(el("span", { class: "badge" }, "伴"));
  if (!u.alive) badges.push(el("span", { class: "badge" }, "亡"));
  const ratio = u.maxHp ? Math.max(0, Math.min(1, u.hp / u.maxHp)) : 0;
  const statusCount = Object.values(u.statuses).reduce((a, b) => a + b, 0);
  return el("div", { class: cls.join(" "), title: u.uid, onclick: () => onClick && onClick(u.uid) },
    el("div", {}, shortName(u.name), badges),
    el("div", { class: "hpbar" }, el("i", { style: "width:" + (ratio * 100).toFixed(1) + "%" })),
    el("div", {}, "生命 " + fmt(Math.round(u.hp))),
    u.shield > 0 ? el("div", { style: "color:var(--shield)" }, "灵盾 " + fmt(Math.round(u.shield))) : null,
    el("div", {}, "气势 " + fmt(u.vigour) + (statusCount ? "　状态 " + statusCount : "")));
}

function grid(state, team, highlight, onClick) {
  const g = el("div", { class: "board" });
  for (let row = 0; row < 3; row++) {
    for (let k = 0; k < 3; k++) {
      const column = team === 0 ? 2 - k : k;           // 画面上第 k 列对应的纵列
      const slot = column * 3 + row;
      const cell = el("div", { class: "cell" }, el("span", { class: "slotno" }, String(slot + 1)));
      Object.values(state.units).filter((u) => u.team === team && u.slot === slot)
        .forEach((u) => cell.append(unitView(u, highlight, onClick)));
      g.append(cell);
    }
  }
  return g;
}

export function renderBoard(container, state, highlight, onUnitClick) {
  const res = (team) => Object.entries(state.resources[team] || {}).map(([k, v]) => k + " " + fmt(v)).join("　") || "—";
  const unplaced = state.unplaced.map((uid) => state.units[uid]).filter((u) => u && u.slot === null);
  container.replaceChildren(
    el("div", { class: "boards" },
      el("div", {}, el("div", { class: "muted" }, "我方（阵营 0）"), grid(state, 0, highlight, onUnitClick)),
      el("div", {}, el("div", { class: "muted" }, "敌方（阵营 1）"), grid(state, 1, highlight, onUnitClick))),
    el("div", { class: "resources" }, el("span", {}, "我方资源：" + res(0)), el("span", {}, "敌方资源：" + res(1))),
    unplaced.length ? el("div", { class: "muted" }, "未定位单位：",
      unplaced.map((u) => unitView(u, highlight, onUnitClick))) : null,
    el("div", { class: "muted" }, "状态只显示份数（近似：事件不带层数与剩余时长）"));
}
```

- [ ] **Step 2: 写 `web/js/timeline.js`**

```js
// 时间轴：按战报记录分组（旧版无 record 时按大回合/完整回合分组），只渲染当前记录前后各 2 组
import { el } from "./util.js";
import { summarize } from "./state.js";

const WINDOW = 2;

function groupKey(e, legacy) {
  if (!legacy) return e.record === null || e.record === undefined ? "开战前" : "记录 " + e.record;
  return "大回合 " + (e.round ?? "?") + " · 完整回合 " + (e.turn ?? "?");
}

export function createTimeline(container, log, nameOf, opts) {
  const legacy = !!opts.legacy;
  const groups = [];                                 // [{key, head, indices: []}]
  const groupOf = [];
  log.forEach((e, i) => {
    const key = groupKey(e, legacy);
    if (!groups.length || groups[groups.length - 1].key !== key) {
      groups.push({ key, head: key + "　大回合 " + (e.round ?? "?") + " · 完整回合 " + (e.turn ?? "?"), indices: [] });
    }
    groups[groups.length - 1].indices.push(i);
    groupOf[i] = groups.length - 1;
  });
  let current = log.length ? 0 : -1;
  const hidden = opts.hidden || new Set();
  const visible = (i) => !hidden.has(log[i].type);

  const slider = el("input", { type: "range", min: 0, max: Math.max(0, groups.length - 1), value: 0,
    oninput: (ev) => select(groups[Number(ev.target.value)].indices[0]) });
  const filters = el("span", { class: "muted" }, "隐藏：",
    ["计数", "同步", "阵营资源", "效果", "通灵预测"].map((t) => el("label", {},
      el("input", { type: "checkbox", checked: hidden.has(t), onchange: (ev) => {
        if (ev.target.checked) hidden.add(t); else hidden.delete(t);
        draw();
      } }), t + " ")));
  const list = el("div", { class: "timeline" });

  function step(delta) {
    let i = current;
    do { i += delta; } while (i >= 0 && i < log.length && !visible(i));
    if (i >= 0 && i < log.length) select(i);
  }
  function jump(delta) {
    const g = Math.max(0, Math.min(groups.length - 1, groupOf[current] + delta));
    select(groups[g].indices[0]);
  }
  const controls = el("div", { class: "controls" },
    el("button", { onclick: () => jump(-1), title: "上一记录（Shift+←）" }, "⏮"),
    el("button", { onclick: () => step(-1), title: "上一事件（←）" }, "◀"),
    slider,
    el("button", { onclick: () => step(1), title: "下一事件（→）" }, "▶"),
    el("button", { onclick: () => jump(1), title: "下一记录（Shift+→）" }, "⏭"));

  function draw() {
    if (current < 0) { list.replaceChildren(el("div", { class: "muted" }, "没有日志")); return; }
    const g = groupOf[current];
    slider.value = g;
    const nodes = [];
    for (let k = Math.max(0, g - WINDOW); k <= Math.min(groups.length - 1, g + WINDOW); k++) {
      nodes.push(el("div", { class: "group-head" }, groups[k].head));
      for (const i of groups[k].indices) {
        if (!visible(i) && i !== current) continue;
        const cls = ["event"];
        if (i === current) cls.push("selected");
        if (opts.flagged && opts.flagged(i)) cls.push("flag");
        nodes.push(el("div", { class: cls.join(" "), "data-i": i, onclick: () => select(i) }, summarize(log[i], nameOf)));
      }
    }
    list.replaceChildren(...nodes);
    const sel = list.querySelector(".event.selected");
    if (sel) sel.scrollIntoView({ block: "nearest" });
  }

  function select(i) {
    if (i < 0 || i >= log.length) return;
    current = i;
    draw();
    if (opts.onSelect) opts.onSelect(i);
  }

  document.addEventListener("keydown", (ev) => {
    if (!container.isConnected || ev.target.tagName === "INPUT") return;
    if (ev.key === "ArrowLeft") { ev.shiftKey ? jump(-1) : step(-1); ev.preventDefault(); }
    if (ev.key === "ArrowRight") { ev.shiftKey ? jump(1) : step(1); ev.preventDefault(); }
  });

  container.replaceChildren(controls, filters, list);
  draw();
  return { select, current: () => current, redraw: draw };
}
```

- [ ] **Step 3: 写 `web/js/detail.js`**

```js
// 详情面板：伤害事件的乘区明细、其他事件或差异的键值对、单位当前局面
import { el, fmt } from "./util.js";

function cell(v) {
  if (v === null || v === undefined) return "—";
  if (typeof v === "number") return fmt(Math.abs(v) < 100 && !Number.isInteger(v) ? Number(v.toFixed(4)) : v);
  if (Array.isArray(v)) return v.map((x) => (typeof x === "object" ? JSON.stringify(x) : cell(x))).join("，");
  if (typeof v === "object") return JSON.stringify(v);
  return String(v);
}

function kvTable(obj, skip) {
  const rows = Object.entries(obj || {}).filter(([k]) => !(skip || []).includes(k)).flatMap(([k, v]) => {
    if (v && typeof v === "object" && !Array.isArray(v)) {
      return Object.entries(v).map(([k2, v2]) => el("tr", {}, el("td", {}, k + "." + k2), el("td", {}, cell(v2))));
    }
    return [el("tr", {}, el("td", {}, k), el("td", {}, cell(v)))];
  });
  return el("table", {}, rows);
}

export function renderDetail(container, item) {
  if (!item) { container.replaceChildren(el("div", { class: "muted" }, "点差异、事件或单位查看详情")); return; }
  const { kind, data, sample } = item;
  const parts = [];
  if (kind === "event" && data.type === "伤害") {
    const ratio = data.predicted ? (data.value / data.predicted).toFixed(4) : "—";
    parts.push(el("h3", {}, "伤害"),
      el("table", {},
        el("tr", {}, el("td", {}, "实际"), el("td", {}, fmt(data.value))),
        el("tr", {}, el("td", {}, "预测"), el("td", {}, fmt(data.predicted))),
        el("tr", {}, el("td", {}, "比值"), el("td", {}, ratio)),
        el("tr", {}, el("td", {}, "区间"), el("td", {}, data.range ? fmt(data.range[0]) + " ～ " + fmt(data.range[1]) : "—")),
        el("tr", {}, el("td", {}, "暴击 / 格挡"), el("td", {}, (data.critical ? "暴击" : "非暴击") + " / " + (data.block ? "格挡" : "未格挡")))),
      el("h3", {}, "说明"), el("ul", {}, (data.notes || []).map((n) => el("li", {}, n))),
      el("h3", {}, "乘区明细"), kvTable(data.components || {}));
    if (sample) parts.push(el("h3", {}, "样本"), kvTable({ skip: sample.skip, kill_unscaled: sample.kill_unscaled }));
  } else if (kind === "unit") {
    parts.push(el("h3", {}, data.name + "（" + data.uid + "）"),
      kvTable({ 生命: data.hp, 生命上限: data.maxHp, 灵盾: data.shield, 气势: data.vigour, 存活: data.alive ? "是" : "否",
        格子: data.slot === null ? "未知" : data.slot + 1, raceId: data.race_id }),
      el("h3", {}, "状态（份数）"), kvTable(data.statuses),
      el("h3", {}, "计数"), kvTable(data.counters));
  } else {
    parts.push(el("h3", {}, kind === "diff" ? "差异" : "事件"), kvTable(data));
  }
  container.replaceChildren(...parts);
}
```

- [ ] **Step 4: 写 `web/js/replay.js`**

```js
// 单场重放：标题 + 模块标签 + 差异列表 + 九宫格 + 时间轴 + 详情。mountReplay 只依赖传入数据，可复用。
import { api } from "./api.js";
import { el, fmt, rateClass, shortName } from "./util.js";
import { foldState } from "./state.js";
import { renderBoard } from "./board.js";
import { createTimeline } from "./timeline.js";
import { renderDetail } from "./detail.js";

const DAMAGE_KEYS = ["damage_single", "damage_multi", "damage_range"];

function damageDiffs(samples, key) {
  return (samples || []).filter((s) => {
    if (key === "damage_range") return s.range && !(s.range[0] <= s.actual && s.actual <= s.range[1]);
    if (s.skip || s.predicted === null || s.predicted === undefined) return false;
    if (Math.abs(s.actual - s.predicted) < 0.5) return false;
    return key === "damage_single" ? s.hits_in_action === 1 : s.hits_in_action !== 1;
  }).map((s) => ({ module: key, record: s.action_index, round: s.round, unit: s.actor, target: s.target,
    expected: s.actual, predicted: s.predicted, range: s.range, sample: s }));
}

function allDiffs(data) {
  const out = [];
  for (const c of data.checks || []) {
    if (DAMAGE_KEYS.includes(c.key)) out.push(...damageDiffs(data.damage_samples, c.key));
    else for (const d of c.differences || []) out.push(Object.assign({ module: c.key }, d));
  }
  return out.sort((a, b) => (a.record ?? -1) - (b.record ?? -1));
}

export function mountReplay(c, data, options) {
  const log = data.log || [];
  const legacy = log.length > 0 && !("record" in log[0]);
  const units = data.units || [];
  const names = Object.fromEntries(units.map((u) => [u.uid, shortName(u.name)]));
  const nameOf = (uid) => names[uid] || uid;
  const checks = data.checks || [];
  const moduleName = Object.fromEntries(checks.map((x) => [x.key, x.name]));
  const diffs = allDiffs(data);
  let module = options.module || null;
  let selectedDiff = null;

  const samples = data.damage_samples || [];
  const exact = samples.filter((s) => !s.skip && s.predicted != null && Math.abs(s.actual - s.predicted) < 0.5).length;
  const total = samples.filter((s) => !s.skip && s.predicted != null).length;
  const fit = samples.filter((s) => !s.skip && s.predicted != null && (Math.abs(s.actual - s.predicted) < 0.5 ||
    (s.range && s.range[0] <= s.actual && s.actual <= s.range[1]))).length;

  c.append(el("h2", {}, (options.title || "") + "　战报 " + (data.battle_id ?? "—") + "　" + (data.status || "")),
    el("div", {}, "伤害逐点 " + fmt(exact) + " / " + fmt(total) + "　落在区间 " + fmt(fit) + " / " + fmt(total)));
  if (legacy) c.append(el("div", { class: "notice" }, "这份重放结果是旧版生成的，差异定位按大回合/完整回合近似，请用新版 replay 重新生成"));
  if (data.units_error) c.append(el("div", { class: "notice" }, "九宫格缺开战状态：" + data.units_error));

  const chips = el("div", { class: "chips" });
  const diffBox = el("div", { class: "pane difflist" });
  const boardBox = el("div", { class: "pane" });
  const timelineBox = el("div", { class: "pane" });
  const detailBox = el("div", { class: "pane detail" });
  c.append(checks.length ? chips : null,
    el("div", { class: "replay" }, checks.length ? diffBox : el("div"),
      el("div", {}, boardBox, timelineBox), detailBox));

  // 当前可见差异涉及的 (记录, 单位) 与伤害 (记录, 出手者, 目标)
  const visibleDiffs = () => diffs.filter((d) => !module || d.module === module);
  const flagSet = () => {
    const s = new Set();
    for (const d of visibleDiffs()) s.add(d.record + "|" + d.unit + "|" + (d.target ?? ""));
    return s;
  };
  let flags = flagSet();
  const recOf = (e) => (legacy ? null : e.record);
  const flagged = (i) => {
    const e = log[i];
    if (e.type === "伤害") return flags.has(recOf(e) + "|" + e.actor + "|" + e.target);
    return flags.has(recOf(e) + "|" + e.unit + "|");
  };

  let highlight = { actor: null, targets: new Set() };
  const showState = (i) => {
    const state = foldState(units, log, i);
    renderBoard(boardBox, state, highlight, (uid) => renderDetail(detailBox, { kind: "unit", data: state.units[uid] }));
  };
  const timeline = createTimeline(timelineBox, log, nameOf, {
    legacy, flagged, hidden: new Set(["计数", "同步", "阵营资源", "效果", "通灵预测"]),
    onSelect: (i) => {
      const e = log[i];
      if (!selectedDiff) highlight = { actor: e.actor || null, targets: new Set([e.target || e.unit].filter(Boolean)) };
      showState(i);
      const sample = e.type === "伤害" ? samples.find((s) => s.action_index === e.record && s.actor === e.actor && s.target === e.target) : null;
      renderDetail(detailBox, { kind: "event", data: e, sample });
      selectedDiff = null;
    },
  });

  function locate(d) {
    let idx = -1;
    if (!legacy) {
      idx = log.findIndex((e) => e.record === d.record && (d.target ? e.type === "伤害" && e.actor === d.unit && e.target === d.target : true));
      if (idx < 0) idx = log.findIndex((e) => e.record === d.record);
    } else {
      idx = log.findIndex((e) => e.round === d.round && (d.turn === undefined || e.turn === d.turn));
    }
    return idx;
  }

  function drawDiffs() {
    flags = flagSet();
    const list = visibleDiffs();
    diffBox.replaceChildren(el("div", { class: "muted" }, (module ? moduleName[module] : "全部模块") + "：" + list.length + " 条差异"),
      ...list.map((d) => el("div", { class: "diff" + (d === selectedDiff ? " selected" : ""), onclick: () => {
        selectedDiff = d;
        highlight = { actor: d.unit || null, targets: new Set([d.target].filter(Boolean)) };
        const idx = locate(d);
        drawDiffs();
        if (idx >= 0) timeline.select(idx); else showState(log.length - 1);
        selectedDiff = d;
        renderDetail(detailBox, { kind: d.sample ? "event" : "diff",
          data: d.sample ? Object.assign({ type: "伤害", value: d.sample.actual }, d.sample) : d, sample: d.sample });
      } },
        el("div", {}, el("span", { class: "mod" }, moduleName[d.module] + "　"), "#" + (d.record ?? "—") + " R" + (d.round ?? "?") + (d.turn !== undefined ? " T" + d.turn : "")),
        el("div", {}, nameOf(d.unit) + (d.target ? " → " + nameOf(d.target) : "")),
        el("div", {}, "战报 " + fmt(d.expected) + "　预测 " + fmt(d.predicted) +
          (d.range ? "　区间 " + fmt(d.range[0]) + "～" + fmt(d.range[1]) : "")))));
    timeline.redraw();
  }

  function drawChips() {
    chips.replaceChildren(...checks.map((x) => el("span", {
      class: "chip " + rateClass(x.matched, x.checked) + (module === x.key ? " active" : ""),
      onclick: () => { module = module === x.key ? null : x.key; drawChips(); drawDiffs(); },
    }, x.name + " " + x.matched + "/" + x.checked)));
  }

  drawChips();
  drawDiffs();
  if (log.length) timeline.select(0); else showState(-1);
}

export async function render(c, params) {
  const path = params.get("path");
  const data = await api.replay(path);
  mountReplay(c, data, { module: params.get("module"), title: path });
}
```

- [ ] **Step 5: 手动核对**（样例服务 `python web_main.py --root tests/sim/fixtures/web`）
  - `#/replay?path=regress/demo/out/case-a`：标题与伤害数字正确；模块标签着色；点「伤害（单目标）」标签只剩伤害差异；点一条差异 → 时间轴跳到该记录、对应伤害行带 ⚠ 并选中、九宫格出手者描边/目标底色、详情面板显示乘区明细与区间。
  - ←/→ 单步、Shift+←/→ 跳记录、滑块拖动，九宫格生命/气势随之变化；勾掉「同步」后同步事件出现。
  - 点九宫格单位 → 详情显示状态与计数。
  - `#/replay?path=old/legacy`：顶部出现旧版提示，页面可用、控制台无报错。
  - 把某份样例 `replay.json` 的 `input` 临时改成不存在的文件名 → 顶部提示「九宫格缺开战状态」，其他功能照常（核对完改回）。
  - 窄窗口（<1200px）三栏纵向堆叠。

- [ ] **Step 6: 全量测试**（不提交），汇报改动清单、测试结果、手动核对结果与已知未完成项。

---

## 自查记录（计划作者）

- 规格覆盖：第三节 4 个接口 → Task 2～6；第四节引擎改动 → Task 1；第五节 4 个页面 → Task 8～11；可复用要求 → Task 11 `mountReplay`/组件接口；旧数据兼容 → Task 7 `sim/legacy` + Task 11；第六节测试 → Task 1～7。
- 与规格的细化差异：回归目录识别改为「有 summary.json 且 ≥1 场，或 ≥2 场」（规格原规则会把任何单份重放的父目录都当成回归）；`summarize_run`/`compare_runs`/`load_replay` 参数为已校验的绝对路径（webserver 负责 `resolve`）；`input` 为相对路径时先相对 `replay.json` 所在目录、再相对程序目录；单位 `initial` 为 `null` 时按面板生命兜底；`summarize_run` 的模块项带 `worst` 列表（供 `regress_summary.py` 输出旧格式）。
