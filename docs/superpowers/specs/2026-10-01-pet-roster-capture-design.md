# 精灵养成数据抓包解析与阵型代码解读 设计文档（第一期）

日期：2026-10-01

## 1. 目标

1. 通过被动抓包读取**使用者本人账号**背包精灵的养成后最终属性（生命、速度、超四维、六项特殊属性、战斗力等），导出 JSON + Excel。
2. 解读 My奥奇传说Pro 百变阵「导出」得到的阵型代码，列出每格站位、关联关系（召唤 / 神使 / 契约），并与背包精灵对应，带出属性。

使用者已知悉：本工具抓取游戏通信、解析客户端资源，可能违反百田用户协议，由使用者自行承担。工具只被动读取下行数据，不发送、不修改任何游戏数据。

**第二期（不在本文范围）**：解码星神、天迹星轮、源兽神觉、元魂的名称与等级，并复刻元魂计算以得到强化之力、抵抗之力。

## 2. 已确认的需求决策

| 决策点 | 结论 |
|---|---|
| 数据来源 | 程序自己调用 pktmon 抓包；另提供 `--pcap` 读取已有抓包文件 |
| 阵型来源 | 只用使用者给的阵型代码（`--code`），不导出服务器保存的阵型方案 |
| 输出 | `output/roster.json` + `output/roster.xlsx` |
| 属性范围 | 只要最终值，不要按来源拆分的值；第一期不含强化之力、抵抗之力 |
| 养成信息 | 星神、天迹星轮、源兽神觉、元魂在第一期输出原始编码 |

## 3. 已验证的数据事实（2026-10-01，基于 `capture/pets.pcapng`）

### 3.1 通信

1. 游戏长连接是 TCP，服务器端口为 `8000`，服务器 IP 不固定（实测有 `111.231.140.19` 和 `111.231.140.105`）。
2. 下行流开头是以 `\0` 结尾的 `<cross-domain-policy>…` 文本，之后是一连串帧：`4 字节大端长度 N` + `N 字节`，这 N 个字节的第 1 个字节是标志，其余是消息体。
   - 标志 `1`：消息体是 AMF3 编码的一个对象，其中 `_cmd` 字段是命令号；
   - 标志 `0`：其它二进制格式（以 `N3`、`NG` 开头），本工具不解析，直接跳过。
3. 上行是加密的，本工具不解析上行。
4. pktmon 会在多个网络组件上重复记录同一个包，所以重组时要按 TCP 序号去重。

### 3.2 精灵数据：`_cmd == "2_1_10"`

只在登录时下发一次。其中 `pl` 是背包精灵列表（实测 84 条）。各字段如下：

| 字段 | 含义 | 实测（雍华绮羽·女帝） |
|---|---|---|
| `id` | 精灵实例 ID | 2102 |
| `n` | 名字 | 雍华绮羽·女帝 |
| `r` | raceId（皮肤形态的 raceId） | 6982 |
| `lv` | 等级 | 120 |
| `zdl` / `xzdl` | 战斗力 / 极限战斗力 | 罪犯克星·王者：31050 / 29700 |
| `fp` | 12 项最终属性，以 `#` 分隔，顺序同客户端 `PetBattlePropertyType`：生命、物攻、物防、魔攻、魔防、超攻、超防、速度、超物攻、超物防、超魔攻、超魔防 | `4461586#5040#0#6264#0#7559#0#1490#170856#480715#938921#543486` |
| `fep` | 6 项特殊属性（小数）：暴击、防暴、命中、闪避、破击、格挡 | `0.97#2.18#2.34#0.40#0.38#1.58` |
| `chp` | 当前生命 | 4461586.0 |
| `sgs` / `astrolabe` / `shenjue` / `badge` | 星神 / 天迹星轮 / 源兽神觉 / 元魂（原始编码） | `66:8:66#…` / `0:1\|1:1#357:1:1\|…` / `1042#1#12\|8:7` / `615:7#403:1\|616:7#404:1` |
| `pcs` | 当前皮肤相关编号 | 806982 |

客户端类 `mmo.interfaces.pet.data:PetBuild` 解析的正是这些字段。强化之力、抵抗之力不在下发数据中，是客户端根据各养成模块算出来的（第二期处理）。

### 3.2.1 精灵仓库：`2_1_S` 与 `2_1_R`

精灵仓库打开时会下发 `_cmd == "2_1_S"`，结构为 `{"es": [...], "ns": [...], "rb": [], "spid": []}`。`es` 是精英仓库列表，`ns` 是普通仓库列表；每项只有 `id`（实例 ID）、`n`（名字）、`ri`（raceId）、`lv`（等级）、`customName`、`pr`、`fr`、`gd`、`lss`、`cps`、`srpi`、`sdpi` 等简要字段，没有 `fp` 等面板字段，不能当作精灵完整记录。

在仓库中点开一只精灵时会下发 `_cmd == "2_1_R"`，结构为 `{"r": 1, "p": {...}}`。`p` 与 `2_1_10` 的 `pl[]` 使用相同的完整字段（包括 `id`、`n`、`r`、`lv`、`fp`、`fep`、`sgs`、`astrolabe`、`shenjue`、`badge` 等），可以直接按 `PetBriefInfo.parseInfo`、`parse_pet` 和养成解码路径处理。若没有登录抓包，文件可以只有 `2_1_R` 和 `2_1_S`。

来源与顺序按消息位置（流序号、帧结束偏移）处理：`2_1_10` 只取最后一条；同一实例 ID 的多条 `2_1_R` 取最后一条。先按背包 `pl` 的原顺序输出；同 ID 的详情若晚于背包消息，则用仓库详情覆盖并标记来源为「仓库」，若早于背包则仍采用背包记录。之后按实例 ID 第一次出现在 `2_1_R` 的顺序，追加不在背包中的仓库详情。`2_1_S` 不产生完整精灵记录；只有仓库列表、没有背包或有效详情时仍视为没有抓到精灵数据。

待点开清单只从 `2_1_S` 生成：按精英列表、普通列表的顺序检查条目，把其 `ri` 映射到图鉴本体 raceId，再看本体名是否以 `[灵初]` 开头；符合且实例 ID 尚未出现在合并后的 roster 中的条目列入 `warehouse_pending`。列表项只是提示用户下次抓包时逐只点开，不参与属性与养成计算。

客户端出处：`petwarehouse` 模块 `PetWarehouseClient` 的 `CMD_VIEW_PET_LIST = 2_1_Q`、`CMD_VIEW_ALL_LIST = 2_1_S`、`CMD_SET_PET_ELITE = 2_1_O`、`CMD_SET_PET_RELEASE = 2_1_P`；`petdataservice` 的 `PetClient.cmdViewSinglePet = 2_1_R`，请求参数为 `{pi: 实例ID}`，响应 `params.p` 由 `PetBriefInfo.parseInfo` 解析，与背包使用同一个类。

### 3.3 皮肤与本体

图鉴（`PetDictionaryDataItem`）中皮肤条目的 `groupRaceId` 指向本体，本体的 `groupRaceId` 为 0。例如 6499 罪犯克星·王者 → 6496 [灵初]追梦引航·王者。实测背包 84 只精灵分别对应 84 个不同的本体。

### 3.4 阵型代码

格式：`AQ` + Base64(文本) + `LEGEND`。解码后是紧凑文本，语法如下：

```
值   := 整数 | 对象 | 数组
对象 := '{' (键 值)* '}'      键 := [a-z]+
数组 := '[' 值* ']'
整数 := '-'? [0-9]+
```

键的顺序不固定，例如 `{p3ar2r7078a{…}}` 和 `{p6r6506ar1a{…}}` 两种写法都出现过。实测两串代码如下：

```
{v0ps[{p0r7403}{p2r6496}{p3r7580ar2a{p3r7573}}{p4r6501}{p5r6471}{p6r6506ar1a{p8r6486}}]
   sc{h{i306486}p{i806477}ts{s[{s[{p4i0}]i506496}]}}a1i17}
{v0sc{h{i306486}p{i806477}ts{s[{s[]i506496}]}}ps[{p0ar2r6764a{p0r7346}}{p2r6496}
   {p3ar2r7078a{p3r6862}}{p4ar2r7580a{p4r7573}}{p5r6471}{p6r6506a{p8r6486}}]a1i17}
```

| 键 | 含义 |
|---|---|
| `ps` | 站位数组 |
| `p` | 格子编号 0–8，与服务器阵型数据 `ps` 的下标一致 |
| `r` | 本体 raceId |
| `a` | 关联精灵（`{p, r}`） |
| `ar` | 关联类型：缺省 = 契约，`1` = 召唤（本格是召唤师，关联精灵在别的格子），`2` = 神使（关联精灵与本格同格） |
| `sc`、顶层 `a`、`i`、`v` | 第一期不解读。已知顶层 `i17` 对应百变阵（服务器 `plan17`），`a1` 对应服务器的 `addpi`，`sc.h.i`、`sc.p.i` 分别对应服务器的 `hs`、`pcs` |

**界面位置**：游戏阵型界面中，第 r 行第 c 列（从 0 开始，左上角为 0,0）对应的格子编号为 `(2-c)*3 + r`。已用服务器第 23 套阵和截图核对过，例如左上角「合成秘药·炼金」是 6 号格。

## 4. 架构

```
aoqi-wiki/
├── roster_main.py               # 命令行入口
└── aoqi_client/
    ├── capture.py               # pktmon 控制
    ├── pcap.py                  # pcapng 读取 + TCP 流重组
    ├── amf3.py                  # AMF3 解码
    ├── gamemsg.py               # 切帧 + 解码 + 精灵记录
    ├── formation_code.py        # 阵型代码解码与匹配
    └── roster_export.py         # JSON / xlsx
```

数据流：

1. `capture`（或 `--pcap`）得到 pcapng；
2. `pcap` 取出源端口为 8000 的下行流；
3. `gamemsg` 切帧、解码，通过 `find_pet_records` 合并最后一条 `2_1_10` 与仓库 `2_1_R` 完整记录，并保留可选的 `2_1_S` 仓库列表；
4. 用现有的 `resources` + `extract` 下载并解析图鉴，得到 raceId → 名字、品质、本体 raceId；
5. 如果传了 `--code`，由 `formation_code` 解码并匹配；
6. `roster_export` 输出 JSON 和 Excel。

对现有代码只有一处改动：给 `resources.fetch_all` 加一个可选参数 `keys`，只下载需要的资源。本工具只需要 `interfaces`、`petdictionarydata`、`petdictionarydataupdate` 这三个，不需要 `battleconfig`。不传 `keys` 时行为不变。

### 4.1 capture.py

- `is_admin() -> bool`：调用 `ctypes.windll.shell32.IsUserAnAdmin()`；非 Windows 平台返回 False。
- `run_capture(out_dir, wait, runner=subprocess.run, log=print) -> str`：返回 pcapng 路径。步骤：
  1. `pktmon filter remove`
  2. `pktmon filter add AOQI -p 8000`
  3. `pktmon start --capture --pkt-size 0 -f <out_dir>/roster-<时间戳>.etl`
  4. 调用 `wait()`：默认实现是打印「请现在重新登录游戏，进入游戏后按回车」，然后 `input()`
  5. `pktmon stop`（放在 `finally` 里，出错或 Ctrl+C 时也一定执行）
  6. `pktmon etl2pcap <etl> -o <同名.pcapng>`
  - 任一命令返回码不为 0 时抛 `CaptureError`，信息里带命令和输出；找不到 pktmon（`FileNotFoundError`）时抛 `CaptureError("找不到 pktmon，需要 Windows 10 1809 及以上版本")`。

### 4.2 pcap.py

- `iter_packets(data) -> Iterator[(linktype, 时间戳秒, bytes)]`：解析 pcapng 的 IDB（类型 1，读取 linktype 和 if_tsresol，缺省为微秒）和 EPB（类型 6）。其他块跳过。文件头不是 SHB（`0x0A0D0D0A`）时抛 `PcapError`。
- `tcp_streams(data) -> Dict[(src, sport, dst, dport), Stream]`：
  - 支持 linktype 1（以太网，含 802.1Q）和 101（裸 IP），只处理 IPv4/TCP；
  - 以第一个出现的序号为起点，按相对序号把载荷写入缓冲区，相同序号只算一次；
  - `Stream.data: bytes`；`Stream.gaps: List[(start, end)]` 记录没有数据覆盖的区间（已用 0 填充）；`Stream.first_ts` 为首包时间戳。
- `server_streams(data, port=8000) -> List[Stream]`：源端口等于 `port` 的流，按首包出现顺序排列。

### 4.3 amf3.py

`decode(data: bytes, offset=0) -> (value, end_offset)`，支持以下标记：undefined、null、false、true、integer（29 位有符号）、double、string、xml-doc、date、array（关联部分 + 密集部分）、object（sealed + dynamic，traits 引用）、xml、bytearray，以及字符串、对象、traits 三张引用表。

- 数组没有关联部分时返回 list，有时返回 `{"_assoc": {...}, "_list": [...]}`；
- externalizable 对象和未知标记都抛 `Amf3Error`，信息里带偏移位置。

### 4.4 gamemsg.py

- `iter_frames(stream_bytes) -> Iterator[(起始偏移, flag, body)]`：
  - 开头是 `<` 时先跳到第一个 `\0` 之后；
  - 遇到长度为 0、或长度超出剩余数据时停止。
- `decode_messages(stream) -> ([(起始偏移, 结束偏移, 消息)], warnings)`：只解码标志为 1 的帧。单帧解码失败时跳过，并记一条 warning（含帧序号）；但如果失败帧的字节里含有 `2_1_10` 或 `2_1_R`，直接抛 `MessageError`。
- `find_pet_records(streams) -> (records, warehouse, warnings)`：在所有流中取最后一条 `2_1_10` 的 `pl`、按实例 ID 取 `2_1_R` 的最后详情，并可返回最后一条 `2_1_S` 的精英与普通仓库列表。背包内记录按 `pl` 顺序；同 ID 的仓库详情晚于背包消息时覆盖背包记录，否则保留背包记录；不在背包的详情按首次出现顺序追加。缺少完整背包和详情时抛「没有抓到精灵数据」；相关消息之后有受损流，或采用消息之前存在缺口时抛「抓包不完整」。
- `parse_pet(raw) -> (dict, warnings)`，字段如下：

| 输出字段 | 来源 |
|---|---|
| `instance_id`、`name`、`race_id`、`level` | `id`、`n`、`r`、`lv` |
| `power`、`power_max` | `zdl`、`xzdl` |
| `hp`、`speed`、`super_phy_atk`、`super_phy_def`、`super_mag_atk`、`super_mag_def` | `fp` 第 0、7、8、9、10、11 项 |
| `fp_all` | `fp` 全部 12 项，以 `{中文名: 值}` 形式给出 |
| `crit`、`anti_crit`、`hit`、`evade`、`strike`、`block` | `fep` 的 6 项，保留小数 |
| `stargod`、`astrolabe`、`shenjue`、`badge` | `sgs`、`astrolabe`、`shenjue`、`badge` 原样 |
| `raw` | 服务器原始记录 |

  缺少 `fp` 或 `fep`、或项数不对时，相应字段记为 None，并记一条 warning。

### 4.5 formation_code.py

- `decode(code) -> dict`：
  - 去掉首尾空白；
  - 检查前缀 `AQ`、后缀 `LEGEND`，Base64 解码时允许缺少 `=` 补位；
  - 按 3.4 的语法解析。
  - 出错时抛 `FormationCodeError`，信息里带出错的字符位置，例如「第 37 个字符处应为数字，实际是 'x'」。
- `slot_of(row, col) -> int` / `ui_pos(slot) -> (row, col)`：按 3.4 的公式换算。
- `build_slots(decoded, pets_by_base, dict_info) -> (slots, warnings)`：
  - 先建 9 个空格子；
  - 第一轮：对 `ps` 中每个元素，在 `p` 号格放入主精灵 `r`；
  - 第二轮：再逐个处理带 `a` 的元素（这样关联精灵不受它在 `ps` 中先后顺序的影响）。有 `a` 时，按 `ar` 确定关联类型（缺省 = 契约、1 = 召唤、2 = 神使、其它 = `未知(N)` 并记 warning）。主精灵那一行写「关联类型」「关联精灵」；
  - 如果 `a.p` 和主精灵的 `p` 不同：`a.p` 号格是空的，就把关联精灵放进去；不是空的，就核对两者的本体是否相同，不同时记 warning。这一格的备注写「由 X 号格召唤」或「契约于 X 号格」；
  - 如果 `a.p` 和主精灵的 `p` 相同：关联精灵不另占一行。
- **匹配**：`pets_by_base: Dict[本体raceId, List[精灵记录]]`。
  - 找到一只：直接匹配；
  - 找到多只：取战斗力最高的，备注写「另有候选：…」；
  - 一只都没有：标「未拥有」，只填图鉴信息。
- `decoded` 中的 `sc` 等未解读字段原样放进 JSON。

### 4.6 roster_export.py

JSON：

```
{source, captured_at, resource_version, count,
 pets: [...],
 formation: {code, decoded, slots: [...]} | null,
 warnings: [...]}
```

`source` 是 pcapng 路径；`captured_at` 取第一个包的时间戳。

xlsx 的各个 sheet 都冻结首行、开启筛选，并清除 Excel 不接受的控制字符（沿用 `export.py` 的做法）：

- **精灵属性**：按战斗力降序。列为：实例ID、名字、raceId、本体raceId、本体名、品质、等级、战斗力、极限战斗力、生命、速度、超物攻、超物防、超魔攻、超魔防、暴击率、防暴率、命中率、闪避率、破击率、格挡率、星神、天迹星轮、源兽神觉、元魂。六项特殊属性用百分数格式显示，例如 97%。
- **阵型站位**（有 `--code` 时才输出）：9 行，按格子编号排列。列为：格子、界面位置（第几行第几列）、本体raceId、本体名、精灵（名字）、实例ID、关联类型、关联精灵、备注、战斗力、生命、速度、超物攻、超物防、超魔攻、超魔防。
- **阵型网格**（有 `--code` 时才输出）：3×3 单元格，排布和游戏界面一致。每格三行：名字 / 生命 / 速度。有关联精灵的格子再加一行「神使：…」或「召唤：…」。空格写「空」。不冻结首行、不开启筛选。

### 4.7 roster_main.py

`python roster_main.py [--code 阵型代码] [--pcap 文件] [--out output] [--cache cache] [--capture-dir capture] [--refresh] [--delay 0.5]`

- 没有 `--pcap` 时：
  - 不是管理员：提示「抓包需要管理员权限，请用管理员 PowerShell 运行，或用 --pcap 读取已有文件」，退出码为 1；
  - 是管理员：执行 `run_capture`，完成后打印 pcapng 路径，方便下次用 `--pcap` 复用。
- 先解析 `--code`。代码有错时尽早报错，不用等抓包。
- 打印汇总：精灵数、阵型已匹配格数 / 未拥有格数、warnings 数，以及输出路径。
- 退出码为 1 的情况：`CaptureError`、`PcapError`、`MessageError`、`FormationCodeError`、资源下载或解析失败、写 xlsx 时遇到 `PermissionError`（JSON 仍然保留）。
- 兜底异常处理同 `client_main.py`：给出可读提示，不打印堆栈。

## 5. 测试

都放在 `tests/client/`，按 TDD 编写。**不提交真实抓包**（里面有账号数据）。

- `test_amf3`：测试里写一个简易 AMF3 编码器构造输入。覆盖整数（含负数和 29 位边界）、浮点数、字符串引用、traits 引用、对象引用、sealed/dynamic 对象、密集数组和带关联部分的数组；遇到未知标记要报错。
- `test_pcap`：构造最小 pcapng（SHB + IDB + EPB），覆盖以太网和裸 IP、重复包去重、乱序重组、缺口记录，以及文件头错误时报错。
- `test_gamemsg`：构造「跨域策略 + 标志为 0 的帧 + 若干 AMF3 帧（含一条 `2_1_10`）」。覆盖切帧、跳过标志为 0 的帧、取最后一条 `2_1_10`、缺口检测、单帧损坏时记 warning，以及 `parse_pet` 的字段映射（`fp` 第 7 项是速度，`fep` 的 6 项）。
- `test_formation_code`：用 3.4 中的两串真实代码。断言：
  - 各格的本体 raceId；
  - `ar` 的三种类型（缺省 = 契约、1 = 召唤、2 = 神使）以及未知值；
  - 键顺序不固定时也能正确解析；
  - 召唤或契约到别的格子时，那一格的备注；神使不另占一行；
  - `slot_of` / `ui_pos` 互为反函数，且 `slot_of(0,0) == 6`；
  - 前缀错误、Base64 错误、语法错误三种情况都报错，并带出错位置；
  - 匹配规则：找到一只、找到多只（取战斗力最高）、一只都没有。
- `test_capture`：用假的 runner 记录调用的命令。断言命令顺序；`wait` 抛出 `KeyboardInterrupt` 时仍会执行 `pktmon stop`；命令返回码不为 0、或找不到 pktmon 时都抛 `CaptureError`。
- `test_roster_export`：JSON 能读回；Excel 的 sheet 名和行数；网格视图里每个格子的位置；没有 `--code` 时不输出两个阵型 sheet。
- `test_resources`：补一条用例，测 `fetch_all(keys=...)` 只下载指定的资源。
- **真实运行验证**（手动，不放进自动测试）：`python roster_main.py --pcap capture/pets.pcapng --code <3.4 第一串>`。核对以下几项：
  - 雍华绮羽·女帝：生命 4461586、速度 1490、超魔攻 938921、暴击率 97%、格挡率 158%；
  - 罪犯克星·王者：战斗力 31050、极限战斗力 29700；
  - 阵型 2 号格匹配到罪犯克星·王者，3 号格的关联类型为神使，6 号格召唤 8 号格。

## 6. 不做的事

- 不发送任何数据给游戏服务器，不解析上行（上行是加密的）；
- 不导出服务器保存的阵型方案；
- 不做按来源拆分的属性值；
- 不在第一期解码星神、天迹星轮、源兽神觉、元魂，也不计算强化之力、抵抗之力（留到第二期）；
- 不读其他账号的数据：别人的阵型代码只能得到站位和图鉴信息。
