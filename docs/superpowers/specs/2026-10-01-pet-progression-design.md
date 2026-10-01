# 养成信息解码与强化/抵抗之力 设计文档（第二期）

日期：2026-10-01
前置：`2026-10-01-pet-roster-capture-design.md`（第一期，已合并）

## 1. 目标

在第一期的基础上：

1. 把每只精灵的星神（`sgs`）、天迹星轮（`astrolabe`）、源兽神觉（`shenjue`）、元魂（`badge`）四个编码解成名称、等级和状态；
2. 按客户端的计算方式，算出**强化之力**、**抵抗之力**；
3. 在 Excel 中以「摘要列 + 养成明细表」的形式展示，在 JSON 中给出结构化数据。

## 2. 已确认的需求决策

| 决策点 | 结论 |
|---|---|
| 展示方式 | 精灵属性表新增强化、抵抗两列；四个编码列改为可读摘要；新增「养成明细」表 |
| 阵型站位表 | 新增强化、抵抗两列；阵型网格表不变 |
| 数据来源 | 官方静态资源中的 4 个服务模块，和图鉴一样走缓存下载 |
| 传说石 | 抓包中全部为空，无法验证；不为空时只给 warning，不计入强化、抵抗 |

## 3. 已验证的数据事实（2026-10-01，基于 `capture/pets.pcapng`）

### 3.1 配置所在模块

| 养成 | 模块路径 | 配置形式 |
|---|---|---|
| 元魂 | `petbadge/petbadgeservice` | 内嵌 XML，SymbolClass 名以 `PetBadgeConfig_sXMLClass` 结尾 |
| 天迹星轮 | `astrolabe/astrolabeservice` | 内嵌 XML，以 `AstrolabeConfig_sXMLClass` 结尾 |
| 星神 | `stargodv3/stargodservice` | 内嵌 XML，以 `Sgsv3Config_sXMLClass` 结尾（同模块里还有 Sgsv2 的 XML，不用） |
| 源兽神觉 | `sacredequipment/sacredequipmentservice` | 类 `SE_SacredEquipmentConfig` 的 cinit 中的常量 `SACRED_EQUIPMENT_CONFIG = {"<id>": {id, name, sourceId, isOnline, desc}}` |

XML 的结构如下：

- **元魂**：`<s defineId name type>`。
  - `type="0"`：普通元魂，下面有若干 `<l name level effectDesc propsStr .../>`；
  - `type="1"`：专属元魂，`<s>` 本身带 `effectDesc` 和 `propsStr`，没有 `<l>`。
- **天迹星轮**：`<s defineId name locatedTypeId exclusive basicBuff twinkleBuff twinkleProps .../>`。
  - `locatedTypeId` 为 0 = 核心，1 = 连结，2 = 星灵；
  - `exclusive="1"` 表示专属星灵。
- **星神**：`<s defineId name>`，下面有若干 `<l level battleProperty desc .../>`。
  - 碎片类条目（如「小碎片」）没有 `<l>`；
  - `desc` 中的数值写在花括号里，如 `增加暴击率:{66%}`。

效果字符串（`propsStr`、`twinkleProps`、`battleProperty`）的格式都是 `属性名+数值`，多项用 `#` 连接，例如 `暴击率+0.21#抵抗之力+84#强化之力+100`。属性名与客户端 `PetBattlePropertyType` 的中文名一致，其中与本期相关的有：

- 六项特殊属性：暴击率、防暴率、命中率、闪避率、破击率、格挡率；
- 强化之力、强化之力装备；
- 抵抗之力、抵抗之力装备。

### 3.2 编码格式

| 字段 | 格式 | 例子（雍华绮羽·女帝） |
|---|---|---|
| `sgs` | 8 项，以 `#` 分隔；每项为 `星神编号:等级:实际星编号`。实际星编号与星神编号不同时，表示由「万变红星」或「万变金星」转化而来；编号 0 表示空槽 | `66:8:66#65:8:65#67:8:67#69:8:69#76:8:76#86:8:86#70:8:70#74:8:80` |
| `astrolabe` | 若干段，以 `\|` 分隔；段内各项以 `#` 分隔。两段式 `编号:点亮` 是核心或连结，三段式 `编号:点亮:闪耀` 是星灵 | `0:1\|1:1#357:1:1\|1:1#353:1:0\|1:1#351:1:1\|1:1#355:1:0\|420:1:1` |
| `badge` | 两个槽，以 `\|` 分隔；每槽为 `元魂编号:等级#专属元魂编号:1`，编号 0 表示空 | `615:7#403:1\|616:7#404:1` |
| `shenjue` | `源兽编号#星级方案#阶级方案\|星级:阶级`（取自客户端 `PetSacredEquipmentSlot.parseServerInfo`） | `1042#1#12\|8:7` |

### 3.3 生效规则与计算

- **星神**：按等级取 `<l>` 的 `battleProperty`。
- **天迹星轮**：星灵闪耀（第三段为 1）时，`twinkleProps` 生效。核心、连结和已点亮星灵的 `basicBuff`（全属性率）只影响基础属性，与本期的计算无关。
- **元魂**：普通元魂按等级取 `propsStr`；专属元魂取 `<s>` 上的 `propsStr`。
- **源兽神觉**：只解码名称和星级、阶级，不参与计算（其配置中不含特殊属性和强化、抵抗）。
- **强化之力** = 上述生效效果中「强化之力」与「强化之力装备」的和，再向下取整；**抵抗之力**同理。这与客户端 `CalProperty.getValue` 一致：`EXT_STRENGTHEN_POWER + EQUIPMENTS_STRENGTHEN_POWER`，再由 `ComputableBattleProperty.modify` 执行 `Math.floor`。
- 阵型服务（`formationservice`）中「命中率+20%，抵抗之力+20」之类的文字是战斗中的阵容加成，不属于面板属性，不计入。

### 3.4 验证结果

- 背包 84 只精灵逐只计算星神、元魂、星轮三个来源的六项特殊属性，分别与服务器的 `sgep`、`bep`、`aep` 比对：**全部一致**。
- 雍华绮羽·女帝：强化之力 100、抵抗之力 84，与游戏截图一致。来源是元魂 616「神盾·锤炼技巧」7 级，353「星灵·闪避与强化」因为没有闪耀而不生效。
- 抓包中的星轮编码：所有项都已点亮；星灵中闪耀 230 个、未闪耀 188 个。
- 所有精灵的传说石字段 `lss` 都是空的。

## 4. 架构

```
aoqi_client/
├── progconfig.py      # 从 4 个模块中读出配置
├── progression.py     # 解码、生效判断、强化/抵抗计算、自检
├── resources.py       # NEEDED 新增 4 个模块
├── roster_export.py   # 新增列和「养成明细」表
roster_main.py         # 下载新增模块，调用解码
client_main.py         # fetch_all 改为只取它需要的 4 个资源
```

数据流：

1. `fetch_all` 下载图鉴的 3 个资源和养成配置的 4 个模块；
2. `progconfig.load_config(files)` 得到 `ProgConfig`；
3. 对每只精灵调用 `progression.decode_pet(raw, cfg)`，得到养成信息、强化和抵抗，以及 warnings；
4. 把结果合并进精灵记录；
5. 由 `roster_export` 输出。

### 4.1 resources.py

`NEEDED` 新增以下 4 项：

```
"petbadgeservice": "petbadge/petbadgeservice"
"astrolabeservice": "astrolabe/astrolabeservice"
"stargodservice": "stargodv3/stargodservice"
"sacredequipmentservice": "sacredequipment/sacredequipmentservice"
```

`client_main.run` 调用 `fetch_all` 时改为传 `keys=("interfaces", "petdictionarydata", "petdictionarydataupdate", "battleconfig")`，行为不变。

### 4.2 progconfig.py

- `ConfigError(Exception)`。
- `ProgConfig`，包含 4 个 dict，键都是 int 编号：
  - `badge`：`{id: {"name", "type": int, "effect", "props", "levels": {lv: {"name", "effect", "props"}}}}`。其中 `props` 为原始效果字符串；专属元魂的 `effect`、`props` 取 `<s>` 上的值，`levels` 为空。
  - `astrolabe`：`{id: {"name", "kind", "basic", "twinkle_desc", "twinkle_props"}}`。`kind` 取值为「核心」「连结」「星灵」「专属星灵」；`basic` 为 basicBuff，`twinkle_desc` 为 twinkleBuff，`twinkle_props` 为 twinkleProps。
  - `stargod`：`{id: {"name", "levels": {lv: {"props", "desc"}}}}`。`desc` 已去掉花括号。
  - `shenjue`：`{id: {"name", "desc"}}`。
- `load_config(files) -> ProgConfig`：`files` 是 `fetch_all` 返回的 `Resources.files`。
  - XML 用 `swf.binary_blobs` 取出，按类名后缀匹配；
  - 源兽常量用 `avm.evaluate_cinit` 求值，在 `SE_SacredEquipmentConfig` 类中取 `SACRED_EQUIPMENT_CONFIG`；
  - 找不到某份配置时，抛 `ConfigError("<模块> 中找不到 <配置名>，资源结构可能已变化")`。

### 4.3 progression.py

- `parse_props(s) -> Dict[str, float]`：解析 `名+值#名+值`，同名的值累加；无法解析的片段忽略。
- `decode_stargod(code, cfg) -> (items, warnings)`。每项：

```
{"index", "id", "name", "level", "star_id", "star_name", "effect", "props", "active": True}
```

  - `star_name` 只在 `star_id` 与 `id` 不同时填写，否则为空串；
  - 编号 0 的空槽跳过。
- `decode_astrolabe(code, cfg) -> (items, warnings)`。每项：

```
{"segment", "id", "name", "kind", "lit", "twinkle", "active", "effect", "props"}
```

  - 核心、连结：`twinkle` 为 None，`active = lit`，`effect = basic`，`props` 为空；
  - 星灵：`active = twinkle`，`effect = twinkle_desc`，`props` 只在闪耀时为 `parse_props(twinkle_props)`，否则为空。
- `decode_badge(code, cfg) -> (items, warnings)`。每槽两项（元魂、专属元魂），编号 0 跳过。每项：

```
{"slot", "category": "元魂" | "专属元魂", "id", "name", "level", "effect", "props", "active": True}
```

  - 专属元魂的 `level` 为 None。
- `decode_shenjue(code, cfg) -> (info | None, warnings)`，其中 `info` 为：

```
{"id", "name", "star_plan", "stage_plan", "star_level", "stage_level", "effect"}
```

  `effect` 取配置里的 `desc`。源兽编号为 0 时表示没有源兽，返回 `(None, [])`。
- 查不到编号时：名称记为 `未知(<编号>)`，`props` 为空，并记 warning。
- 格式不对时（段数、整数解析失败）：返回空列表（源兽返回 None），并记 warning，warning 里带原始字符串。
- `decode_pet(raw, cfg) -> (prog, warnings)`，其中 `prog` 为：

```
{"stargod": [...], "astrolabe": [...], "badge": [...], "shenjue": {...} | None,
 "strengthen_power": int, "resist_power": int,
 "summary": {"stargod": str, "astrolabe": str, "shenjue": str, "badge": str}}
```

  - 强化、抵抗按 3.3 计算：把所有 `active` 项的 `props` 加起来；
  - 星神、星轮、元魂中任一来源解码出问题（格式错误、编号或等级查不到）时，强化、抵抗不可信，记为 None（Excel 留空），且该来源跳过自检，避免同一个根因重复报 warning；
  - 四个编码字段不是字符串时（AMF3 类型意外），先转成字符串，交给解码器按格式错误处理，不抛异常；
  - **自检**：分别用星神、元魂、星轮三个来源的 `props` 算出六项特殊属性，与 `raw` 中的 `sgep`、`bep`、`aep` 比较。任一项差值超过 0.005 时，记 warning「<名字>（实例 <id>）的<来源>特殊属性与服务器不一致：计算 […]，服务器 […]」。服务器字段缺失或格式不对时跳过比较；
  - `raw` 中 `lss` 不为空时，记 warning「<名字> 带有传说石，强化/抵抗之力可能未计入传说石加成」。
- **摘要格式**：
  - 星神：`有如神助8、戍御圣躯8、反守为攻8(万变红星)`，按顺序，用「、」连接；
  - 天迹星轮：`闪耀：A、B；未闪耀：C`，只列星灵（含专属星灵），某一组为空时省略该组；
  - 源兽神觉：`神·通灵师源兽 星8 阶7`；
  - 元魂：`神盾·夯实基础7+通灵师元魂-减伤速度；神盾·锤炼技巧7+通灵师元魂-小攻大防`，每槽一段；没有专属元魂时省略「+…」。

### 4.4 roster_export.py

- **精灵属性**：
  - 在「格挡率」后插入「强化之力」「抵抗之力」两列；
  - 「星神」「天迹星轮」「源兽神觉」「元魂」四列改为显示 `summary`；
  - 精灵没有 `progression` 时（例如配置加载失败），这四列仍显示原始编码，强化、抵抗留空。
- **养成明细**（新 sheet，在「精灵属性」之后）：
  - 列：实例ID、精灵、类别、序号、名称、等级、状态、生效、效果；
  - 排序：精灵顺序同「精灵属性」表；每只精灵内按星神 → 天迹星轮 → 源兽神觉 → 元魂排列；
  - 「状态」：
    - 星神：实际星名称（如「万变红星」），没有则为空；
    - 星轮：「已点亮」或「未点亮」，星灵再加「、已闪耀」或「、未闪耀」；
    - 元魂：专属元魂写「专属」；
    - 源兽神觉：`星8 阶7`；
  - 「生效」：是或否；源兽神觉为空。
- **阵型站位**：在「超魔防」后加「强化之力」「抵抗之力」两列。
- JSON 中每只精灵新增 `strengthen_power`、`resist_power`、`progression`（即 `decode_pet` 返回的 `prog`）。

### 4.5 roster_main.py

- `DICT_KEYS` 加上 4 个模块的键。
- 资源下载：先下载图鉴的 3 个资源和 4 个养成模块；失败时退回只下载图鉴，并记 warning「养成配置下载失败：…，强化/抵抗与养成信息未解码」。只有图鉴也下载失败时，才以「资源下载失败」退出。
- 图鉴解析完成后调用 `load_config`：
  - 抛出 `ConfigError`，或 `SwfError`、`AbcError`、`AvmError` 时：**不退出**，记 warning「养成配置加载失败：…，强化/抵抗与养成信息未解码」，其余照常输出（第一期功能不受影响）。
- 对每只精灵调用 `decode_pet`，把 `strengthen_power`、`resist_power`、`progression` 合并进精灵记录，warnings 汇总。
- 汇总行增加「养成自检不一致 N 只」，N 为自检 warning 涉及的精灵数，为 0 时也显示。
- 先逐条打印 warning，再打印汇总行，避免 warning 很多时汇总行被刷到屏幕外。

## 5. 测试

- `test_progression`：用 3.2 中雍华绮羽·女帝的四个真实编码，加上从真实配置中摘出的少量条目，构造 `ProgConfig`。断言：
  - 各解码项的名称、等级、状态正确，星神「万变红星」映射显示正确；
  - 强化之力 100、抵抗之力 84；
  - 用 3.4 中的服务器值做自检，没有 warning；人为改动服务器值后会产生 warning；
  - 摘要格式；
  - 编号查不到、格式错误、传说石不为空时，只记 warning，不抛异常；
  - 「强化之力装备」也会计入；带小数时向下取整。
- `test_progconfig`：以 4 个真实模块作为夹具（`tests/client/fixtures/` 下，共约 355KB）。断言能读出 616「神盾·锤炼技巧」7 级、403 专属元魂、353「星灵·闪避与强化」（星灵）、0「星迹·核心」（核心）、67「有如神助」8 级、1042「神·通灵师源兽」。模块缺少配置时抛 `ConfigError`。
- `test_resources`：确认 `NEEDED` 新增了 4 个键。
- `test_main`（client_main）：确认只下载它需要的 4 个资源，不下载养成模块。
- `test_roster_export`：新增列的位置；摘要显示；「养成明细」表的行数和列；没有 `progression` 时退回显示原始编码。
- `test_roster_main`：端到端测试，下载器表格加入 4 个模块夹具，测试精灵使用 3.2 中的真实编码，断言强化之力 100、抵抗之力 84；配置模块损坏时不退出，只记 warning。
- **真实验证**（手动）：对 `capture/pets.pcapng`，汇总行显示「养成自检不一致 0 只」；雍华绮羽·女帝强化之力 100、抵抗之力 84；「养成明细」表约 2000 行。

## 6. 不做的事

- 不计算传说石带来的强化、抵抗（没有样本可以验证）；
- 不解码源兽神觉的星级、阶级加成属性；
- 不重算生命、超四维等基础属性（服务器已给最终值）；
- 不解析星神 v2 的配置（抓包中所有星神编号都在 v3 配置里）。
