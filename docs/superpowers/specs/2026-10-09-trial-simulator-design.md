# 试用模拟器（本地前端第二阶段）设计

> 2026-10-09，用户逐段确认。依赖第一阶段「战报重放查看器」（`docs/superpowers/specs/2026-10-09-replay-viewer-design.md`，已合并 `7c38754`）。执行者：DeepSeek Harness，分「后端 + 接口」「前端」两批，Claude 每批验收。

## 一、目的与范围

**目的**：像游戏里的「精灵试用」一样摆双方阵容、开关场景规则，用引擎独立运行若干场，看胜负统计并逐场回放。同时作为验证工具：同一阵容在游戏试用里打一场并抓包，再与模拟结果对比，测出独立运行的准确度。

**第一版场景**：
- **精灵试用**：双方都手摆；普通精灵按养成模板 5（万变金星不转换），可增减养成插件；白板精英手填面板。
- **PVP**（排位赛、经典竞技场、传奇竞技场）：我方 = 阵型代码 + 背包 `roster.json`；敌方 = 从抓包里「查看对手」消息（`16_24_F` 竞技场、`16_6_11` 排位赛）导入。

**不做**：PVE（关卡规则与敌方加成等用户整理后再接入，接入点是「加成设置」）、幻元技、拼音搜索、战力显示、布阵器以外的养成编辑（星神等级、元魂等）、最优阵搜索。

**结果的定位**：独立运行未经整场验证，页面固定提示「仅供参考」；「不支持」的机制必须醒目。

**约束**（同第一阶段）：Python 标准库 + 原生 HTML/CSS/JS，不引入第三方库、不需要构建、不访问外网；Python 3.8 兼容；注释、日志、报错、界面文字一律简体中文；服务只监听 127.0.0.1。

## 二、架构

```
aoqi_sim/lineup.py         纯函数：布阵 → 战斗输入（试用 / PVP）、对手消息 → 敌方阵容、校验
aoqi_sim/batch.py          纯函数：批量运行与统计汇总
aoqi_client/formation_code.py  新增 encode()（与 decode 往返一致）
aoqi_sim/webserver.py      扩展：新只读接口 + POST 接口；启动时加载一次官方资源并常驻
web/js/sim/*.js            试用主界面、布阵器、加成设置、结果页
web/js/replay.js 等        复用第一阶段组件（mountReplay、board、timeline、detail、state）
```

- 仍是 `python web_main.py`，同一端口。新增参数 `--port-game 8001`（解析抓包时的游戏端口，默认 8001）、`--cache`（官方资源缓存目录，默认程序目录下 `cache/`）。
- **资源加载**：服务启动时（或第一次调用模拟相关接口时）用现有 `resources.fetch_all` + `sources.load_sources` 加载图鉴、技能、模板等，常驻内存；插件库 `plugins.load_dir` 也只加载一次。加载失败时模拟相关接口返回 503 + 中文原因，查看器功能不受影响。
- **写入范围**：只写 `output/sim/web/` 下（阵容 `lineups.json`、运行结果 `runs/<时间>/`）。其他目录只读；`capture/` 只在解析对手时读取，内容不外传。

## 三、数据结构

### 布阵（一方）`Side`

**写计划时修正（2026-10-09）**：原稿把契约/召唤精灵写成与主人同格，不对——阵型代码里契约、召唤精灵占自己的格子（`{p6 r6506 a{p8 r6486}}`：6 号格的契约精灵在 8 号格，即「6+1」的 +1），只有神使与主人同格。所以一方阵容**直接采用阵型代码解码后的结构**，另附代码表达不了的部分：

```json
{"formation": {"ps": [{"p": 0, "r": 7271},
                      {"p": 6, "r": 6506, "ar": 1, "a": {"p": 8, "r": 6486}},
                      {"p": 3, "r": 7580, "ar": 2, "a": {"p": 3, "r": 7573}},
                      {"p": 4, "r": 166645}],
               "sc": {"h": {"i": 307266}, "p": {"i": 806477},
                      "ts": {"s": [{"s": [{"p": 4, "i": 0}], "i": 506496}]}}},
 "extras": {"p0": {"plugins_add": ["星神:诛敌不息"], "plugins_remove": []},
            "p4": {"whiteboard": {"生命": 1000000000, "超物攻": 100000, "超魔攻": 100000,
                                  "超物防": 100000, "超魔防": 100000, "element": "27", "attack_kind": "魔"}}},
 "affix": 0, "scene_plugins_off": [], "scene_plugins_add": [],
 "pvp": null}
```

- `formation`：与 `formation_code.decode` 的结果同构（`ps` 站位与关联、`sc.h` 英雄技、`sc.p` 生效通灵技、`sc.ts` 元能技与目标格）。`p` 就是引擎格子编号 0–8（`slot // 3` 纵深、`slot % 3` 横排）；`ar` 缺省 = 契约、1 = 召唤、2 = 神使；`r` 可以是本体或皮肤 raceId。导入导出直接 `decode`/`encode`。
- `extras`：键 `p<格>` 指该格主精灵，`a<格>` 指位于该格的关联精灵（契约/召唤在自己的格子，神使与主人同格）。
- 白板 = `r` 为 166645（图鉴「[灵初]御界次元·龙尊」，`sign` 精英，`job` 32 → 魔法，属性 27）的精灵，`extras` 必须带 `whiteboard`：生命 1000 万～10 亿，四项攻防各 10 万～300 万（不能为 0，超出范围拒绝）；每方最多 1 只；`element` 默认 27；`attack_kind` 为 `物`/`魔`，默认按图鉴职业编号十位（2 物理、3 魔法；白板 32 → 魔）——双攻相等时引擎无法判断伤害类型（trial-35-1 独立运行时白板攻击全部记「不支持」）。面板口径同 `--unit-panel`：攻防等于设定值，开战生命 = 设定值 + 5544（实测试用战报在 3632～5608 之间浮动，原因未明，差额相对设定值可忽略）。
- `plugins_add`/`plugins_remove`：养成插件 ID，套用现有 `apply_unit_plugins` 的增减逻辑。
- `affix`：阵型加成 0–9（0 为无加成，1–9 见 `engine.FORMATION_AFFIXES`：超物攻+5%、超魔攻+5%、双防+10%、暴击率+15%、防暴率+20%、命中率+20%与抵抗之力+20、闪避率+20%与强化之力+50、破击率+20%、格挡率+20%；编号同现有 `--affix`）。
- `pvp`：PVP 模式下我方为 `{"code": "AQ…LEGEND", "instance_choice": {本体: 实例ID}}`，敌方为 `{"pcap": "capture/….pcapng", "uid": 对手UID}`；此时 `formation` 由导入结果填充、只读。
- 对手消息（`16_24_F`/`16_6_11` 的 `p`）的结构已用真实抓包核对（2026-10-09，capture/roster-20261004-213055 的 10 场战报）：`cf.ps` 是 9 项 `#` 分隔的记录号，**第 i 项就是 i 号格**（0 为空格）；`cf.hs` 英雄技、`cf.pcs` 生效通灵技、`cf.tsd` 元能技（`技能号&目标记录号:…$`）、`cf.addpi` 阵型加成；`cl[]` 是精灵原始记录（`id`、`r` 等，与背包同格式），`sepi` 指向契约精灵记录（契约精灵在 `ps` 里占自己的格子，自身 `srpi` 回指主人），`cepi` 指向同格附属精灵（神使、书灵，不在 `ps` 里）。

### 模拟请求 `POST /api/simulate`

```json
{"scene": "精灵试用" | "排位赛" | "经典竞技场" | "传奇竞技场",
 "left": Side, "right": Side, "n": 10, "seed": 12345 | null}
```

- 左阵 = 阵营 0（挑战方），右阵 = 阵营 1；`seed` 为空时取当前时间。第 i 场种子 = `seed + i`。
- `n` 默认 10，上限 200；第一版同步返回。

### 模拟结果

```json
{"run": "sim/web/runs/20261009-153012", "scene": "…", "n": 10, "seed": 12345,
 "summary": {"wins": [7, 3], "avg_rounds": 4.2, "avg_alive": [5.1, 0.4], "failed": 0,
             "unsupported_total": 14, "unsupported_by_unit": {"1:10001": 14}},
 "units": [{"uid": "0:3273", "name": "…", "team": 0, "alive_rate": 1.0, "avg_damage_dealt": 0,
            "avg_damage_taken": 0, "avg_actions": 8.2, "avg_death_round": null}],
 "battles": [{"i": 0, "seed": 12345, "winner": 0, "reason": "…", "rounds": 4, "alive": [6, 0],
              "unsupported": 1, "error": null}],
 "warnings": ["…构建输入时的警告…"]}
```

- 单位统计口径：输出 = 该单位作为 `actor` 的 `伤害` 事件 `value` 之和加毁灭伤害；承伤 = 作为 `target` 的同类之和；出手 = `出手` 事件数；死亡回合 = 首个 `死亡` 事件的 `round`。均按成功的场次平均。
- 每场的 `Engine.run()` 结果（含 `log`）与构建好的输入写进 `runs/<时间>/battle-<i>.json`、`input.json`；回放时按需读取：`GET /api/sim-battle?run=…&i=…` 返回 `{"units": [...], "log": [...], "winner", "reason", "unsupported"}`，`units` 字段格式同查看器 `/api/replay`，前端直接交给 `mountReplay`。
- 某场引擎抛异常：该场 `error` 写中文原因，其他场照常；汇总只算成功场次，`failed` 计数。

## 四、接口（新增）

| 方法 | 路径 | 作用 |
|---|---|---|
| GET | `/api/catalog` | 精灵库：灵初本体与皮肤，每项 `race_id, base_race_id, name, element, job, sex, has_template5, is_whiteboard`；按图鉴顺序 |
| GET | `/api/presets` | 场景列表与每个场景的上阵上限、默认场景插件（读 `presets/`） |
| GET | `/api/plugins?kind=养成` | 可增减的养成插件列表（ID、名称、说明） |
| GET | `/api/hero-skills`、`/api/element-skills` | 英雄技、元能技选项（ID、名称、说明） |
| GET | `/api/summon?owner=<raceId>` | 该精灵允许的契约精灵（读 `output/summon.json` 或现场解析 `SummonConfig`） |
| GET | `/api/unit-preview?race_id=…` | 模板 5 面板与自动装配的养成插件列表（布阵器设置面板用） |
| GET | `/api/roster` | 背包精灵摘要（实例 ID、本体、名称、战斗力）；无文件时 404 + 「先运行 roster_main.py」 |
| GET | `/api/captures` | `capture/` 下的抓包文件列表（文件名、大小、时间） |
| GET | `/api/opponents?pcap=…` | 解析抓包里的对手消息，返回 `[{uid, name, side: Side}]`（`opponents_from_pcap`，游戏端口 `--port-game`） |
| POST | `/api/formation/decode` | 阵型代码 → 一方 `Side`（试用模式下忽略背包） |
| POST | `/api/formation/encode` | 一方 `Side` → 阵型代码（标注「待游戏验证」） |
| GET / POST | `/api/lineups` | 读取 / 保存已存阵容 `{"left": [5 个 Side 或 null], "right": [...]}` |
| POST | `/api/simulate` | 见第三节 |
| GET | `/api/sim-battle?run=&i=` | 见第三节 |
| GET | `/api/sim-runs` | 历次运行列表 |

- 路径参数仍走 `webdata.resolve` 的越界校验；`pcap` 参数相对程序目录且必须在 `capture/` 内。
- POST 请求体为 JSON，大小上限 1 MB；`Content-Type` 不是 JSON 时 400。
- 校验失败（人数超限、白板越界或超过 1 只、契约关系不在召唤表、精灵没有模板 5、抓包不完整或没有对手消息）→ 400 + `{"error": 中文原因, "details": [...]}`；构建输入的 warnings 放进结果 `warnings`。

## 五、后端模块

### `aoqi_sim/lineup.py`

- `trial_input(src, left, right, scene_name, presets, plugins) -> (BattleInput, warnings)`：
  - 普通精灵：`panel.template_panel(src, race, 5, wildcard_converted=False)` 取面板与养成编码（同 `from_report --trial`），没有模板 5 → 校验错误；
  - 白板：`apply_unit_panels` 口径的面板，单位写 `attack_kind`；
  - 开战状态（生命上限、气势等）按 `initial.py` 计算（同 `from_formation` 路径）；
  - 装配：`inputs._assemble`（技能、天命、词条、养成插件、精灵插件）→ `apply_unit_plugins` 处理增减 → 阵型代码同义字段（英雄技、生效通灵技、元能技）→ 阵型加成 → 场景预设（`presets.py`）与开关。
  - 抽取 `from_report` 中试用单位构建的公共部分为内部函数，两边共用，不复制粘贴。
- `pvp_input(src, left_code, instance_choice, roster, opponent, scene_name, presets, plugins)`：我方 `from_formation` 的单位构建；敌方 `lineup_from_opponent`；平衡调整按现有 `_arena_adjust_plugins`。
- `lineup_from_opponent(src, opponent) -> (Side 只读表示, units, warnings)`：按 `cf` 阵容与 `records` 原始记录（`panel_from_raw`）构建敌方单位，契约关系取 `sepi/cepi`（见记忆「契约字段与五王名单」）。
- `validate(side, scene)`：上阵人数（按场景：试用不超过 9，排位/经典竞技场 6+1，传奇竞技场 5+1）、白板范围与数量、契约关系合法性、同格只允许主人 + 关联单位。

### `aoqi_sim/batch.py`

- `run_batch(inp, plugins, n, seed, on_battle=None) -> dict`：循环 `Engine(inp_with_seed, plugins).run()`，捕获单场异常；`on_battle(i, result)` 回调用于写盘；返回第三节的汇总结构。
- `summarize_units(results, units)`：第三节口径。

### `formation_code.encode(decoded) -> str`

- 与 `decode` 互逆：`decode(encode(decode(code))) == decode(code)`；测试用仓库现有测试中的真实格式样例做往返。

## 六、前端

文件放 `web/js/sim/`：`main.js`（路由注册）、`home.js`（试用主界面）、`editor.js`（布阵器）、`affix.js`（加成设置弹窗）、`unit.js`（精灵/白板设置面板）、`library.js`（精灵库）、`result.js`（结果页）、`pvp.js`（背包与对手导入）。路由 `#/sim`、`#/sim/edit?side=0|1`、`#/sim/result?run=…`；首页（`#/`）加「试用模拟」入口。当前编辑中的双方阵容存在内存并镜像到 `localStorage`（容错：读写失败不影响使用）；「保存」才写 `/api/lineups`。

### 试用主界面 `#/sim`

- 顶部：场景下拉、批量场数（默认 10）、种子（空 = 随机）。
- 左右两张卡片：小九宫格（头像位用名称文字、去掉「[灵初]」前缀）、英雄技名、全阵速度（面板速度之和）、按钮「布阵」「加成设置」；PVP 模式下右阵按钮换成「从抓包导入对手」。
- 中间「开始战斗」：两边任一方校验不通过时不可点，悬停显示原因。
- 底部：已保存阵容槽「左阵 1–5」「右阵 1–5」（点载入，按钮「保存到当前槽」）。

### 布阵器 `#/sim/edit?side=`

- 三栏：左栏（通灵技、英雄技、契约兽、元能技、幻元技（灰）、加成）、中间 3×3（我方第 1 纵列在右；空格显示格子编号 `slot+1`；选中格描边）、右侧精灵库（汉字搜索、属性与职业筛选、「白板」开关、翻页，每页 20）。
- 操作：点格子选中 → 点精灵库放入；点已上阵精灵 → 打开设置面板；「下阵」移除选中格；「导入代码」弹出文本框；「导出代码」显示代码并标「待游戏验证」。
- 设置面板：普通精灵显示模板 5 面板（只读）与已装配养成插件（可去掉、可从列表添加）；白板五个滑块 + 数值框（范围见第三节）、属性、物/魔选择。
- 契约兽：选主人（阵上精灵）→ 列出 `/api/summon` 允许的契约精灵 → 选关系类型。
- PVP 我方：精灵库换成背包（同本体多只时显示实例与战斗力），默认用导入阵型代码。

### 加成设置弹窗

- 阵型加成 10 选 1（无加成 + 9 项，名称同游戏，编号见第三节 `affix`）。
- 场景插件列表：当前场景预设带的插件默认勾选，可逐项取消；「追加插件」从场景插件库选。

### 结果页 `#/sim/result?run=`

- 汇总条：场数、双方胜场与胜率、平均回合、平均存活；固定提示「独立运行结果未经整场验证，仅供参考」。
- 「不支持」：总数 > 0 时黄色提示条，点开按单位列出消息（去重计数）。
- 单位统计表（第三节口径），可按列排序。
- 各场列表：种子、胜方、原因、回合、存活、不支持数、「回放」；失败场次显示错误。
- 「回放」：取 `/api/sim-battle` 后调用 `mountReplay`（无 checks，差异列表与模块标签隐藏）。
- 「复制为试用实验单」：生成纯文本（场景、双方阵容逐格、白板面板、增减插件、英雄技、加成、导出的阵型代码、种子），复制到剪贴板（失败时显示文本框供手动复制）。

## 七、测试与验收

**pytest（合成数据，禁止依赖 `capture/`、`output/`、网络）**：
- `tests/sim/test_lineup.py`：普通精灵 + 白板 + 契约的试用输入（单位、面板来源、`attack_kind`、插件增减、场景插件开关、阵型加成）；校验错误（人数、白板范围与数量、契约不合法、无模板 5）；`lineup_from_opponent`（合成对手消息）。合成 `src` 沿用现有测试的构造工具（`tests/sim/` 下构造图鉴、模板的辅助函数），不足时在测试里补最小字段。
- `tests/sim/test_batch.py`：同种子可复现；不同种子可不同；单场异常不影响其他场；单位统计口径。
- `tests/client/test_formation_code.py` 追加 `encode` 往返测试。
- `tests/sim/test_webserver.py` 追加：各新接口状态码与结构、POST 体过大/非 JSON、`pcap` 越界、写入只落在 `output/sim/web/`（测试里用临时目录作为 root）、资源加载失败时 503。

**验收（Claude，真实数据）**：
1. 摆出 trial-35-1 的阵容（秩序打白板，白板面板按实验单），跑 10 场，对比战报的伤害量级、胜负与「不支持」数量（预期白板攻击不再「不支持」）。
2. 导入一个真实阵型代码、导出再导入，阵容一致。
3. PVP：用已有对手抓包导入敌方，我方导入代码，跑 10 场。
4. 结果页回放、单位统计、实验单文本逐项核对。

## 八、执行分批（给 DeepSeek Harness）

- **第 1 批（后端 + 接口）**：`formation_code.encode`、`lineup.py`、`batch.py`、webserver 扩展与全部接口、测试。验收后合并。
- **第 2 批（前端）**：`web/js/sim/**`、首页入口、样式；在第 1 批合并后的代码上做。
- 两批都在 `codex/<名>` 分支工作树里做；禁止读取 `capture/`、`output/`；不联网；不提交。实现计划另写（`docs/superpowers/plans/2026-10-09-trial-simulator-*.md`）。
