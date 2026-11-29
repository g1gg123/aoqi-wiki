# PVP 战报基准目录（`data/pvp_benchmarks/`）

> **这是目录规范，不是数据。** 仓库里只提交 `README.md` / `schema.json` / `.gitignore` 三个文件；
> `battles/`、`index.json` 与抓包全部被 `.gitignore` 忽略，**永远不入库**。
>
> 采集工具：`tools/air_pvp_export.py`（CLI + 可复用库）。下游消费方：
> `tools/pvp_calibration.py`（真实 PVP 校准集，SCHEMA v1）。
> 方案与协议证据见 `docs/research/2026-11-25-air-aoqi竞技场排位历史战报自动查询与导出方案.md`。

---

## 1. 这个目录干什么用

把「Air奥奇传说」里打完的**竞技场 / 传奇竞技场 / 排位赛**战报，配上

1. 服务器战报本体（`16_24_E`、战报回顾帧、Air 面板导出的回放），
2. 对手守阵（`16_24_F` / `16_6_2`，或 `capture/` 的历史守阵），
3. 我方进攻阵型码（`--code`，或背包 JSON 里 `roster_main` 抓到的阵型），
4. 实战胜负（战报 `win` = 获胜队伍号 + 我方队伍号 `ownTeamIds` / 导出者昵称）

拼成一条**基准记录**落盘，再一键同步成 `aoqi_sim.pvp_calibration` 的样本，
用来评估「模拟器预测 vs 真实胜负」。

**这个目录不存"我打得有多好"，只存"真实对局的事实"。** 所以：

- 缺什么就写 `missing_fields`，**不补、不猜、不造**；
- `calibration_ready=false` 的记录**照样完整保存**（战报、上阵信息、缺项原因都在），
  等补到守阵 / 阵型码 / 场景后会自动「补全」同一条记录（`update_count` 自增）。

---

## 2. 文件结构

```text
<out_dir>/                               # 默认 data/pvp_benchmarks
├── README.md                            # 本文件（入库）
├── schema.json                          # record.json / index.json / defender.json 的 JSON Schema（入库）
├── .gitignore                           # 采集产物一律忽略（入库）
├── .own_profile.json                    # 己方玩家名白名单（本机，忽略）
├── .active_attack_code.json             # 我方当前出战阵型码（推荐页上报，本机，忽略）
├── index.json                           # 索引：schema_version / updated_at / stats / entries（忽略）
└── battles/                             # 一场一个目录（忽略）
    └── <record_key>/
        ├── record.json                  # 基准记录元数据
        ├── battle-inspection.json       # battle_report.inspect_messages 的规范化结果
        └── defender.json                # 配对到的对手守阵（没配对到就没有这个文件）
```

### 2.1 `record_key` 怎么来

| 情况 | 形状 | 说明 |
| --- | --- | --- |
| 战报带 `bi` | `bi_44626281191` | 正常情况；同一场重复导入 = 同一条记录 |
| 战报没有 `bi` | `fp_<sha256前16位>` | 按战报内容指纹去重 |

### 2.2 `record.json` 关键字段

| 字段 | 含义 |
| --- | --- |
| `scene` / `scene_source` / `scene_confidence` | `arena` / `legend` / `rank`；来源 `explicit`（--scene）/ `command`（命令族）/ `unknown`。**判不出就是 null** |
| `winner` / `actual_winner` | 己方视角：0 = 我方胜、1 = 敌方胜（两个字段同值；后者是校准集的名字） |
| `reported_winner` / `own_team_id` / `own_team_source` | 战报原始 `win`、我方队伍号，以及它是从 `ownTeamIds` 还是导出者昵称 `nn` 得到的 |
| `opponent` | 敌方玩家名（战报里**没有**敌方 uid）、是否配对到守阵、按 uid 还是按名字配的 |
| `defender_source` / `defender_path` / `defender_summary` | 守阵从哪来（`live:` / `capture:` / `explicit-json` / `batch:`）、守阵摘要 |
| `attacker_formation_code` / `attacker_formation_source` | 阵型码与来源（`explicit` / `roster_formation` / `none`） |
| `attacker_formation_self_check` | 自检：decode↔encode 往返、官方格式 to_game → game_encode → game_parse |
| `attacker_summary` | 战报里的我方上阵（`fighter_id` / `race_id` / 格子 n=y*3+x / 身份标记），**人工补码的原料** |
| `calibration_ready` / `missing_fields` / `missing_notes` / `missing_reasons` | 是否齐备、缺哪些字段、为什么缺 |
| `calibration_sample_status` / `calibration_sample_preview` | 样本状态（`ready` / `blocked`）与预览（守阵只给摘要） |
| `calibration_sync` | 最近一次同步进校准集的结果（`sample_id` / `fingerprint` / `path`） |
| `real_battle_path` | 指向本目录 `battle-inspection.json` 的**绝对路径** |

### 2.3 为什么 `battle-inspection.json` 里 actions 出现两次

`pvp_calibration._resolve_real_battle()` 只认顶层 `{"actions": [...]}`，
而 `battle_sim_main from-report --inspection` 只认 `status` + `battles[]`。
为了**一份文件同时喂两边**，本工具写的 `battle-inspection.json` 同时带：

- `status` / `battles[]` / `warnings`（与 `battle_report_export.write_inspection` 同形）；
- 顶层 `actions`（与 `battles[0].actions` 逐字相同）。

代价：一场真实战报约 1.3MB → 2.1MB。换来的是「不改 `aoqi_sim` 一行代码」就能两用。

---

## 3. 三种采集工作流

三条入口都**只读**：不写游戏内存、不注入、不 hook、不修改 `Air奥奇传说.exe`。

### 3.1 `live`：打的时候自动采（推荐）

开着 Air奥奇传说打竞技场 / 排位，另开一个终端：

```powershell
# 默认监视 Air奥奇传说（先试 Air，再退回 memlive 的默认窗口表）
python tools/air_pvp_export.py live

# 指定窗口标题 / PID、2 秒一扫、跑 10 分钟后自己停
python tools/air_pvp_export.py live --title Air奥奇传说 --poll 2 --seconds 600

# 调试：只扫一次就退出（不预热，内存里已有的帧也会被当新帧）
python tools/air_pvp_export.py live --once
```

行为要点：

- 内存里搜的命令表 = `memlive.PVP_BENCHMARK_COMMANDS`（既有 12 条实时对手命令 +
  `16_24_H` / `16_6_12` / `16_6_25` / `16_6_29` 这 4 条「战报回顾 / 战斗结果」命令）；
- 收到 `16_24_F` / `16_6_2` / `16_6_11` → 守阵入会话池（按 uid 与玩家名双重索引，保留最新一条）；
- 收到 `16_24_A` → 记战区线索（只记录，**不用它硬猜经典 / 传奇**）；
- 收到含 or + fr 的战报帧 → 立刻配对守阵、落盘、更新 `index.json`；
- **战报先到、守阵后到**也能救回来：缺守阵的记录会进 pending，之后每次守阵入池都重试补配；
- `--sync-calibration`：记录一就绪就立刻同步校准集。

### 3.2 `import`：导入导出的文件 / 抓包

```powershell
# 1) Air 面板「战斗记录 → 勾选 → 导出选中」得到的 aoqi-battle-replay（单场或批量）
python tools/air_pvp_export.py import --input "D:\exports\战斗回放.json"

# 2) 原始下行消息（例如 16_24_E + 16_24_F 同一个 JSON，或 messages[] 批量）
python tools/air_pvp_export.py import --input output\精灵试用\10-11\pvp1.json --scene arena

# 3) pcapng 抓包（端口 8000 与 8001 都解析，绝不漏 8001）
python tools/air_pvp_export.py import --input capture\roster-20261121-183835.pcapng

# 4) 已解析的 battle-inspection.json（直接复用 battles[]）
python tools/air_pvp_export.py import --input output\battle\11-25-13-22\battle-inspection.json

# 5) 显式指定守阵 + 显式阵型码 + 立刻同步校准集
python tools/air_pvp_export.py import --input "D:\exports\战斗回放.json" ^
    --defender-json capture\arena-merged.json ^
    --code "AQ...LEGEND" ^
    --scene arena --tag 手动补录 --sync-calibration
```

识别的 4 种输入格式：

| 格式 | 判据 | 场景能否推出 |
| --- | --- | --- |
| `aoqi-battle-replay`（`.json` / `.aoqireplay`） | `format == "aoqi-battle-replay"`，`reports[]`（v1）或 `records[]`（v2 容器） | **不能**（文件里没有命令号）→ 要 `--scene` |
| 原始下行消息 | 单条 `{_cmd, …}`、消息列表、或 `{"messages": […]}` | `16_6_*` → rank、`16_24_*` → arena |
| `.pcapng` | 文件头 `0a0d0d0a` | 同上（按包里的命令） |
| `battle-inspection.json` | 顶层 `battles[]` | 按 `battles[i].command` |

同一个文件里既有守阵又有战报时（例如一份 pcap、一份含 `16_24_F` + `16_24_E` 的 JSON），
工具会**先把守阵入池再处理战报**，所以能自动配对。

退出码：0 正常、1 读写失败、2 参数或解析错误。

### 3.3 `watch-dir`：Air 面板一点「导出」就自动入库

```powershell
# 盯住导出目录（Air 的浏览器下载目录 / 你自己建的 bench-inbox）
python tools/air_pvp_export.py watch-dir --dir "D:\bench-inbox" --scene arena

# 只扫一轮（脚本化 / 测试用）
python tools/air_pvp_export.py watch-dir --dir "D:\bench-inbox" --once
```

只处理 `.json` / `.aoqireplay` / `.pcapng` / `.pcap`；同一个文件（大小 + 修改时间都没变）
不会重复处理；`.etl` 无法解析，直接跳过（先 `etl2pcap` 转 pcapng）。

---

## 4. 从基准目录到校准集

### 4.1 看现状

```powershell
python tools/air_pvp_export.py status
python tools/air_pvp_export.py status --json
```

输出：总数、分场景、校准就绪 / 待补、按缺失字段分类的缺口统计、来源分布、场景置信度、最近记录。

### 4.2 批量同步（建议先 --dry-run）

```powershell
# 只校验与统计，不写任何文件
python tools/air_pvp_export.py sync-calibration --dry-run

# 正式同步（默认写 data/pvp_calibration/samples/<指纹>.json）
python tools/air_pvp_export.py sync-calibration

# 只同步排位赛，写到别的校准目录
python tools/air_pvp_export.py sync-calibration --scene rank --calibration-dir D:\calib
```

同步时对每条就绪记录：组装样本 → `pvp_calibration.validate_sample` 校验 →
`CalibrationStore.add` 原子导入（同指纹返回 `created=False`，**不会覆盖**已有样本）。
打印「新增 / 重复 / 跳过(未就绪) / 非法」四类计数，并把结果回写进 `record.json` 的 `calibration_sync`。

### 4.2.1 重解析历史记录（`reparse` / `refresh-index`）

旧的 `record.json` 是按当时的解析规则算出来的（例如 4 场排位当初没识别出我方队伍号，
把己方昵称当成了对手）。解析规则改进后，可以**只读**已落盘的 `battle-inspection.json` 重算：

```powershell
# 全部记录重解析（战报原文一个字节都不改；created_at / 已配对守阵 / 已绑定阵型码原样保留）
python tools/air_pvp_export.py reparse

# 只重解析这几条
python tools/air_pvp_export.py reparse --record bi_44640597674 --record bi_44642050548

# 只按 record.json 重建 index.json（记录本身不动）
python tools/air_pvp_export.py refresh-index
```

重解析会打印每条记录的字段变化（旧值 → 新值）；`winner_verdict` 是新增的交叉核对：按逐条目标
生命轨迹推出「谁全灭」，与战报 `win` 对照，矛盾时把胜负降级为未判定并在 `missing_reasons` 写明原因。

### 4.2.2 己方身份白名单（排位战报必需）

排位下行消息（`16_6_12` / `16_6_25` / `16_6_29`）**没有 `ownTeamIds`、也没有导出者昵称 `nn`**。
要反推「哪支队伍是我方」，需要至少一处己方玩家名来源（四处合并、去重保序）：

| 来源 | 写法 |
| --- | --- |
| 命令行 | `--own-name JKjk1520`（可重复，或逗号分隔） |
| 环境变量 | `$env:AOQI_OWN_PLAYER_NAMES = "JKjk1520"` |
| 配置文件 | `data/pvp_benchmarks/.own_profile.json` → `{"names": ["JKjk1520"]}`（已 gitignore） |
| 历史记录 | 已落盘中 `own_team_source` 是 `ownTeamIds` / `exporter_nickname` 的记录里带的己方昵称（自动） |

识别成功后 `own_team_source = "own_player_name_match"`；**判不出时绝不把己方昵称写成对手名**
（对手名留空 + `opponent.ambiguous` 说明 + `missing_reasons.defender`）。

### 4.2.3 我方出战阵型码：上报、自动绑定与历史补录

推荐页点「复制阵型代码」（以及布阵器 PVP 页签点「导入」）时会**静默**上报当前阵型码：

```text
POST /api/pvp/active-attack-code   {"code": "AQ…LEGEND", "scene": "rank", "source": "recommend-page"}
GET  /api/pvp/active-attack-code   → {available, code, scene, updated_at, source, path}
```

服务端只落一个 `data/pvp_benchmarks/.active_attack_code.json`（已 gitignore）。`live` 采到新战报时：

1. 解码该阵型码得到**我方主精灵**（`ps` 里没有被 `a` 引用的条目）；
2. 与战报 `own_team` 的出战主精灵逐格比对：排除 `ics` 契约/召唤、`ias` 克隆、`ibs` 后登场、
   `icr` 猎手/替身；有本地图鉴时双方 raceId 都先经 `formation_code.base_race_of` 归到**本体**
   （阵型码写本体、战报写皮肤，直接比 raceId 会把正确代码误拒；归一化说明写进 verify 的
   `normalized` / `normalization_note`，图鉴不可用时平滑回退直接比对）；
3. **逐格一致（且英雄技一致）才绑定**，来源标 `attacker_formation_source = "active_code_verified"`；
   不一致**拒绑**，差异写进 `record.json` 的 `warnings` 与 `attacker_formation_verify`。

历史记录可以事后补录（每场都要过同一套核验）：

```powershell
python tools/air_pvp_export.py backfill-code --record bi_44640524400 --code "AQ…LEGEND"
python tools/air_pvp_export.py backfill-code --all-missing --code "AQ…LEGEND"
# 确实要强制绑定（未通过核验）时才加 --force：来源标 manual_backfill_forced，并把差异写进 warnings
```

`--all-missing` 只绑定通过核验的场次，未通过的**逐条打印**「代码主精灵 / 战报主精灵」明细，
方便换一套代码再来一次。绑定后自动更新 `attacker_formation_source`、`missing_fields`、
`calibration_ready` 与 `index.json`。


### 4.2.5 自动采集我方进攻阵型码（`2_2_10` / `16_5_0` + 战报反编）

三条来源，优先级从高到低（前一级拿不到才走下一级，**每一级都要过同一套逐格核验**）：

| 优先级 | 来源 | `attacker_formation_source` | 实证状态 |
| --- | --- | --- | --- |
| 1 | `--code` 显式指定 | `explicit` | — |
| 2 | 内存实采的我方阵型帧（`2_2_10` / `16_5_0`） | `live:<cmd>` | **无实机样本**，形状只从 SWF 常量池/字节码读出 |
| 3 | `.active_attack_code.json`（推荐页静默上报） | `active_code_verified` | 需要用户复制过一次 |
| 4 | 背包 `formation`（`roster_main --code`） | `roster_formation` | 需要带 `--code` 抓包 |
| 5 | **战报 + 背包反编** | `battle_report_reconstructed` | 22 场真实战报全部还原通过（16 场校准就绪） |

第 2 级的协议依据（只读解 SWF 的 ABC 常量池与字节码，见
`docs/research/2026-11-29-我方进攻阵型自动采集与真实PVP校准.md` §1）：

- `FormationClient.cmdLoadFormationInfos = "2_2_10"`（`PJXExtension` 扩展）→ 下行由
  `FormationService.onLoadFormationInfos` 交给 `FormationData.setFormationInfos(params)`，
  逐字段读 `fis`（阵型数组）/ `cfid` / `fl` / `plan` / `cpid` / `cbid` / `utp`；
- `FormationService.CmdGetDefend = "16_5_0"`（同族「取我方守阵」命令，形状未解出）；
- `2_2_10` / `16_5_0` 在 `capture/` 的 7 份 pcapng 与 `output/` 的 2573 份 json/pcap 里**出现 0 次**，
  所以每个条目的 `protocol_verified` 恒为 `false`、note 写「待实机抓包复验」。

> `16_6_0`（排位主信息）确实带一份 `dinfo.p.cf`，但那是**守阵**不是进攻阵型，不放进本表。

第 5 级的字段口径（14 场真实战报逐场核对）：

| 字段 | 来源 | 说明 |
| --- | --- | --- |
| `ps[].p` | 战报 `cts[].x/y`（`n = y*3 + x`） | 逐格站位 |
| `ps[].r` / `ps[].f` | `cts[].id` → `output/roster.json` 的 `instance_id` → `race_id` → 图鉴本体 | `r` 写本体、`f` 记皮肤（与官方导出一致） |
| `ps[].a` / `ar` | `cts[]` 里 `ics=true` 的契约/召唤精灵 + 官方召唤表唯一主人 | 战报不给归属，只能靠 `SummonConfig.POWER_COEFFS` 唯一确定 |
| `sc.h` | `players[0].hs` | 战报直接给 |
| `sc.p` / `sc.ts` / `a` | **战报不携带** | 一律留缺省并写进 `missing_fields`，绝不臆造 |

`i`（阵型 id）取 `players[0].fm`。`ias`/`ibs` 真（克隆、开战后登场）与 `icr` 真（猎手/替身）
**都不占阵型格**，反编时排除。

命令行：

```powershell
python tools/air_pvp_export.py reconstruct-attack-codes
python tools/air_pvp_export.py reconstruct-attack-codes --record bi_44640524400
# 只做 decode/encode 自检、不读官方资源（有契约精灵的场次会放弃反编）
python tools/air_pvp_export.py reconstruct-attack-codes --no-load-sources
```

反编自检四道，**全部通过才写码**：① `decode` 成功；② `encode` 往返逐字相同；
③ `to_game → game_encode → game_parse` 通过（游戏认这份代码）；
④ `build_slots` 反向试装配后与战报逐格一致（主精灵、契约/召唤、空位）。
若某个格子的**背包实例不在当前 `output/roster.json`**（背包快照比战报旧），该格没有实例
可装配，只记进 `verify.unverified_slots` 并在 warnings 写明「记为未核验」，不因此判失败——
格号与位置仍然严格比对；这类格子多数是背包里还没有的新皮肤（2026-11-29 实机 8 场里 1 格）。

图鉴与召唤表**默认自动离线加载**（`<cache_dir>` 里的本地 SWF，进程内单例只解析一次，不联网）；
`--no-load-sources` 才关掉（此时只做 decode/encode 自检，有契约精灵的场次会放弃反编）。

`live` 采集时第 2～5 级自动串联；`--no-reconstruct-code` 关掉第 5 级，`--no-active-code` 关掉第 3 级。
### 4.2.4 按对手昵称回查 `capture/*-rank-data.json`（`lookup-defender`）

```powershell
python tools/air_pvp_export.py lookup-defender --record bi_44640597674
python tools/air_pvp_export.py lookup-defender --name "NessAyy" --own-name JKjk1520
```

只做**回查与如实标注**：候选带 `capture:<文件名>`、采集时间（文件名里的 `YYYYMMDD-HHMMSS`）与
主精灵重叠度。`exact=True` 只表示「那一刻的快照与战报对手出战主精灵完全一致」，**不等于**「本场
就是这套守阵」（守阵可能已经换过），所以它只用于人工确认，不自动绑定。名字落在己方白名单里的
守阵一律不当对手。

### 4.3 用校准集做评估（`tools/pvp_calibration.py`）

```powershell
python tools/pvp_calibration.py validate --dir data\pvp_calibration
python tools/pvp_calibration.py list     --dir data\pvp_calibration
python tools/pvp_calibration.py eval     --dir data\pvp_calibration            # 只评估样本自带 sim_prediction
python tools/pvp_calibration.py eval     --dir data\pvp_calibration --run-sim  # 按样本阵容实时跑引擎（要官方资源）
python tools/pvp_calibration.py diagnose --dir data\pvp_calibration --out-json tmp\diag.json
```

闭环长这样：

```text
Air 奥奇传说（打一场）
   │  ①内存只读扫描 / 导出回放 / pcapng
   ▼
tools/air_pvp_export.py  ──►  data/pvp_benchmarks/battles/<record_key>/{record,battle-inspection,defender}.json
   │                                      │
   │  ②sync-calibration                    │ real_battle_path（顶层带 actions，直接可读）
   ▼                                      ▼
data/pvp_calibration/samples/<指纹>.json ──► tools/pvp_calibration.py eval / diagnose
   │
   └─ ③eval --run-sim：pvp_input 用 attacker_formation_code + defender{cf,records,defense_buff}
```

---

## 5. 隐私与边界（请务必读完）

### 5.1 隐私

- `battles/` 里是**别人的数据**：对手 uid、昵称、守阵养成、战报逐条行动都在里面。
  `.gitignore` 已经整份忽略；**不要**手动 `git add -f`。
- 只用于本机自己的账号分析；不要上传、不要公开、不要打包进任何分发物。
- 仓库既有口径（`aoqi_client/memlive.py` 模块说明、`tools/arena_rank/README.md` 末尾）：
  「采集结果含他人数据，只落本地，不入库」。

### 5.2 诚实的局限（都是实情，不是待办）

1. **战报里没有对手攻防面板**。守阵给的是养成编码（`cl[]` 的 `sgs/badge/astrolabe/shenjue/…`），
   真实面板要下游用官方公式算（`aoqi_sim.sources.panel_from_raw`）。本工具**不伪造面板**。
2. **战报里没有 scene**。只能按命令族推：`16_6_*` → rank、`16_24_*` → arena；
   经典 vs 传奇命令行族区分不了，所以 `16_24_*` 记 arena + `scene_confidence=medium` 并写明原因。
   纯回放文件（没有命令号）→ `scene=null`，请用 `--scene` 指定。
3. **战报里没有我方阵型码**。战报只给上阵精灵与格子，不给阵型 id / 加成 / 通灵技 / 元素技 / 契约关系。
   所以工具**只在两种情况下**给出阵型码：`--code`（显式，且必须能解码），或背包 JSON 的
   `formation.code` 与本场**逐格一致且英雄技一致**（等价于「本场就是这套阵型」）。
   否则 `attacker_formation_code=null`，并把上阵信息留在 `attacker_summary` 供人工补码。
4. **`16_6_25` / `16_24_H` / `16_6_12` / `16_6_29` 没有实机样本**。它们的常量是从客户端 SWF 的 ABC
   静态常量解出来的（`QCClient.cmdReviewBattleRecord`、`ArenaV3Client.cmdReviewChallengeRecord` 等），
   请求参数与响应结构**未实机验证**；本工具只是「多搜这几条命令，收到就按 or + fr 结构认」，
   并在 `source_info.protocol_verified=false` + 中文 note 里如实标注。
5. **`records` 的键落盘后必然变成字符串**（JSON 对象键只能是字符串）。
   `aoqi_sim.lineup.lineup_from_opponent` 用 `records.get(int(实例id))` 取记录，所以**从磁盘读回样本再
   `--run-sim`** 时这条链会退化（引擎侧会报「守阵记录不在消息里」）。这是 `aoqi_sim` 侧既有行为，
   本工具不修改它；内存里同步那条路径（`--sync-calibration` 当次）键仍是 int。
6. **PVE 战报直接跳过**（`pve=true`）：它不是 PVP 对局，混进校准集只会污染指标。
7. **不是「查询服务器历史战绩」**。服务器不提供「按 battleId 拉历史战报」的长期接口；
   本工具只能采「打的时候本机收到的战报」或「用户自己导出的回放」。

### 5.3 已知坑

- Air 面板导出的是**本机观测产物**，受「只能回放最近 N 场」的本地保留窗口限制；
  想要全都留下，就在打的时候开 `live` 或开着 `watch-dir`。
- 内存采集的捕获率不稳定（Ruffle 大堆、客户端缓存、旧帧残留）；要「一场不漏」，建议
  `live` + Air 面板导出双保险（两者用同一个 `record_key` 去重，先到先存、后来补空）。
- `--once` 不预热，所以内存里**已有的旧帧也会被当新帧**处理——那是调试 / 测试语义，不是正常采集语义。
