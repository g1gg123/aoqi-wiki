# 排行榜 / 守阵数据抓取原型（arena_rank）

2026-10-17 调研交付物：验证并实现「My 登录器**后台**自动点击排行榜 + pktmon 被动抓包 → 竞技场各战区前 50、排位赛前 100 的守阵数据」。
完整结论与证据见 `docs/research/2026-10-17-My登录器后台自动点击排行榜抓取守阵数据可行性调研.md`。

## 结论（已实测）

- My 登录器 = Qt6 外壳 + CEF 87 + PPAPI Flash（`pepflashplayer64.dll`），游戏画面在 `Chrome_WidgetWin_0` 子窗口（960×560）里。
- **后台点击可行**：向 CEF 子窗口 `PostMessage` `WM_MOUSEMOVE/WM_LBUTTONDOWN/WM_LBUTTONUP`，不需要窗口在前台、不需要移动真实鼠标；窗口被其它窗口完全遮挡时也有效（启动参数自带 `--disable-features=CalculateNativeWinOcclusion`，不做遮挡降频）。
- 已用后台点击完整走通：启动游戏 → 登录 → 每周竞技 → 竞技场/排位赛 → 排行榜 → 详细榜单 → 逐个「查看守阵」→ 返回大厅；两次试点（竞技场 top5、排位赛 top8）**0 次状态校验失败**。
- 游戏**上行加密、下行明文 AMF3**：不能构造请求，只能 UI 点击触发；下行用 pktmon 被动抓包即可。
- 每个玩家要真实点一次「查看守阵」（竞技场 `16_24_F`、排位赛 `16_6_2`），响应里带阵型 `cf` 与 7 只精灵完整养成记录 `cl`，正是守阵数据。
- 数据规模：竞技场 2 种模式 × 3 战区 × 前 50 + 排位赛前 100 = **400 名玩家**；约 907 次点击，预计 30~45 分钟（后台进行，可继续用电脑）。

## 前置条件

1. My 登录器已打开、**已登录游戏并停在「大厅（主页）」**；
2. 登录器窗口保持默认大小（游戏内容区 960×560）、不要移动/缩放/最小化（遮挡没关系）；
3. **抓包需要管理员权限**：用「以管理员身份运行」的 PowerShell 执行抓包相关命令；
4. 游戏端口当前是 8000（工具同时抓 8000/8001）；
5. **每次试点/全量前建议重启 My 登录器（全新客户端会话）**：客户端会缓存排行榜详情，
   本次会话里已经打开过「详细榜单」时可能不再向服务器请求 `16_24_O`，抓包就只有守阵没有榜单。
   此时工具会按点击顺序还原名次（`rank_source=click_plan`）并给警告，但榜单昵称/历史战力会缺；
   想看真实榜单就重启游戏后重跑。

## 快速开始

### 0. 环境检查

```powershell
python tools/arena_rank/rank_capture.py check
python tools/arena_rank/sweep_all.py --dry-run   # 看 7 个任务的点击计划与预计耗时
```

> **最省事的方式**：直接**双击**「`tools\arena_rank\pilot_run.cmd`」，UAC 弹窗点「是」——
> 脚本会自动请求管理员权限、在管理员窗口里运行，并把全部输出写到
> **`capture\pilot-log.txt`**（无论成功失败都会留下日志），结束后窗口不会立刻关闭。
> 全量同理：双击 `sweep_all_run.cmd`。所有数据都写在**工作树根目录的 `capture\`** 下：
>
> - 抓包：`capture\roster-日期-时间.pcapng`
> - 解析结果：`capture\roster-日期-时间-rank-data.json`（含榜单与守阵）
> - 原始消息（可选）：`capture\raw-messages\`
> - 运行日志：`capture\pilot-log.txt` / `capture\sweep-all-log.txt`
>
> 普通会话里试不了抓包（pktmon 要管理员）；如果想免管理员看看数据长什么样，
> 可以双击 `pilot_run_mem.cmd`（只读扫描游戏进程内存，见下节「免管理员备选」）。
>
> 试点或全量跑完、想补齐个别漏掉的名次：`python tools/arena_rank/fill_missing.py --data capture/ --dry-run`
> 先看缺口（不需要管理员、不写文件），再在管理员窗口里去掉 `--dry-run` 补漏（见第 4 步）。
>
> **看进度**：`pilot_run.cmd` / `sweep_all_run.cmd` 已设置 `PYTHONUNBUFFERED=1` + `PYTHONIOENCODING=utf-8`，
> 运行中日志会实时写入 `capture\pilot-log.txt` / `capture\sweep-all-log.txt`。
> **双击 `tools\arena_rank\watch_log.cmd`** 即可开一个实时日志窗口（默认看全量日志；也可以在命令行传
> `capture\pilot-log.txt` 看试点日志）。它显式用 `Get-Content -Encoding UTF8`，不会乱码——
> Windows PowerShell 5.1 的 `Get-Content` 默认按 ANSI 读 UTF-8 文件，**直接用会显示乱码**。
> （运行中的 cmd 窗口本身要等跑完才会回显整份日志。）

### 1. 先跑 5 人试点（管理员 PowerShell，验证抓包与字段）

```powershell
python tools/arena_rank/rank_capture.py auto --mode arena --field classic --zone 1 --top 5 `
    --out capture/ --parse --raw-dir capture/raw-messages
```

流程：开始抓包 → 提示确认游戏在「大厅」→ 回车 → 后台自动点击 5 名玩家 → 停止抓包 → 解析。
完成后看：

- `capture/roster-*-rank-data.json`：`arena.rank_lists`（排行榜）与 `arena.defends`（守阵）条数；
- `capture/raw-messages/`：原始下行消息（首次实抓用来核对字段名）。

> 这一步会打 5 次「查看守阵」，用来确认真实环境命令号与字段（客户端静态常量是 2026-10-10 版）。
> 如果 `commands` 里出现 `16_24_O` 与 `16_24_F`、`arena.defends` 有 5 条且 `pets` 长度 7，就说明完全打通。

### 2. 一键扫全部（管理员 PowerShell，约 30~45 分钟）

```powershell
python tools/arena_rank/sweep_all.py --out capture/
```

= 经典竞技场 3 战区前 50 + 传奇竞技场 3 战区前 50 + 排位赛前 100；
每个战区/榜单是**一次独立抓包**，各自输出 `capture/roster-*-rank-data.json`；
最后写 `capture/sweep-all-summary.json` 汇总。

也可以只扫其中一类：

```powershell
python tools/arena_rank/sweep_all.py --only classic
python tools/arena_rank/sweep_all.py --only paiwei --top-paiwei 100
```

任意时刻按 **ESC** 中止当前战区（抓包会在 finally 里正常收尾）。

### 3. 只抓包（手动操作游戏，验证协议用）

```powershell
python tools/arena_rank/rank_capture.py listen --out capture/ --parse
```

抓包开始后在游戏里手动点排行榜/查看守阵，回 PowerShell 回车结束并解析。

### 4. 补漏（只点缺的名次）

```powershell
# 先看缺口与点击计划：不抓包、不点击、不需要管理员，直接跑
python tools/arena_rank/fill_missing.py --data capture/ --dry-run

# 管理员 PowerShell 里真正补漏：抓包 + 后台只点缺的名次 + 解析 + 合并
python tools/arena_rank/fill_missing.py --data capture/
```

补漏会读 `capture/` 下所有 `*-rank-data.json` 与 `*-merged.json`（内存采集、试点、全量、上一次补漏的合并
结果都算），按 7 个任务（经典 3 战区、传奇 3 战区、排位赛）算出每个任务「已抓 N/top、缺哪些名次」，
只点缺的名次，写 `capture/fill-<时间>-<task>.json`，最后合并成 `capture/arena-merged.json`。
`--dry-run` 只打印缺口和「将执行多少次点击」，退出码 0，不会写任何文件。

也可以只补单个战区/榜单（与补漏同一个点击计划）：

```powershell
python tools/arena_rank/rank_capture.py auto --mode arena --field classic --zone 1 `
    --ranks 3,7,12 --out capture/ --parse
python tools/arena_rank/rank_capture.py auto --mode paiwei --ranks 5,9 --out capture/ --parse
```

## 三条流程与数据落盘（试点 → 全量 → 补漏 → 页面）

| 步骤 | 怎么做 | 产出（都在工作树 `capture/`） |
|---|---|---|
| 1. 试点 | 双击 `pilot_run.cmd`（或 `rank_capture.py auto --mode arena --field classic --zone 1 --top 5`） | `roster-<时间>.pcapng`、`roster-<时间>-rank-data.json`（带 `job` 与 `source: "pcap"`）、`pilot-log.txt` |
| 2. 全量 | 双击 `sweep_all_run.cmd`（或 `sweep_all.py --out capture/`） | 每个任务一份 `roster-<时间>-rank-data.json`（同样带 `job`/`source`）、`sweep-all-summary.json`、`sweep-all-log.txt` |
| 3. 补漏 | 先 `fill_missing.py --data capture/ --dry-run` 看缺口；管理员运行 `fill_missing.py --data capture/` | `fill-<时间>-<task>.json`、`arena-merged.json` |

- 试点/全量/补漏产出的 `*-rank-data.json` 都写 `job`（`{name, mode, field, zone, top}`）与 `source: "pcap"`，
  页面靠它们把文件归到「经典·战区1（希望）」等 7 个任务；没有 `job` 的旧内存采集数据按文件名猜
  （`classic|legend` + `zoneN`、`paiwei`），猜不出就只列文件并给警告；
- 合并文件（`mem_merge.py --out capture/mem-merged.json`、`fill_missing.py` 写的 `capture/arena-merged.json`）
  结构相同：`{"arena": {"classic-zone1": {field, zone, top, defends: {玩家名: 守阵}}}, "paiwei": {"paiwei": {top, defends}}}`；
  守阵按玩家名去重，同名优先保留「名次非空」「`rank_source == "rank_list"`」的一版，`top` 取各来源最大值；
- **页面读的就是这两类文件**：`python web_main.py` 后打开 `#/arena`（排行榜守阵），页面递归读
  `capture/` 下的 `*-rank-data.json` 与 `*-merged.json`，显示 7 个任务的覆盖率（抓到 N/top、缺哪些名次）
  与每个名次的守阵，并可一键载入试用模拟器敌方；补漏单 `fill-<时间>-<task>.json` 的内容已经并进
  `arena-merged.json`，页面从合并文件读（想单独核对就打开该 JSON 或先 `--dry-run`）。
- 后台点击/抓包都可能偶尔漏格子：跑完看覆盖报告，缺得少就 `fill_missing.py` 只补那几个名次。
- **采集批次与原始抓包都保留**：top5 试点、全量和补漏不会按时间互相顶掉，也不会自动删除旧 JSON、`.pcapng` 或 `.etl`。合并视图与补漏按各来源的完整度和名次信息取舍，`top` 取各来源最大值；需要清理旧文件时先人工备份并核对，不运行未经审定的自动清理脚本。

## 文件

| 文件 | 作用 |
|---|---|
| `ui.py` | 后台点击引擎（PostMessage）、截图、界面状态指纹校验、坐标常量 |
| `sweep.py` | 扫榜计划：竞技场单战区前 50 / 排位赛前 100（带状态校验与失败重试）；`plan_arena_ranks`/`plan_paiwei_ranks` 只点指定名次 |
| `sweep_all.py` | 一键跑 6 个战区 + 排位赛（每个战区独立抓包+解析，结果带 `job` 与 `source: "pcap"`） |
| `rank_capture.py` | 编排器：`check` / `listen` / `auto`（抓包+扫榜+解析，`--ranks` 只补指定名次）/ `sweep`（自定义宏） |
| `fill_missing.py` | 补漏：扫已有数据算每个任务缺口，只点缺的名次，写补漏单并合并成 `capture/arena-merged.json` |
| `capture.py` | pktmon 多端口（8000/8001）抓包与转 pcapng |
| `parse.py` | 从 pcapng 提取排行榜/守阵。排行榜按反汇编出的确切结构解析：竞技场 `16_24_O` 的 `p.z.ext10/ext11_50/ext51_100`（`\|` 分隔 10 字段），排位 `16_6_10` 的 `p.rl`（按页顺序累计名次）；守阵用 `cf/cl` 形状识别兜底 |
| `win32.py` | 窗口/鼠标/截图底层封装 |
| `macro.py` / `make_macro.py` / `calibrate.py` | 自定义点击序列、坐标校准（页面改版时用） |
| `calibrate_states.py` | 状态指纹校准：大厅按常驻图标挑多帧稳定色块，其他界面用截图与反例逐项核验（见「状态校验与容错」） |
| `rebuild_from_shots.py` | 用巡游截图批量重建指纹：`rank_capture.py auto --no-verify --shot-dir` 拍下的界面图 → 一次写回多个状态 |
| `probe_window.py` | 窗口结构探测、后台 hover/click 验证、截图差异对比 |
| `state_probes.json` | 各界面状态指纹（v2：点带块大小、按常驻区分组；由 `calibrate_states.py` 生成） |
| `README.md` | 本文件 |

## 界面与坐标（960×560，实测）

```
大厅：每周竞技 (40,237) → 展开菜单：竞技场 (93,212) / 排位赛 (215,208)
竞技场：经典页签 (57,29) / 传奇页签 (123,29) → 排行榜 (98,516)
       → 详细榜单 (303/536/767, 512)（3 个战区）
       → 第 1 名查看守阵 (207,500)；第 2~5 名 (600,215)/(841,215)/(600,416)/(841,416)
       → 守阵弹窗关闭 (764,60)；更多排名 (855,500)；更多排名页 3×3 格 (218/495/770, 131/275/419)
       → 翻页 ◀ (388,496) ▶ (498,496)，页码区域 (400,478)-(470,515)；详情关闭 (888,23)；排行榜关闭 (916,39)；离开 (912,42)
排位赛：查看排行榜 (810,280) → 传说榜 4 行/页，守按钮 (803, 145/222/298/375)
       → 守阵弹窗关闭 (901,47)；下一页 (553,507)，页码区域 (445,488)-(545,525)；传说榜关闭 (940,40)；排位面板关闭 (940,32)
通用：「查看他人信息」面板关闭 (930,25)
```

页面改版/换分辨率后，用 `calibrate.py` 重新记录坐标（F8 记录、F9 截图、ESC 结束）。

**大厅指纹**（判断「现在是否在大厅」）不用每周重标：`calibrate_states.py` 只在底部按钮栏、
左侧功能栏的常驻图标采样，每周更换的活动横幅和地图背景不算数；其他界面仍要按实际截图
逐项核验，大改版后再重标，见下面「状态校验与容错」。

## 数据说明

`*-rank-data.json`：

- `job`：`{name, mode, field, zone, top}`（补漏单另带 `task`、`ranks`），试点/全量/补漏都会写，页面按它归任务；
- `source`：`"pcap"`（pktmon 抓包）或 `"memory"`（内存采集）；
- `arena.rank_lists[]` / `qc.rank_lists[]`：每次排行榜响应一条（竞技场 `16_24_O`/`16_24_L`、排位 `16_6_10`）；
  - `entries[]`：`rank` 名次、`username` 玩家名、`raw` 原始字段；
  - **实抓 2026-10-18**：`16_24_O`/`16_24_L` 的 `username` 是数字 UID（如 218482499），
    玩家昵称在 `nick_name`（`nick_name_card` 末段同）；解析与页面合并都按昵称关联守阵名次；
  - `meta`：浅层标量字段（人工确认战区/场次用）。
- `arena.defends[]` / `qc.defends[]`：每个玩家一条守阵；
  - `context`：所属榜单序号；`rank`：按玩家名匹配出的名次；`rank_source`：`rank_list`（排行榜名字匹配）或 `click_plan`（点击顺序兜底）；
  - `mode`/`field`/`zone`：任务归属（补漏时补齐）；
  - `formation`：`ps` 阵型代码字段、`zdl` 战斗力等；
  - `pets[]`：7 只精灵的完整养成记录（星神 `sgs`、星轮 `astrolabe`、神觉 `shenjue`、元魂 `badge` 等）。
- `commands`：本次抓包出现的下行命令计数（核对协议用）。
- `incomplete`/`warnings`：抓包丢失、解码失败等。

## 状态校验与容错

每个点击后都会用界面指纹（`state_probes.json`）轮询确认界面切到预期状态：

- **只盯按钮图标**：大厅指纹点只取在左侧「每周竞技」图标和底部按钮栏
  （聊天/邮箱/联盟/排行/好友/地图/人物/精灵/战术/养成/农场）**每个图标中心 17×17 的小框**里。
  顶部活动横幅（每周换）和**地图场景背景**都不参与判定：
  - 2026-10-24 18:58 第一次失效：指纹点挑在顶部活动横幅上，换活动后大厅只命中 2/10；
  - 2026-10-24 22:02 第二次失效：重标时白名单是两大块，挑中了图标之间的草地、广场地面（底栏是半透明
    浮在场景上的）。人物从「天使圣地」走到「奥奇广场」后命中 0/14；清场逻辑又把大厅当成未知弹窗、
    去点右上角，结果打开了「圣冕秘阁」活动页。
  - 现在的大厅指纹：用一个地图场景校准、拿另一个场景检验能 12/12 命中，竞技场主页与「圣冕秘阁」页 0/12。
- **反例**：校准时可给别的界面截图当反例（`--negative-bmp`），在反例里颜色也对得上的点不要；
  `rebuild_from_shots.py` 自动把**其他界面的截图都当反例**。大厅以外的界面全画面取点，靠反例剔掉共有部分。
- **块平均色**：每个点带 `size`，判的是 `size×size` 块的平均色，按钮上的红点、角标、
  文字变化会被平均掉；`size=1` 时与旧的单像素算法完全一致。多帧校准不限块内对比（图标本身就是高对比），
  只看跨帧稳定 + 反例区分；单帧没法验证稳定，仍拒绝高对比块。
- **分区门槛**：点按分区分组，每组都要够票（当前 lobby：左侧 1/1、底部栏 4/11、总计 5/12）。
  这样竞技场这类子页面即使有底部栏、没有左侧栏，也不会被误判成大厅。
- **失败时说清楚**：超时会打印「指纹命中 x/y（需要 z）」和分区明细，一眼看出是界面没切过去
  还是指纹过期；确认就在大厅时用 `--assume-lobby` 继续（后面每一步仍做状态校验，点错会中止清场）。
- **重标**（大改版后，管理员 PowerShell，先把游戏停在目标界面）：

  ```
  python tools/arena_rank/calibrate_states.py lobby          # 抓 6 帧，自动挑点并原子写回
  python tools/arena_rank/calibrate_states.py arena --want 16
  python tools/arena_rank/calibrate_states.py lobby --dry-run           # 只看候选
  python tools/arena_rank/calibrate_states.py lobby --from-bmp x.bmp    # 用现成截图应急
  # 大厅建议给两个以上不同地图场景的截图，再给几张别的界面当反例：
  python tools/arena_rank/calibrate_states.py lobby --size 8 --from-bmp 场景A.bmp --from-bmp 场景B.bmp --negative-bmp 竞技场.bmp
  ```

  也可以双击 `calibrate_states_run.cmd`（会自提权、跑完停住），按提示输入状态名。

  状态名 ↔ 游戏界面：

  | 停在哪 | 状态名 |
  |---|---|
  | 大厅（主页） | `lobby` |
  | 竞技场主界面（经典/传奇页签） | `arena` |
  | 竞技场排行榜面板 | `arena_rank` |
  | 某战区的详细榜单 | `arena_detail` |
  | 守阵详情弹窗（点「查看守阵」后） | `arena_defend` |
  | 「更多排名」页 | `arena_more` |
  | 排位赛主面板 | `paiwei_main` |
  | 传说榜列表 | `paiwei_rank` |
  | 排位守阵弹窗 | `paiwei_defend` |
  | 误点玩家弹出的「查看他人信息」 | `player_info` |

  低权限进程取窗口像素会被 UIPI 拦（`PrintWindow` 返回 0），所以真机校准必须管理员。

- **界面大面积失效时（多个状态一起过期）：巡游拍照 + 批量重建**，不用一个个页面手动校准：

  ```
  # 1) 巡游：双击 tools\arena_rank\shot_states_run.cmd（管理员，游戏先停大厅）
  #    它会走一遍竞技场 top5 + 排位赛 top5，每到一个界面拍 2 张到 tmp\arena-shots
  #    （--no-verify 只跳过每步状态校验；入口大厅检查仍在，需明确加 --assume-lobby 才绕过）
  # 2) 批量重建（普通权限即可）：
  python tools/arena_rank/rebuild_from_shots.py tmp\arena-shots --dry-run
  python tools/arena_rank/rebuild_from_shots.py tmp\arena-shots
  # 3) 回大厅跑一次「5 人试点」验证
  ```

  巡游是「点完固定等 1.8 秒就拍」，界面第一次加载慢时拍到的还是上一个界面，**文件名上的状态不可全信**
  （2026-10-24 实测近一半排位截图拍错）。所以 `rebuild_from_shots.py` 会：先用现有指纹认每张图，
  被别的界面唯一认出就改归、本界面指纹认得出同组其他图却不认这张就丢弃；现有指纹仍认得出全部截图的
  界面不重建（`--force` 强制）；至少要 2 次不同时间拍到同一界面才重建（同一次的两帧会互相「印证」错图）。
  文件名里的 6 位时间戳（`arena-1-230145.bmp`）会自动去掉。

  `unknown-NN-<状态>.bmp` 是**校验失败步骤**拍的（可能还停在上一页），不参与自动重建；
  人工看过后可用 `calibrate_states.py <状态> --from-bmp <那张图> --force` 单独处理。
- 「查看守阵」没反应时自动重试：在按钮内换 6 个偏移点（中心 → 右上 → 上 → 右 → 左 …）。
  实测玩家称号/名片横幅会盖住按钮中部，**按钮右上角通常露在外面**，所以偏移组合重点覆盖右上；
- 「关闭 / 离开」类按钮重试**不换坐标**（避免点到「离开」「大师攻略」等别的按钮），而是先多等面板动画、再原位重点；
- **翻页单独校验**：抓「页码区域」像素签名，点下一页后若页码没变会自动换点重试（曾发现分页按钮坐标偏 10~20px 导致静默翻页失败、一直停在第一页）；
- **异常面板自动关闭**：误点玩家名片弹出「查看他人信息」面板时，自动点它的关闭按钮（930,25）再继续；
- **最小化检测**：窗口被最小化时游戏不响应点击，工具会暂停等待；5 秒未恢复会用「非激活方式」恢复窗口（不抢前台），继续跑；
- 起始状态不是大厅会直接拒绝运行；窗口尺寸不是 960×560 也会拒绝（坐标会偏）；
- ESC 随时中止，抓包在 finally 中停止，不会留下 pktmon 会话。

实测（2026-10-17，960×560）：

| 流程 | 点击次数 | 状态校验失败 |
|---|---|---|
| 竞技场 top5（经典·战区1） | 18 | 0 |
| 竞技场 top14（含更多排名 1 页 ×9 格） | 37 | 0 |
| 竞技场 top23（含 1 次翻页） | 56 | 0 |
| 竞技场 top50（经典·战区3，含 4 次翻页） | 113 | 1（49/50，被名片完全挡住的格子） |
| 排位赛 top8（含 1 次翻页） | 22 | 0 |
| 排位赛 top100（含 24 次翻页） | 229 | **0（100/100，仅 1 次重试，5 分 22 秒）** |

横幅完全盖住按钮的个别格子（约 1~2 个/战区）可能 6 个偏移点都点不到，此时该条守阵会缺失；
抓包解析的 `coverage_summary` 会显示「榜单 N 人 / 抓到守阵 K 条」，缺的格子可以手动点一次或重跑该战区补齐。

## 现成工具调研（为什么没有直接拿来用）

- **SWFAutomation**（[github.com/schellingb/SWFAutomation](https://github.com/schellingb/SWFAutomation)）：最相关的现成项目，用「Flash 内容调试版 + `mm.cfg` PreloadSwf」在 Flash 内部提供 `inj_click(path)` 等接口，**天然后台、不依赖坐标**。但要求把登录器自带的 PPAPI Flash 换成调试版、且外部驱动需要 JS 通道（CEF 没开远程调试，无法注入），属于「修改登录器 DLL」的高风险路线，本次未采用（详见调研报告第 10 节）。
- 通用后台点击工具：**按键精灵 / 大漠插件**（商业，DLL 式后台鼠标）、**AutoHotkey/AutoIt 的 ControlClick**（走控件消息，对 CEF/Flash 无效）、**pyautogui**（只能前台、会动真实鼠标）。
- CEF/Chromium 官方自动化走 **CDP 远程调试**（Puppeteer/Playwright），但 My 登录器**没有**开启远程调试端口（实测 9222~9230 全部关闭，命令行也没有 `--remote-debugging-port`），无法直接用。
- 结论：没有「不改登录器就能直接用」的成品；本工具用纯 Python（无第三方依赖、无 DLL 注入）实现，与 大漠/按键精灵 的后台点击原理相同，并额外做了界面状态校验。

## 免管理员备选：只读扫描游戏进程内存（实验性）

pktmon 要管理员，而游戏进程与当前用户是同一用户、同一完整性级别（Medium），
可以用 `OpenProcess(PROCESS_VM_READ)` **只读**读取游戏进程内存。下行帧是「4 字节大端长度 +
1 字节标志 + AMF3」明文，会在网络服务/浏览器/Flash 插件进程的堆里保留一段时间；内存里还能
看到功能面板打印的 XML 形式消息（`<object><property id="_cmd">…`）和 JS 字面量形式的消息。

`mem_capture.py` / `mem_sweep.py` 就是基于这个原理的免管理员采集：

```powershell
python tools/arena_rank/mem_sweep.py --mode arena --field classic --zone 1 --top 5
```

**当前状态（2026-10-17 实验）**：链路能跑通（试点抓到过完整守阵：玩家名/uid/阵型/7~8 只精灵），
但捕获率不稳定（同一批点击有时 5/5、有时 4/5，排位 8 人有时 8/8、有时 4/8），
原因是响应帧在内存里存活时间短、且会在多个进程的多份副本之间搬移。
**所以正式采集仍以 pktmon 抓包为准**（管理员运行 `pilot_run.cmd` / `sweep_all_run.cmd`）；
内存方案作为「拿不到管理员权限时」的备选，继续改进中。

**纯后台说明**：点击全部通过 PostMessage 投递，不抢前台、不弹窗。若游戏窗口在后台（被其它窗口挡住、
没有焦点），CEF 会忽略鼠标消息；`ui.Clicker` 会先补一条 `WM_ACTIVATE(WA_ACTIVE)+WM_SETFOCUS`
（只发消息、不改变系统前台窗口），实测后台点击立即恢复正常。**不需要也不能**把游戏窗口弹到前台。

**实测结论（2026-10-17 深夜）**：深扫在全新会话里排位赛前 12 名能 12/12 全中；竞技场则大约只能稳定拿到
前 14 名，之后大量丢（判断是服务端对连续「查看守阵」有节流/风控，响应帧在内存里活得太短）。
要完整拿 6 战区前 50 + 排位前 100，请用 pktmon 管理员抓包（`pilot_run.cmd` / `sweep_all_run.cmd`）；
内存方案作为应急备选，多轮合并 + 按名次补漏能凑出部分数据（`capture/mem-merged.json`）。

**重要**：深扫模式前请**重启游戏**（全新内存会话）。长期运行的内存里旧帧会干扰新响应识别，
重启后深扫实测两个战区各 5/5 全中，并抓到本战区排行榜（玩家名→名次全部对上）。

**深扫模式（可靠模式，推荐）**：普通模式为了速度只扫部分区域，实测守卫帧经常落在没扫到的大区域里、
单次只能抓到约 20~30%。`--deep` 会在每个「有数据返回」的步骤后，把所有进程（含 Flash 插件）的
**全部分配区域**同步扫一遍，实测竞技场前 5 名 5/5 且名次全部正确。代价是每步约 5~8 秒：

```powershell
python tools/arena_rank/mem_sweep.py --mode arena --field classic --zone 1 --top 50 --deep --out capture/deep
# 或者双击 mem_all.cmd（7 个任务，深扫模式，约 1.5 小时）
```

**免管理员补漏**（先合并统计缺哪些名次，再只点这些名次，反复几次直到覆盖完整）：

```powershell
# 1) 合并多轮/多次采集结果，列出每个战区缺的名次
python tools/arena_rank/mem_merge.py --dir capture --out capture/mem-merged.json

# 2) 只补某个战区的指定名次（例：经典战区1 缺 3、7、12 名）
python tools/arena_rank/mem_sweep.py --mode arena --field classic --zone 1 --ranks 3,7,12 --out capture/pass3 --fast

# 排位赛同理
python tools/arena_rank/mem_sweep.py --mode paiwei --ranks 5,9,13 --out capture/pass3 --fast
```

**免管理员全量/合并**：

```powershell
# 一键跑 7 个任务（约 1 小时，不需要管理员；双击 tools\arena_rank\mem_all.cmd 也可以）
python tools/arena_rank/mem_sweep.py --mode arena --field classic --zone 1 --top 50 --out capture/ --fast
...

# 多次采集结果按玩家名合并，并列出每个战区还缺哪些名次
python tools/arena_rank/mem_merge.py --dir capture/ --out capture/mem-merged.json
```

## 常见问题：游戏热更新后界面坐标变了（2026-10-17 晚）

20:00 左右游戏热更新了「经典竞技场排行榜」界面（S2 赛季新 UI），部分按钮位置变化，例如：
详细榜单页的战区「详细榜单」按钮、右下的「更多排名」、面板右上角的 X 都挪了位置；
旧坐标点过去会没反应或点开「查看他人信息」。排查时用截图逐页量坐标（`tmp/arena-survey/detect_buttons.py`
可在截图里自动找蓝色按钮中心）。自动化脚本已把这些位置集中成常量，更新坐标后要同步改 `ui.py`。

## 常见问题：2026-10-18 实机试点发现的问题（已修复）

第一次真机试点（`pilot_run.cmd`，竞技场经典战区 1 前 5）的结果：**5/5 条守阵全部抓到**，
`16_24_F` 链路完全打通；但收了 3 条状态校验失败，原因与修复：

1. **关闭「详细榜单」/「排行榜」、离开竞技场的坐标是旧值**（`879,69` 打在 X 按钮下方，
   窗口 960×560 下实测关闭无效，导致最后 3 步失败、卡在详细榜单页）。已实机校准：
   `ARENA_DETAIL_CLOSE=(872,30)`、`ARENA_RANK_CLOSE=(915,39)`、`ARENA_LEAVE=(912,42)`；
   同步改了 `sweep.STATE_CLOSE_BUTTONS`，并给关闭类按钮的重试次数从 10 降到 5（失败更快收尾）。
   校准后「只点击不抓包」端到端 18/18 步、0 次失败、正常回到大厅。
2. **排行榜响应缺失**（`16_24_A` 到了，但没有 `16_24_O`）：客户端缓存，本次会话早前打开过
   详细榜单就不再请求。已加兜底：没有榜单响应时按**点击顺序**还原名次（`rank_source=click_plan`）
   并合成 `synthetic` 榜单，避免试点数据完全不可用；要真实榜单请**重启游戏后重跑**。
3. **日志看不到进度**：Python 输出重定向到文件时是块缓冲。已在两个 `.cmd` 里加
   `PYTHONUNBUFFERED=1` + `PYTHONIOENCODING=utf-8`；用 `tools\arena_rank\watch_log.cmd`
   （或 `Get-Content -Encoding UTF8`）看实时日志。
4. **中止后可能停在奇怪页面**（点击链跑偏误进精英关卡等）：`sweep.run_plan` 现在**连续 3 步**
   状态校验失败会自动中止（不会继续乱点），ESC 中止同理；两种情况下都会调用
   `sweep.recover_after_abort` 尽力清场回大厅。`sweep_all` 每个任务有失败时也会清场，
   避免下一个任务从半途开始。需要关闭该行为时传 `run_plan(..., max_consecutive_failures=0,
   recover_on_abort=False)`。
5. **PowerShell 5.1 看日志乱码**：日志是 UTF-8，Windows PowerShell 5.1 的 `Get-Content`
   默认按 ANSI 解码，直接 `Get-Content capture\sweep-all-log.txt` 会全是乱码（PowerShell 7 不会）。
   用 `watch_log.cmd`，或写 `Get-Content -Encoding UTF8`。
6. **全量发现游戏客户端 bug：「更多排名」翻页后按钮打开错人**（2026-10-18）：
   竞技场「更多排名」第 2~5 页的卡片显示的是 15~50 名，但点「查看守阵」打开的永远是第 1 页
   同位置的玩家（第 6~14 名重复出现；点玩家头像则能正确打开当前页玩家）。所以竞技场目前每战区
   只能稳定抓到**前 14 名**（详细榜单 1~5 + 更多排名第 1 页 6~14）；排位赛翻页正常（100/100）。
   已加防护：解析时对重复玩家去重并警告；全量跑完第一个出现该现象的战区后，会**自动跳过后续
   竞技场任务**（排位赛继续跑），避免再浪费 20 分钟重复点击。等游戏修复后重跑竞技场即可。
   补漏同理：`fill_missing.py` 会自动跳过竞技场第 15 名以后的缺口并提示，只补 ≤14 的
   （例如传奇战区 1 缺第 4 名仍可补）。

## 常见问题：被踢下线 / 重新登录

如果游戏弹出「一股神秘的力量将你带出了奥奇世界」，通常是被顶号或会话失效。实测本机常见原因是
**残留的第二个登录器进程**（之前崩溃后没退干净、没有窗口但还占着同一个账号会话），会跟当前登录器互相顶号。
处理办法：

1. 任务管理器里结束所有「My奥奇传说Pro」进程（注意别的程序别误杀）；
2. 重新打开登录器 → 点 START → 登录页已记住多多号/密码 → 点「奥奇账号登录」→「快速开始游戏」；
3. 若出现「时间静止了…」提示页，点其中的「进入奥奇传说」按钮（内容坐标约 440,318）即可进大厅；
4. 确认到大厅后再跑 `pilot_run.cmd` / `sweep_all_run.cmd`。

## 已知限制

- 抓包必须管理员权限；普通会话只能跑点击/状态检查（`fill_missing.py --dry-run` 也不需要管理员）。
- `fill_missing.py` 按 **7 个固定任务**算缺口：从来没采过的任务也算「缺 50/100 条」，管理员运行时会把它
  也当成补漏目标跑一次（相当于补一次全量）。只想补已有数据的个别名次时，用
  `rank_capture.py auto --ranks 3,7,12` 直接指定战区与名次。
- 每个玩家要真实点一次「查看守阵」+ 关闭，共约 2 次点击/人。
- 页面加载慢、弹窗、网络重连会让个别点击落空；状态校验会重试并记录，最终用 `coverage_summary` 核对补齐。
- 长时间后台跑：如遇游戏掉线重登，工具会因「起始不在大厅」拒绝启动；重登后再跑即可（每个战区独立，不会互相污染）。
- **排行榜响应可能被客户端缓存吞掉**：本次会话里打开过详细榜单时，抓包可能只有守阵没有
  `16_24_O`/`16_6_10`（名次按点击顺序还原、`rank_source=click_plan`）。要真实榜单请重启游戏
  （全新客户端会话）后再跑；判断方法：`rank-data.json` 的 `commands` 里有没有 `16_24_O`/`16_6_10`。
- 界面坐标仍可能随热更新变化；关闭类坐标以 `ui.py` 的 2026-10-18 校准值为准，改版后用
  `calibrate.py`/截图重新校准。**大厅指纹**只用常驻图标，其他界面仍需按实际截图核对；
  大改版后用 `calibrate_states.py <状态名>` 重标（见「状态校验与容错」）。
- 全量比试点多两段流程（2026-10-18 已实机验证）：竞技场「更多排名」翻页与排位赛整条链路。
  **排位赛正常**（100/100、0 校验失败）；**竞技场「更多排名」有游戏客户端 bug**：第 2~5 页点
  「查看守阵」永远打开第 1 页同位置玩家（第 6~14 名重复），所以每战区只能稳定拿到前 14 名。
  工具会自动去重并在第一个战区发现该现象后跳过后续竞技场任务；等游戏修复后重跑竞技场即可。
- 只在本机操作自己的账号；不修改游戏内存、不伪造请求，全部是真实 UI 点击 + 被动抓包。
