# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

## 项目概述

本仓库是奥奇传说（百田，Flash 游戏，通过 My奥奇传说Pro 运行）的数据工具，纯 Python 实现，没有构建步骤。包含以下命令行入口：

- `client_main.py`：解析官方服务器上的 SWF 静态资源，导出全部 `[灵初]` 本体精灵的技能表，输出 `output/lingchu.json` 和 `output/lingchu.xlsx`。
- `roster_main.py`：调用 Windows pktmon **被动**抓取游戏长连接的下行数据，读取使用者本人账号背包精灵的养成属性；可选解析阵型代码；再结合官方配置，解码星神、天迹星轮、源兽神觉、元魂，算出强化之力和抵抗之力。输出 `output/roster.json` 和 `output/roster.xlsx`。
- `capture_battle_main.py`：被动采集一场战斗（需要管理员权限），用户在游戏里打完后按回车停止，抓包保存到 `capture/`。
- `battle_report_main.py`：从抓包或 JSON 中找出服务器战报，输出 `battle-inspection.json` 和 `battle-log.txt`（默认目录 `output/battle/`）。这只是字段映射与诊断，还不是对战模拟器。

对战模拟器的规划见 `docs/superpowers/plans/2026-10-01-battle-simulator-roadmap.md`，调查数据与真实样本笔记在 `docs/research/`。上阵数量按场景区分：PVE 我方常见 6+1，敌方按实际关卡与战报处理，不设数量校验；排位与经典竞技场 6+1；传奇竞技场 5+1。PVE 敌方登场数量不是异常或阻塞项。

代码注释、日志和报错信息一律使用简体中文。代码需兼容 **Python 3.8**：不用 `list[int]` 这类运行时泛型注解，不用 `match` 语句，不用 `str.removeprefix`。

## 常用命令

```bash
pip install -r requirements.txt          # requests、openpyxl、pytest
python -m pytest -q                      # 全部测试
python -m pytest -q tests/client/test_progression.py::test_summary   # 单个测试
python client_main.py [--refresh]        # 灵初技能表
python roster_main.py --pcap capture/pets.pcapng --code "AQ…LEGEND"   # 解析已有抓包
python roster_main.py --code "AQ…LEGEND" # 自动抓包：需要管理员权限，按提示重新登录游戏后按回车
python capture_battle_main.py            # 采集一场战斗：需要管理员权限，打完后按回车
python battle_report_main.py --pcap capture/roster-日期-时间.pcapng --out output/battle/sample-1   # 检查战报
```

战报工具的退出码：0 找到版本 1 战报，1 读取或导出失败，2 抓包不完整、结构错误或版本不支持，3 没有找到战报。

`roster_main.py`、`capture_battle_main.py`、`battle_report_main.py` 的输出和抓包目录默认相对于程序所在目录，因为管理员 PowerShell 的默认目录是 system32。`client_main.py` 的 `--out` 和 `--cache` 则相对于当前目录。

## 架构要点

全部代码在 `aoqi_client/` 中，按管线分层。各模块都是纯函数，网络、子进程、管理员检查等副作用都通过参数注入，便于测试。

**资源层（两个工具共用）**
- `resources.py`：`fetch_all(downloader, keys=...)` 先读 `start~<时间戳>.xml`（不缓存；其中的热更新覆盖表优先级最高），再读 `versiondata~<v>.swf` 版本清单，然后按 `NEEDED` 中的键下载 `<路径>~<版本>.swf`，结果缓存在 `cache/` 下。每个入口只传入自己需要的 `keys`。新增资源时要在 `NEEDED` 里登记，并确认各入口传入的 `keys` 是否需要更新。
- `swf.py` → `abc.py` → `avm.py`：解压 SWF，解析 ABC，再用一个只支持字面量的 AVM2 栈求值器执行类的 cinit，还原代码里写死的常量表。遇到不认识的指令时必须抛 `AvmError`，不能静默跳过。内嵌数据（标签 87）用 `swf.binary_blobs` 读取，键为 SymbolClass 中登记的类名。
- `extract.py`：图鉴记录取自 `PetDictionaryDataItem.create` 的 67 个参数名；技能表取自 `SkillConfigSimple*` 类的 `MAP`。

**抓包与解析（roster）**
- `capture.py`：调用 pktmon，开始前先 stop 掉残留的会话；stop 放在 `finally` 里，保证中断时也会执行。
- `pcap.py`：解析 pcapng，按 TCP 序号重组数据流，去掉 pktmon 的重复包，缺口用 0 填充并记录在 `gaps` 中。
- `amf3.py`、`gamemsg.py`：下行流开头是以 `\0` 结尾的跨域策略文本，后面是若干帧，每帧为 4 字节长度 + 1 字节标志 + AMF3。上行是加密的，不解析。精灵数据取**最后一条** `_cmd == "2_1_10"` 消息中的 `pl`。缺口破坏切帧时，必须报「抓包不完整」，不能退回去使用更早的数据。
- `formation_code.py`：阵型代码格式为 `AQ` + Base64(紧凑文本) + `LEGEND`。代码中的 `r` 是本体 raceId；背包精灵通过图鉴的 `groupRaceId` 对应到本体。`ar` 缺省表示契约，`1` 表示召唤，`2` 表示神使。界面第 r 行第 c 列对应格子编号 `(2-c)*3+r`。
- `progconfig.py`、`progression.py`：配置来自 4 个服务模块，其中 3 份是内嵌 XML，源兽神觉是 cinit 常量。强化之力 = floor(「强化之力」+「强化之力装备」)，只累加生效的项，抵抗之力同理。每个来源算出的特殊属性都要与服务器分项比对自检：星神对 `sgep`，元魂对 `bep`，星轮对 `aep`。某个来源解码异常时，强化、抵抗记为 None。
- 降级原则：养成模块下载失败或解析失败时，只记 warning，第一期的输出照常生成。

**战报（battle report）**
- `battle_report.py`：在下行消息中递归查找同时含 `or`、`fr` 的对象（常包在 `br` 里，也可能在活动专用命令中，例如首份样本的 `1019_1_0`），不按命令白名单筛选。按客户端 `BattleResult` 的读取路径映射初始单位（`or.team[].players[].cts[]`）和行动记录（`fr[].rl[]`）：`orrt=2` 是虚拟代表事件，不能算作精灵出手；`cn/tn.rl[].t` 的变化类型取自官方 `SkillNumUnitType` 常量。只支持 `ver=1`，其他版本只保留原始数据。所有映射结果都标为 `client_mapped_unverified`，`simulation_ready` 一律为 false。
- 完整性检查与 roster 相同：pcapng 块损坏、包被截短、TCP 缺口、帧截断、AMF3 解码失败都会把状态标为 `incomplete_capture`。已找到的战报仍保留供诊断，但不能当作完整战报使用。
- `battle_report_export.py`：原始字段完整保留，二进制值转为 base64；JSON 和日志都先生成再写临时文件后替换，失败时不覆盖旧结果。
- `battle_summary.py`：按队伍、玩家名、单位 ID 跟踪最后报告的生命与气势，汇总存活、死亡、待入场与未知；用 SUMMON 和真实出手保留入场证据。缺失生命沿用前值，非法/显式空的新生命转未知。末尾状态与关卡计分分开，抓包不完整时标注，不推算活动累计存活分数。

**导出**：`export.py`（灵初）和 `roster_export.py`（roster）共用 `_fill_sheet` 和 `_safe`。`_safe` 用于清除 Excel 不接受的控制字符。

## 数据与测试约定

- 已验证的协议细节、字段含义和数据结构都记录在 `docs/superpowers/specs/` 中，修改相关逻辑前先查阅。实现计划在 `docs/superpowers/plans/`。
- `tests/client/fixtures/` 中的 SWF 是官方公开的静态资源，可以提交。测试辅助工具在 `tests/client/build.py`（构造 SWF 和 ABC）与 `tests/client/netbuild.py`（构造 AMF3、游戏帧和 pcapng）。
- **不要提交真实抓包**：`capture/` 中含有账号数据，已在 `.gitignore` 中，`cache/` 和 `output/` 也已忽略。测试只使用合成数据；真实抓包只用于手动验证。
- `overrides.json` 是手动名称修正表，格式为 `{"<技能ID>": {"name", "desc"}}`。它用来弥补运行时由服务器改名的文本，比如静态配置里的「白玫血誓」在游戏中显示为「自致血誓」。
