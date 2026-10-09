# 战报重放查看器（本地前端第一版）设计

> 2026-10-09，用户逐段确认。执行者：DeepSeek Harness（在 `codex/web-viewer` 分支工作树），Claude 审查合并。

## 一、目的与范围

**目的**：诊断引擎与战报的差异。从回归总览点进失分最多的一场，能直接定位到「第几条战报记录、哪个单位、哪个检查项、预测与实际差多少、为什么」，不再翻 `replay.txt` 或写临时脚本。

**用户**：本人与 Claude 排查时一起看。只在本机使用，不发布、不联网。

**第一版包含**：
- 首页：列出回归输出目录与单份重放结果；
- 回归总览页（A）；
- 两次回归对比页（B）；
- 单场重放页，可从总览进入，也可直接打开任意一份 `replay` 输出（D）。

**不包含**：布阵、独立运行预测、在页面里触发重放或回归、灵初覆盖页、前端自动化测试。页面只读。

**约束**：纯 Python 标准库 + 原生 HTML/CSS/JS（ES 模块），不引入第三方库、不需要构建、不访问外网；Python 3.8 兼容（不用 `list[int]` 运行时泛型、`match`、`str.removeprefix`）；代码注释、日志、报错、界面文字一律简体中文。

## 二、架构

```
web_main.py                入口：python web_main.py [--port 8765] [--root output]
aoqi_sim/webdata.py        纯函数：扫描目录、汇总、对比、路径校验、读重放（不依赖 HTTP）
aoqi_sim/webserver.py      http.server 处理器：URL → webdata，静态文件服务 web/
web/index.html             单页应用外壳（hash 路由）
web/app.css
web/js/main.js             路由：#/、#/run?run=…、#/compare?a=…&b=…、#/replay?path=…&module=…
web/js/api.js              fetch 封装，错误统一显示
web/js/runs.js             首页
web/js/overview.js         总览页
web/js/compare.js          对比页
web/js/replay.js           单场页（组装下面三块）
web/js/state.js            按日志折叠出任意一步的局面（纯函数，无 DOM）
web/js/board.js            九宫格渲染
web/js/timeline.js         时间轴渲染与单步
```

- `--root` 默认是程序所在目录下的 `output`（与 `roster_main.py` 一样相对程序目录，管理员 PowerShell 的默认目录是 system32）；`--port` 默认 8765。
- 服务**只监听 `127.0.0.1`**，启动后打印 `http://127.0.0.1:<端口>/`。端口被占用时报中文错误并退出（退出码 1）。
- 静态文件只从 `web/` 目录提供；`/` 返回 `web/index.html`。

## 三、接口（全部 GET，返回 JSON，UTF-8）

所有路径参数都是**相对 `--root` 的路径**（正斜杠）。`webdata.resolve(root, rel)` 统一校验：拒绝绝对路径、拒绝包含 `..` 的路径、规范化后必须仍在 root 之内，否则抛 `WebDataError`（→ 400）。

### `/api/runs`

扫描 root（递归，最多 5 层，跳过 `inputs` 目录名以节省时间），返回：

```json
{"regressions": [{"path": "regress/2026-10-09-range/out", "mtime": 1760000000.0, "cases": 89,
                  "exact": 2550, "total": 3406, "fit": 3325}],
 "replays": [{"path": "sim/trial-35/replay-1", "mtime": 1760000000.0}]}
```

- **回归目录**：自身没有 `replay.json`，且（有 `summary.json` 且至少一个直接子目录含 `replay.json`，或至少两个这样的子目录）。`cases` 为这类子目录个数。`exact/total/fit` 读该目录的 `summary.json`（`tools/trial_regress.py` 写的，格式 `{场次名: [逐点相等, 样本数, 逐点相等或落在区间]}`；旧格式只有 2 个数，此时 `fit` 为 `null`）；没有 `summary.json` 时三项都为 `null`。
- **单份重放**：目录直接含 `replay.json`，且其父目录没有 `summary.json`（`trial_regress.py` 的回归各场不重复列出；没有 summary 的分组里各场也单独列出）。
- 两组各按 `mtime`（`replay.json` 或目录的修改时间）倒序。

### `/api/summary?run=<回归目录>`

```json
{"run": "…", "cases": ["t3-1", …],
 "modules": [{"key": "damage_single", "name": "伤害（单目标）", "matched": 2523, "checked": 3280,
              "lost": 757, "rate": 0.7692}, …],          // 按 lost 降序
 "matrix": {"t3-1": {"damage_single": [1, 1], …}, …},  // 场次 → 模块 key → [一致, 检验]
 "totals": {"exact": 2550, "total": 3406, "fit": 3325}}
```

- 逻辑从 `tools/regress_summary.py` 挪进 `webdata.summarize_run(path)`；`tools/regress_summary.py` 改为调用它（命令行输出与 `module-summary.json` 保持不变）。
- 每场只读 `replay.json` 的 `checks`（文件约 1.4 MB，89 场全读约 50 MB；用 `json.load` 即可，不必优化）。读失败的场次放进 `"errors": {场次: 中文原因}`，不影响其他场次。

### `/api/compare?a=<回归目录>&b=<回归目录>`

```json
{"a": {"path": "…", "exact": …, "total": …, "fit": …}, "b": {…},
 "changes": [{"case": "trial-35-3", "key": "damage_range", "name": "伤害区间（随机增伤）",
              "a": [75, 77], "b": [77, 77]}],           // 只列一致或检验有变化的
 "only_a": ["…"], "only_b": ["…"]}
```

- 逻辑同 `tools/compare_replay_checks.py`（按场次名、模块 key 对齐）；一边缺某模块时该边记 `null`。
- `changes` 默认顺序：先退步（b 的一致率 < a），再其他；同类按 |一致数差| 降序。`compare_replay_checks.py` 改为调用 `webdata.compare_runs` 并保持原输出格式。

### `/api/replay?path=<含 replay.json 的目录>`

返回 `replay.json` 原样内容，再加两个字段：

- `"units"`：从 `replay.json` 的 `input` 字段指向的输入文件读出的单位列表，每个只取 `uid, team, fighter_id, race_id, name, slot, element, relation, tags, initial`，再加 `panel` 中的 `生命`；`input` 是绝对路径（如 `C:\…\output\regress\…\inputs\trial-32-D.json`）或相对路径，**必须落在 root 之内**才读，否则或文件不存在时 `units` 为 `null`，并在 `"units_error"` 写中文原因。
- `"input"`、`"inspection"` 字段保持原样（只是字符串）。

### 错误

`WebDataError` → 400，文件不存在 → 404，JSON 解析失败 → 500；响应体 `{"error": "中文原因"}`。未知 `/api/…` → 404。

## 四、引擎侧改动（`aoqi_sim/replay.py`）

1. **日志带战报记录号**：每条日志事件加字段 `record`（int 或 `null`）。实现：重放主循环处理每条战报记录 `rec` 前记下 `start = len(eng.log)`，处理完后把 `eng.log[start:]` 中还没有 `record` 键的事件设为 `rec.get("index")`；开战与第一条记录之前产生的事件为 `null`。所有分支（含提前 `continue` 的）都要覆盖——推荐在循环末尾用 `try/finally` 或在下一条记录开始时补标上一段。
2. **`MAX_DIFFS = 20` 改为 500**。
3. `replay_text` 等文本输出不变。

测试：合成两条记录的战报，断言每条日志都有 `record` 键、值与所在记录一致、开战事件为 `null`；断言单模块可保存超过 20 条差异。

## 五、页面

配色用 CSS 变量，支持浅色与深色（`prefers-color-scheme`）。一致率着色：100% 不着色（留白），≥95% 浅绿，≥80% 浅黄，<80% 浅红。数字千分位显示。

### 1. 首页 `#/`

- 两张表：「回归输出」「单份重放」，列出 `/api/runs` 结果。回归行显示路径、修改时间、场次、逐点相等 `exact/total`、含区间 `fit/total`。
- 回归行带勾选框；恰好勾选 2 个时「对比」按钮可用，按勾选先后作 a、b（a 为先勾的，通常是旧的）。
- 点回归路径 → `#/run?run=…`；点单份重放 → `#/replay?path=…`。

### 2. 回归总览 `#/run?run=…`

- 顶部：路径、场次、`exact/total`、`fit/total`。
- 模块表：模块、一致、检验、失分、一致率（带横条），按失分降序。点模块名 → 下面场次矩阵按该模块失分降序，并高亮该列。
- 场次矩阵：行 = 场次，列 = 模块（顺序同模块表），格子写「一致/检验」并按一致率着色；检验为 0 的格子显示「—」。点场次名 → `#/replay?path=<run>/<场次>`；点格子 → 同上并带 `&module=<key>`。
- `errors` 非空时在顶部列出。

### 3. 对比 `#/compare?a=…&b=…`

- 顶部：a、b 两行，`exact/total`、`fit/total`，以及 b − a 的差值（正绿负红）。
- 变化表：场次、模块、a「一致/检验」、b「一致/检验」、一致数差、一致率差；退步行浅红底、改进行浅绿底。点行 → b 那一场的单场页并带 `module`。
- `only_a`、`only_b` 非空时分别列出。
- 无变化时显示「两次回归各模块完全相同」。

### 4. 单场重放 `#/replay?path=…[&module=key]`

布局（宽屏三栏，窄屏纵向堆叠）：

```
┌ 标题栏：场次路径 · battle_id · status · 伤害逐点 x/y · 落在区间 x/y ─────────────┐
│ 模块标签：[队列初始化 9/18] [气势 975/1013] …（按一致率着色，点击筛选）        │
├ 差异列表 ─────┬ 九宫格（我方 | 敌方）+ 阵营资源 ─────────────┬ 详情面板 ────┤
│              ├ 时间轴（控制条 + 当前记录前后的事件）──────────┤              │
└──────────────┴───────────────────────────────────────────────┴──────────────┘
```

**模块标签**：每个 `checks[]` 一个，显示 `name matched/checked`。点击 → 差异列表只显示该模块；再点取消筛选。URL 带 `module` 时进入即筛选。

**差异列表**：
- 伤害类模块（`damage_single`、`damage_multi`、`damage_range`）的条目来自 `damage_samples`：`damage_single/multi` 取 `skip` 为空且 `|actual − predicted| ≥ 0.5` 的样本（单目标/多目标按 `hits_in_action == 1` 区分）；`damage_range` 取 `range` 非空且实际值不在区间内的样本。每条显示记录号、大回合、出手者名 → 目标名、实际、预测、比值、区间。
- 其他模块的条目来自 `checks[].differences`，显示 `record`、`round`、`turn`、`unit`、`expected`、`predicted`，以及其余字段（键值对原样显示）。
- 未筛选时按记录号升序混排，每条前标模块名。
- 点一条 → 时间轴跳到该记录（选中该记录内第一条相关事件：伤害类为同一出手者、同一目标的 `伤害` 事件，其他为该记录第一条事件），九宫格高亮相关单位（出手者描边、目标/`unit` 加底色），详情面板显示该差异的全部字段。

**九宫格**：
- 两个 3×3：横排 = `slot % 3`（第 0 横排在上），纵列 = `slot // 3`（第 1 纵列 = 0/1/2 格，最靠近敌方）。我方在左，第 1 纵列在最右（靠中线）；敌方在右，第 1 纵列在最左（镜像）。
- 每格：名称（去掉「[灵初]」前缀）、生命条（当前/上限，上限取 `initial.max_hp`）、灵盾数值（>0 才显示）、气势、状态份数。死亡置灰并标「亡」；`relation.kind` 为契约/召唤/神使的单位和伴生单位（日志 `伴生` 事件的 `unit`）加角标；同格多个单位（如异灵与秩序同格）在格内上下排列。
- 下方显示双方阵营资源（`阵营资源` 事件最新的 `after`，按 `resource` 名）。
- `units` 为 `null` 时九宫格区域显示 `units_error`，其余功能照常。

**局面折叠（`state.js`，纯函数）**：`foldState(units, log, uptoIndex)` 返回到第 `uptoIndex` 条事件（含）为止的局面：
- 初始：每单位 `hp/max_hp/vigour/shield` 取 `initial`，`alive = hp > 0`，状态为空，计数为空；
- `伤害`：目标 `hp = hp_after`，`shield = max(0, shield − shield_damage)`；
- `回血`：`hp = after`；`气势`：`vigour = after`；`灵盾`：`shield = after`；
- `同步`：`hp/shield/vigour/alive` 全部取事件值（以战报为准）；
- `死亡`：`alive = false`；`复生`：`alive = true, hp = 事件 hp`；
- `状态`：`statuses[name] += 1`（`added`、`stacked` 都加 1）；`状态结束`：减 1，到 0 删除；
- `计数`：`counters[name] = after`；`阵营资源`：`resources[team][resource] = after`；
- 日志里出现但 `units` 里没有的 uid（如引擎新建的伴生单位）按需创建，`slot` 未知时放在九宫格下方「未定位单位」一栏。
- **已知近似**：状态事件不带层数和剩余时长，九宫格的状态只是「名称 × 份数」，页面在状态区标注「近似」。

**时间轴**：
- 事件按 `record` 分组；组头显示记录号、大回合、完整回合（取组内第一条事件）。`record` 为 `null` 的归为「开战前」组。
- 控制条：⏮ 上一记录、◀ 上一事件、滑块（按记录）、▶ 下一事件、⏭ 下一记录；键盘 ←/→ 单步事件，Shift+←/→ 跳记录。
- 只渲染当前记录及前后各 2 条记录的事件（避免一次渲染上千条）。
- 每条事件一行，按类型给出可读摘要，例如：`出手 秩序 超杀（气势 130）`、`伤害 秩序 → 龙尊 实际 1,301,082 预测 1,376,553 ⚠`、`状态 + [龙尊权能] 龙尊`、`气势 龙尊 130→30`。单位一律显示名称（从 `units` 查，查不到显示 uid）。
- 与当前可见差异相关的事件行标 ⚠（伤害事件：同记录、同出手者、同目标且该样本在差异列表中；其他：同记录且 uid 等于差异 `unit`）。
- 过滤勾选：`计数`、`同步`、`阵营资源`、`效果`、`通灵预测` 默认隐藏；其余默认显示。隐藏的事件仍参与局面折叠。
- 选中事件改变 → 九宫格重算到该事件。

**详情面板**：
- 选中 `伤害` 事件：表格列出 `components` 的全部键值（数值保留 4 位小数，嵌套对象展开一层）、`notes` 逐行、`predicted`、`range`、`value`（实际）、比值、暴击/格挡；若有对应 `damage_samples` 条目，再显示其 `skip`、`kill_unscaled`。
- 选中其他事件：键值对原样显示。
- 点九宫格中的单位：显示该单位当前局面（生命、灵盾、气势、状态列表、计数列表）与 `units` 里的静态字段。

**可复用**：九宫格（`board.js`）、时间轴（`timeline.js`）、局面折叠（`state.js`）、详情面板只依赖「units + log（+ 可选的 checks/damage_samples）」，不依赖 URL 或回归目录结构，第二阶段的试用模拟器直接拿来做「开始战斗」后的回放；没有 checks 时差异列表与模块标签隐藏。

**旧数据兼容**：日志事件没有 `record` 键时，页面顶部提示「这份重放结果是旧版生成的，差异定位按大回合/完整回合近似，请用新版 replay 重新生成」，并改用 `(round, turn)` 分组与定位。

## 六、测试与验收

**pytest（合成数据，禁止依赖 `output/`）**：
- `tests/sim/test_webdata.py`：在 `tmp_path` 下造回归目录（2～3 个场次子目录，各写最小 `replay.json`、`summary.json`）和单份重放目录，测 `list_runs`、`summarize_run`（含读失败场次进 `errors`）、`compare_runs`（变化、退步排序、only_a/only_b）、`resolve`（`..`、绝对路径、越界均拒绝）、`load_replay`（`input` 在 root 内读出 units；越界或缺失时 `units` 为 `null` 且有 `units_error`）。
- `tests/sim/test_webserver.py`：在随机端口起服务（线程），用 `urllib.request` 请求 `/`、`/api/runs`、`/api/summary`、`/api/compare`、`/api/replay`、越界路径（400）、不存在（404），检查状态码与 JSON 结构；测试结束关闭服务。
- `tests/sim/test_replay.py`（或新文件）：日志 `record` 字段与 `MAX_DIFFS` 测试（见第四节）。
- 原有测试全部通过：`PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider`。

**合成样例**：`tests/sim/fixtures/web/` 下放一个最小但完整的回归目录（2 个场次，每场 `replay.json` 含 3～4 条战报记录、两种模块差异、伤害样本含区间、`input` 指向同目录下的合成输入文件），供前端开发联调：`python web_main.py --root tests/sim/fixtures/web`。

**验收（Claude 用真实数据）**：内置浏览器打开 `regress/2026-10-09-range/out` 总览、`trial-32-D` 与 `trial-35-1` 单场页、与 `2026-10-09-baseline/out` 的对比页；逐项核对第五节功能并截图给用户。

## 七、后续：试用模拟器（第二阶段，另写规格）

用户 2026-10-09 提出、确认按「先查看器、后模拟器」的顺序做。已收集的需求（截图为游戏「精灵试用」与布阵器）：

- 左右两个 3×3 布阵；空格显示格子编号；右侧精灵库从灵初图鉴列出（含皮肤），汉字搜索、属性/职业筛选、翻页（拼音搜索第一版不做）。
- 左栏：通灵技（`sc.p`）、英雄技（`h`）、契约兽、元能技（`sc.ts` 元素技 + 目标格子）、幻元技（灵初之后，第一版不做）、加成。
- 加成设置 = 插拔场景规则：阵型加成 10 选 1、关卡挑战规则、排位/竞技场预设（`presets/`），按 PVP/PVE 预置并可单项开关。
- 导入阵型代码（已有 `formation_code.decode`）；导出需要新写编码，并在游戏里导入一次确认格式。
- **敌方阵容的来源**：试用场景双方都手摆；PVE/PVP 场景先用 My 登录器保存战报 JSON，再从战报导入敌方（站位、精灵、面板；关卡敌人按布阵模板 + 关卡规则 + 英雄技 buff 计算），复用 `from-report --save-enemy`。
- 后端新增「布阵 → 战斗输入」`from_lineup`（试用养成模板 5，白板精英手填面板）与运行接口（仍只监听本机）；回放复用本规格的组件。
- 独立运行结果未经整场验证，界面标注「待验证」；同阵容「游戏试用打一场 + 模拟器跑一场 + compare」可测独立运行准确度。

## 八、执行约定（给 DeepSeek Harness）

- 在 `codex/web-viewer` 分支的工作树里改；**禁止读取 `capture/`、`output/`；不联网；不要提交**。
- 改动文件：新增 `web_main.py`、`aoqi_sim/webdata.py`、`aoqi_sim/webserver.py`、`web/**`、`tests/sim/test_webdata.py`、`tests/sim/test_webserver.py`、`tests/sim/fixtures/web/**`；修改 `aoqi_sim/replay.py`（第四节两处）、`tools/regress_summary.py`、`tools/compare_replay_checks.py`（改为调用 webdata，输出不变）。不改其他引擎代码。
- 完成后汇报：改动清单、测试结果、已知未完成项。
