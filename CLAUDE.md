# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

**回复语言：与用户的所有交流（含工具调用之间的进度说明、表格、实验设计）一律使用简体中文，任何时候都不要切换成英文。**

## 项目概述

本仓库是奥奇传说（百田，Flash 游戏，通过 My奥奇传说Pro 运行）的数据工具，纯 Python 实现，没有构建步骤。包含以下命令行入口：

- `client_main.py`：解析官方服务器上的 SWF 静态资源，导出全部 `[灵初]` 本体精灵的技能表，输出 `output/lingchu.json` 和 `output/lingchu.xlsx`。
- `roster_main.py`：调用 Windows pktmon **被动**抓取游戏长连接的下行数据，读取使用者本人账号背包精灵（登录时的 `2_1_10`）和精灵仓库中逐只点开的精灵（`2_1_R`，不用重新登录）的养成属性；可选解析阵型代码；再结合官方配置，解码星神、天迹星轮、源兽神觉、元魂，算出强化之力和抵抗之力。输出 `output/roster.json` 和 `output/roster.xlsx`。一次抓包只能拿到部分精灵，所以默认按实例 ID 并入已有导出（抓到的更新、没抓到的保留、新的追加到末尾，每只带 `last_seen`，顶层 `history` 记历次抓包；`aoqi_client/roster_merge.py`），已有文件读不了时拒绝写入，`--replace` 才覆盖。抓到仓库列表 `2_1_S` 时，在 `warehouse_pending` 列出仓库里还没有完整数据的灵初精灵。
- `summon_main.py`：召唤图鉴。解析 PetDataService 的 `SummonConfig.POWER_COEFFS`（键「主精灵_契约精灵」，# 交叉展开，正系数即可召唤；`aoqi_client/summon.py`），皮肤归本体后写 `docs/research/召唤图鉴.md`（按召唤师 + 按契约精灵反查）与 `output/summon.json`。设计带契约的试用阵容前先查它。
- `capture_battle_main.py`：被动采集一场战斗（需要管理员权限），用户在游戏里打完后按回车停止，抓包保存到 `capture/`。
- `battle_report_main.py`：从抓包或 JSON 中找出服务器战报，输出 `battle-inspection.json` 和 `battle-log.txt`（默认目录 `output/battle/`）。这只是字段映射与诊断，还不是对战模拟器。
- `battle_timeline_main.py`：把战报检查结果转成逐条记录的生命/气势观察轨迹，并对照两场战报的首个差异。
- `damage_check_main.py`：伤害对照。用减法模型（待验证）逐条预测战报中的直接伤害；敌方面板未知时先反推再预测。
- `battle_init_main.py`：模拟器第一步。用官方资源和背包面板算出双方开战时的生命上限、生命、气势，与战报初始单位对账；敌方关卡精灵按布阵的养成模板重建完整面板。
- `battle_sim_main.py`：通用对战模拟（骨架）。`from-report`/`from-code` 生成战斗输入（`--preset` 选关卡或 PVP 预设，`--scene-plugin`/`--scene-handler` 追加单项），`presets` 列出预设，`run` 运行，`compare` 注入战报判定后逐条对照、给出第一处差异，`replay` 逐步重放（按战报执行并同步，分模块统计一致率，可一次多场），`coverage` 汇总未建模子句与词条（`--lingchu` 对全部灵初逐只离线装配，输出建模状态与未建模句型排行）。规则多数待研究，结果不能当作可靠预测。

**伤害公式与词条机制以精灵试用（含白板精英）验证为主**，竞技场、排位、PVE 关卡数据不再作为公式依据（敌方面板靠估算、混入平衡调整与未建模机制）。对战模拟器的规划见 `docs/superpowers/plans/2026-10-01-battle-simulator-roadmap.md`，调查数据与真实样本笔记在 `docs/research/`。每方最多 9 只精灵，上阵数量按场景区分：PVE 我方常见 6+1、敌方 8–9 只；排位与经典竞技场 6+1；传奇竞技场 5+1。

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
python battle_init_main.py --inspection output/battle/sample-1/battle-inspection.json --formation 33981   # 开战初始化对账
python battle_sim_main.py from-report --inspection output/battle/sample-1/battle-inspection.json --pcap capture/roster-日期-时间.pcapng --save-enemy output/sim/enemy.json --out output/sim/input.json
python battle_sim_main.py from-code --code "AQ…LEGEND" --enemy output/sim/enemy.json --out output/sim/mine.json
python battle_sim_main.py run --input output/sim/mine.json --out output/sim/run-1
python battle_sim_main.py compare --input output/sim/input.json --inspection output/battle/sample-1/battle-inspection.json --out output/sim/cmp-1
python battle_sim_main.py replay --input output/sim/input.json --inspection output/battle/sample-1/battle-inspection.json --out output/sim/replay-1
python battle_sim_main.py coverage --input output/sim/input.json --out output/sim/coverage
python battle_sim_main.py coverage --lingchu output/lingchu.json --out output/sim/lingchu-status
python battle_sim_main.py from-code --code "AQ…LEGEND" --enemy output/sim/enemy.json --preset 排位赛 --out output/sim/mine.json
```

战报工具的退出码：0 找到版本 1 战报，1 读取或导出失败，2 抓包不完整、结构错误或版本不支持，3 没有找到战报。

`roster_main.py`、`capture_battle_main.py`、`battle_report_main.py` 的输出和抓包目录默认相对于程序所在目录，因为管理员 PowerShell 的默认目录是 system32。`client_main.py` 的 `--out` 和 `--cache` 则相对于当前目录。

## 架构要点

全部代码在 `aoqi_client/` 中，按管线分层。各模块都是纯函数，网络、子进程、管理员检查等副作用都通过参数注入，便于测试。

**资源层（两个工具共用）**
- `resources.py`：`fetch_all(downloader, keys=...)` 先读 `start~<时间戳>.xml`（不缓存；其中的热更新覆盖表优先级最高），再读 `versiondata~<v>.swf` 版本清单，然后按 `NEEDED` 中的键下载 `<路径>~<版本>.swf`，结果缓存在 `cache/` 下。每个入口只传入自己需要的 `keys`。新增资源时要在 `NEEDED` 里登记，并确认各入口传入的 `keys` 是否需要更新。
- `swf.py` → `abc.py` → `avm.py`：解压 SWF，解析 ABC，再用一个只支持字面量的 AVM2 栈求值器执行类的 cinit，还原代码里写死的常量表。遇到不认识的指令时必须抛 `AvmError`，不能静默跳过。内嵌数据（标签 87）用 `swf.binary_blobs` 读取，键为 SymbolClass 中登记的类名。
- `extract.py`：图鉴记录取自 `PetDictionaryDataItem.create` 的 67 个参数名；技能表取自 `SkillConfigSimple*` 类的 `MAP`；词条说明取自 battleconfig 内嵌的 `EntryConfigXML`（`t=2` 通用、`t=1` 专属，说明里的 `ARG` 由技能中的「[词条·参数]」代入），`BufferDescConfigXML` 只有状态名称。`lingchu.collect_entries` 递归展开词条引用，找不到说明的词条进入 `entry_warnings`，不能静默丢弃。

**抓包与解析（roster）**
- `capture.py`：调用 pktmon，开始前先 stop 掉残留的会话；stop 放在 `finally` 里，保证中断时也会执行。
- `pcap.py`：解析 pcapng，按 TCP 序号重组数据流，去掉 pktmon 的重复包，缺口用 0 填充并记录在 `gaps` 中。
- `amf3.py`、`gamemsg.py`：下行流开头是以 `\0` 结尾的跨域策略文本，后面是若干帧，每帧为 4 字节长度 + 1 字节标志 + AMF3。上行是加密的，不解析。精灵数据取最后一条 `2_1_10` 的 `pl` 与全部 `2_1_R` 的 `p`（同 id 按位置取最后）。缺口破坏切帧时，必须报「抓包不完整」，不能退回去使用更早的数据。
- `formation_code.py`：阵型代码格式为 `AQ` + Base64(紧凑文本) + `LEGEND`。代码中的 `r` 是本体 raceId；背包精灵通过图鉴的 `groupRaceId` 对应到本体。`ar` 缺省表示契约，`1` 表示召唤，`2` 表示神使。界面第 r 行第 c 列对应格子编号 `(2-c)*3+r`。`race_info` 的本体沿 `groupRaceId` 链走到根（存在两级链，如 7317 → 7315 → 7301），`sex` 取单位**自身**图鉴记录（0 女、1 男、其他「无」）：皮肤可以改性别（如逆时空神女皮肤），所以单位保留皮肤 `race_id`，另带 `base_race_id` 与 `sex`，不要把 race_id 换成本体号。
- `progconfig.py`、`progression.py`：配置来自 4 个服务模块，其中 3 份是内嵌 XML，源兽神觉是 cinit 常量。强化之力 = floor(「强化之力」+「强化之力装备」)，只累加生效的项，抵抗之力同理。每个来源算出的特殊属性都要与服务器分项比对自检：星神对 `sgep`，元魂对 `bep`，星轮对 `aep`。某个来源解码异常时，强化、抵抗记为 None。
- 降级原则：养成模块下载失败或解析失败时，只记 warning，第一期的输出照常生成。

**战报（battle report）**
- `battle_report.py`：在下行消息中递归查找同时含 `or`、`fr` 的对象（常包在 `br` 里，也可能在活动专用命令中，例如首份样本的 `1019_1_0`），不按命令白名单筛选。按客户端 `BattleResult` 的读取路径映射初始单位（`or.team[].players[].cts[]`）和行动记录（`fr[].rl[]`）：`orrt=2` 是虚拟代表事件，不能算作精灵出手；`cn/tn.rl[].t` 的变化类型取自官方 `SkillNumUnitType` 常量。精灵出手另映射 `from_normal_queue`（`fbs`，常规出手）与 `queue_after`（`seqa`/`seqb` 出手后双方剩余常规队列，用只属于一个队伍的单位 id 核对队伍）；`pr` 是每方累计回合序号，不是双方共用的小回合；战报层有 `team_speeds`（玩家层 `sp`）。只支持 `ver=1`，其他版本只保留原始数据。所有映射结果都标为 `client_mapped_unverified`，`simulation_ready` 一律为 false。
- 完整性检查与 roster 相同：pcapng 块损坏、包被截短、TCP 缺口、帧截断、AMF3 解码失败都会把状态标为 `incomplete_capture`。已找到的战报仍保留供诊断，但不能当作完整战报使用。
- `battle_report_export.py`：原始字段完整保留，二进制值转为 base64；JSON 和日志都先生成再写临时文件后替换，失败时不覆盖旧结果。

**面板与开战初始化（模拟器）**
- `panel.py`：面板公式（种族值 + 天赋 + 源兽神觉 + 星神/元魂/星轮），已用背包 75/84 只精确核对。专属元魂第二段为 0 表示未激活；配置里的降低项写作 `超物防率-0.06`，`parse_props` 按负数处理。敌方关卡精灵取布阵 `strengthenId` 对应的 `IdealProductionContents` 模板配方，目前只支持模板 5。**敌方面板一律靠解析 SWF 计算**：基础面板来自布阵模板，再叠加关卡规则（布阵 `buff` 编码，名称查 `BufferDescConfigXML`）、英雄技 buff（布阵 `heroSkill`）和天命技常驻生命加成；不要用战报伤害或灵盾反推，也不要把开战生命上限当基础生命。战报里没有阵型 ID，用敌方 raceId 集合与 `src["formations"]` 各布阵 `pets[].r` 匹配（光殒终章为 33979–33987）。
- `aoqi_sim/initial.py`、`aoqi_sim/sources.py`：开战生命上限 = floor(floor(面板生命 × (1+关卡生命加成)) × (1+天命技生命加成)) + 英雄技定值；气势 = 50 + 起始气势。技能文字里的「基础生命值上限」指面板生命。我方用背包最终面板，不能重复叠加养成。伤害公式和行动顺序尚未验证，不要在模拟器里先写成事实。
- `aoqi_sim/damage.py`：候选模型「非暴击 = 倍率 × (1 + 伤害提升 − 受伤减少) × (有效攻击 − 有效防御) × 属性克制 × 超杀气势」。已确认防御按减法、攻防系数相同；**核心逐乘区向下取整**（规则 `core_rounding` 默认 `staged`，`final` 为旧的末尾取整）：攻防差 → 属性克制 → 超杀气势 → (1+[伤害提升]) → 觉醒增伤 → 英雄技增伤 → 后置增伤（[元素活化]、107043「第2次及以上」技能增伤）→ (1−[伤害降低]) → 倍率 → (1−[受伤降低]) → 觉醒减伤 → (1−英雄技受伤减少) → 后置减伤（[元素活化]）→ (1+[受伤提升]) → 随机增伤 → 暴击 → 格挡，每步 floor（试用 trial-13～17 逐项定位，后置乘区 trial-22）；[伤害提升]、[伤害降低]、[受伤提升]、[受伤降低]各是独立乘区（不是一个加法括号；试用 trial-14/15 玄皇、白骑士、哆啦逐点相等），同名状态相加后按词条上限截断；**同一来源重复获得的增减伤状态叠加**（永久与限时都叠：白骑士[受伤提升·80%]两次 → 150% 上限，哆啦[伤害降低·30%]两次 → 60%；限时的每份各自计时、先后到期，希里欧斯两次[固伤降低·5000] trial-21）；最终减伤按「整段 − floor(整段 × 减伤率)」（精灵试用 trial-13 玄皇打 20 万防白板 76 击逐点相等，37 场试用重放 952→1273 段逐点相等）；**元魂觉醒增伤/减伤是独立乘区**（插件标 `zone=元魂觉醒`；精灵试用：增伤单独正好 ×1.05，增伤与减伤同时存在为 1.05×0.95）；**英雄技的伤害提升/受伤减少是独立乘区**（× (1+攻方英雄技伤害提升) × (1−受击方英雄技受伤减少)，规则 `hero_rates`；竞技场干净样本括号反推正好 1.00000 = 1.25×0.8）；积木 伤害提升/受伤减少/条件修正 可带 `zone` 做独立乘区（规则 `source_zones`），状态按 `mods.STATUS_ZONES` 或状态参数 `zone` 分乘区，`mods.LATE_ZONES` 是后置乘区；[元素活化]增伤、减伤各是独立乘区（精灵试用 trial-22：玄皇[伤害提升·40%]带它是 1.4×1.1，[受伤降低·30%]带它是 0.7×0.9）；**星神神圣守护是「最终减伤」**（积木 `最终减伤`，规则 `final_down`：整段伤害含破击、[瞬杀]、固伤合并后再乘 1−v；精灵试用对照带/不带正好 0.82），击杀那一击战报记录的是未乘最终减伤的数值（试用 2 个样本）；星神诛敌不息/弑戮无赦的随机增伤每次攻击各自取值，是**独立乘区**（规则 `random_up_mode` 默认 `mul`；试用玄皇[伤害提升·40%]带弑戮无赦系数 1.570～1.820 = 1.4 × (1.12～1.30)），只乘核心、破击加伤不吃；星神皇威破军/神怒裂穹与技能[暴伤提升]一起加到暴击倍率上（死令 2+1.0+0.32 = 3.32）；[受伤降低]状态与觉醒减伤相乘（尼莫妮 0.8×0.95 = 0.76000）；「攻击K位/1横排/1纵列/敌阵所有精灵，合计造成N%」按实际受击目标数平分（技能字段 `split_total`）；概率[瞬杀]（状态参数 `chance`）重放按战报伤害反推是否触发；薄伽丘[噬神灵界]每次受击前 100 万护盾先于普通灵盾吸收（引擎实现，精灵插件发放）；元魂觉醒减伤只作用于核心伤害（[瞬杀]、破击不减）。精灵试用（`from-report --trial`，双方按养成模板 5，万变金星不转换；白板精英没有模板，面板 = 设定值（攻防基础为 0，生命另有 5544 基础），用 `--unit-panel 阵营:单位ID=字段=数值,…` 输入；试用界面手动改的星神/星轮抓包拿不到，用 `--unit-plugin 阵营:单位ID=[-]插件ID` 加或去）可做单变量对照实验，见 `docs/research/2026-10-05-伤害公式进展与下一步.md`；属性克制（battleconfig `RaceTypeConfigXML`，单位 `element` 取战报 `cts[].attr`）与超杀气势（出手前气势超过 100 每点 +1%，普攻不适用）都是独立乘区；[固伤提升]/[全伤提升]/[固伤降低] 的「倍率 × ARG」按百分数倍率（200% 取 200），直接加减、不受暴击和格挡影响；[固伤降低]与[坚固防御]（定值，参数单位万点）在核心、破击、固伤提升全部加完后整减（最低 0），再乘最终减伤，暴击不翻倍（trial-22 无限未来暴击打天蛮王）；[战意激增·X%]把下一击倍率加 X，核心、破击、固伤提升都按加后倍率算，用一次消耗（trial-22 薇斯佩拉 + 雷）；[全伤提升]也加到百分比毁灭伤害上（倍率百分数 × ARG），精灵试用 trial-21 逐点相等；破击加伤「破击率 × 倍率 × 1100」同样按百分数倍率（灵初路因加德 12 场：我方出手比值中位 1.34→1.00），且服务器破击率是**单精度浮点**：每 1% 倍率 = ceil((float32(面板破击率) + float32(战斗中加成，含阵型)) × 1100)（规则 `break_rounding`，试用 15 种组合逐点相等；1.94/1.62/1.34 因此每击多「倍率 × 1」）。暴击倍率 2.0（竞技场寒刃泣血打昆吾：同目标非暴、暴击各重复 6 次以上，扣除不吃暴击的破击加伤后正好 2 倍；旧值 1.96 是把该目标核心伤害约 4% 的高估一并吸收了），[暴伤提升]加到暴击倍率上（2+1.0、2+0.5 实测）；取整、战斗中的属性成长尚未确认。英雄技「全属性 X」加到四项超属性，不加生命。阵型加成（10 选 1，超物攻+5% = 面板 × 5%）战报不记录，用 `--affix` 输入；敌方关卡单位按布阵养成模板装配养成插件，布阵元素技 507396/507517 挂[元素活化]。重放对照跳过灵盾破碎无溢出的伤害（只能当下限，另有「伤害下限」检查）；击杀时战报记录的是完整伤害，照常对照（竞技场 17 场：215 次击杀 213 次记录扣血大于挨打前生命）。验算记录见 `docs/research/2026-10-03-damage-formula-lingchu-luyin.md`。
- 通用引擎（设计见 `docs/superpowers/specs/2026-10-02-battle-engine-design.md`）：`model.py` 校验输入 → `engine.py` 固定主循环（大回合 → 双方常规队列按回合轮流出手，`rules/order.py` 的 `TurnQueue`）→ 时机钩子触发 `plugins.py` 中的触发器 → `effects.py` 积木。规则在 `aoqi_sim/rules/`，每项带验证状态（`RULE_STATUS`）。精灵技能、星神、词条、关卡规则、PVP 加成都用同一套插件（`plugins/` 下的 JSON），未知积木/字段/选择器/时机拒绝加载；未实现的积木（`PLANNED`）运行时记「不支持」。战报坐标换算格子 `slot = y*3 + x`。回合上限判挑战方负。`replay.py` 逐步重放（设计见 `docs/superpowers/specs/2026-10-02-battle-replay-design.md`）：每步先预测、再按战报执行（按战报伤害扣血，击杀钩子随战报发生）、同步，结果只是诊断。

攻击骨架「攻击目标所在横排最后N位」「（优先）攻击敌阵极限战斗力最高/最低N位」「攻击目标身后且相邻N位」「优先攻击带有隐身状态的精灵」「优先攻击属性克制的N位」由 `skills.parse_skill` 识别为技能条目 `target_rule`，独立运行时按 `rules/target.pick_by_rule` 选目标（全部待验证，重放按战报目标不受影响）。

输入的 `skill_book` 记录战报里实际用过的非图鉴技能（通灵、形态、皮肤），重放按它取倍率和类别（首位 1/2 推断普攻/超杀，待验证）。

- 场景预设：`presets/*.json`（不能放进 `plugins/`，`load_dir` 会把那里的 JSON 都当插件校验），`aoqi_sim/presets.py` 校验并合并成 `scene`；关卡规则写成场景插件或场景处理器，再由预设引用。
- 子句翻译（设计见 `docs/superpowers/specs/2026-10-03-clause-translator-design.md`）：`aoqi_sim/clauses.py` 把「时机 + 对象 + 获得[状态]（持续/次数/强化或抵抗之力）」的固定句式翻成内联插件（单位插件项 `{"id", "plugin"}`），有一处不认识就整条不翻译；条件句「若<条件>，则…，否则…」支持攻击基础职业、自身有/没有[X]状态、目标有[X]状态、携带契约精灵（插件条件 `target.base_job_in` 等），一个分支翻不出时只翻另一个；引擎先选目标再触发「出手前」；「出手后」映射到「出手结算后」；天命「拥有[X]」在 `_STATUSES` 里而没有专门词条插件的按同一状态表装配（持续时间取原句括号），`assemble.ENGINE_ENTRIES` 是引擎负责的词条，`UNMODELED_ENTRIES` 登记暂不做的原因；有专属处理器的单位不翻译。限时增减伤由 `aoqi_sim/mods.py` 按状态汇总（`UnitState.mod`）；增减伤类状态（`status.VALUE_KEYED`：伤害提升、受伤降低、受伤提升、伤害降低、暴伤提升、固伤/全伤提升、固伤降低）按「名称 + 数值 + 来源」区分：同一来源再获得叠加（见上文），不同来源（即使同值）各自保存与计时，汇总时按名称相加再按词条上限截断（[伤害提升] 150%、[受伤降低] 60%；精灵试用白板：尼莫妮两档[伤害提升·50%]相加，括号 1.0→1.5→2.0），「拥有[受伤降低]/[伤害提升]」也按同名状态发放；只有一两只精灵用到的句式写成精灵插件，按品质放在 `plugins/spirits/<品质>/<raceId>-<名>.json`，登记写在插件的 `register` 字段（`races`、原句 `text`、可选 `order`/`attach`），`assemble.SPIRIT_PLUGINS` 由它自动生成，按 raceId 装配并按原句从未建模清单去掉；「攻击逆属性克制的目标时，伤害不会减少」= 状态[逆克制不减伤]（克制系数低于 1 时先照常乘、取整，再除回去：trial-22 星格打白骑士，奇数攻防差少 1）；「令自身身后的存活精灵」= 选择器 `自身身后存活精灵`（同横排、纵深更大）；站位类选择器 `己阵各横排首位/末位`（每横排存活单位纵深最小/最大）、`敌阵同横排首位/末位`（与持有者同横排的敌方存活单位），对应「令己阵各横排首位精灵」「令敌阵同横排站位最前的1位精灵」等写法，也用于「降低/减少N点[格挡之力]」；「令己阵生命值最低的N位精灵恢复自身X%基础生命值上限的生命值」= 选择器 `己阵生命值最低N位`（按当前生命升序，**含已死亡单位**）+ 回血积木 `revive: true`（治疗可复活）；原句带「存活」或是灵盾时用 `己阵存活生命值最低N位`；治疗量默认按**被治疗者自己**的面板生命（不含英雄技定值与天命生命上限百分比），蜜蕊可 7274/7282 例外按施放者（`assemble.HEAL_BY_CASTER` 加 `base: owner`；两者文字相同，精灵试用 trial-23 实测）；[疗愈衰减·X%] 在下次回血时减去「来源面板生命 × X%」、最低 0、用一次移除（死亡单位因此不复活）；带「包含死亡精灵」的不翻译；插件条件 `owner.actions_round_gte` 可写 `{gte, skills}` 只数本大回合用指定技能的出手（无限未来 107043「第2次及以上」只数通灵技能）；[元素共鸣]按克制系数用条件修正 `restraint.outgoing/incoming`；强化之力、抵抗之力是引擎每个大回合恢复的消耗池（积木「加状态」的 `cost`）。新时机（`clauses._TIMINGS` 与 `_translate`）：「攻击前」= 引擎时机 `攻击前`（`strike` 里双方变色之后、免疫之力/暴击/格挡判定之前，每段每个受击目标各一次，`actor.is_owner`），「受到攻击前」同一时机加 `target.is_owner`（句中「目标」类选择器拒绝）；「完整出手后」= `出手结算后` 不限技能类别；「己阵完整回合结束后」= `完整回合结束后` + `event.side: 己阵`，「每N个己阵完整回合结束后」再加 `event.team_turns_mod: N`（`Engine.team_turns` 在 `end_turn` 开头计数）；「首次/后续通灵时」= `通灵` + `owner.psychic_nth` `{eq: 1}`/`{gte: 2}`；「攻击带有灵初负面的精灵后」= `受击后`（毁灭伤害用 `出手结算后`）+ `target.status_tags`；「上述所有效果」有片段没翻译时整条不翻译。状态[集中·全体]（己阵同时只有 1 个[集中]，后获得者替换）、[回气储备]（`Engine.choose_kind` 出手选技能前气势不足 100 补到 100 并消耗 1 次，重放的技能预测也走它）、[超杀封印]（超杀改普攻）、[无视格挡]、[连携储备]（下一次出手结算后消耗 1 次获得[连携]，本次出手中获得的不算；引擎内部「待发的连携」改名为 `待发连携`）、[生命补给·X]（`begin_round` 在「大回合开始」钩子之前结算：百分数按**面板生命**，定值直接回，回后移除；精灵试用苍芜灵王 6790 证实）；「令目标/敌阵同横排…降低气势N点（目标可消耗X点[抵抗之力]令该效果无效）」= 改气势 `cost`；持续时间的计数方与持有者阵营相反（如给自己挂「持续2个敌阵完整回合」）用单位 `对方完整回合`，在持有者对方阵营的完整回合结束时递减。技能簿技能的子句按 `skill.id` 条件翻译；[免疫之力]优先于格挡，受击前消耗倍率 × 200 点格挡之力获得持续 1 次受击的免疫（trial-28玄皇试用支持格挡之力足倍率×200时先兑换免疫，不足时再判格挡）。
- 技能框架（设计见 `docs/superpowers/specs/2026-10-02-skill-framework-design.md`）：`aoqi_sim/status.py` 管理状态的层数、次数、持续时间与标签免疫。引擎提供计数器、灵盾、回血、死亡复生、毁灭伤害、固伤提升、连击/连携与三种时机（大回合初、完整回合后、大回合末）的额外完整回合，规则项 `combo_trigger` 选择连携触发方式。`skills.py` 解析攻击骨架与子句；`plugins/entries/` 保存词条库，ID 为 `词条:<名>`，插件可带 `params`，积木中用 `$参数` 引用。`aoqi_sim/handlers/race_<raceId>.py` 的专属处理器只经 `HandlerAPI` 调用引擎；**只保留有精灵试用证据的雷 6986（含皮肤 7433）、昆吾 7560、龙炎 6568**，只靠灵初关/竞技场数据写的处理器与终湮降临关卡规则已于 2026-10-06 删除，新机制以精灵插件或通用翻译实现，不再为关卡阵容写处理器；场景处理器只剩排位规则 `scene_paiwei`。`from-report`/`from-code` 自动装配，在 `sources.unmodeled` 列出未建模项，`coverage` 子命令按 raceId 汇总。重放新增「额外出手」「灵盾获得」两项，只统计有处理器的单位；灵盾按 `cn`/`tn` 的 `ab_shps` 正数项与引擎事件逐单位比较排序后的数值列表，包含其间触发的完整回合结束。

契约继承与变身：契约关系「契约」（战报）与「召唤」（阵型代码）同指召唤契约精灵（`model.CONTRACT_KINDS`）。极 7532 带灵初五王/龙脉五王（`assemble.LINGCHU_FIVE_KINGS`，用户提供）时，`inputs._inherit_contract` 复制契约精灵的词条、子句与精灵插件：天命原样继承，技能触发器加条件 `owner.transformed`；超杀后的[变身契约]让下一次出手（连携）用契约的技能（`Engine.skill_for`），整次出手结束后变回（用户说明，待试用）。[集中·横向/纵向]只改写默认目标与持有者同横排/同纵列的攻击；次数限制可同时写 `per_round` 与 `per_battle`，`group` 让条件分支共用「上述所有效果可触发N次」。

通灵师（设计见 `docs/superpowers/specs/2026-10-06-psychic-master-design.md`）：`aoqi_sim/psychic.py` 把通灵技（图鉴 `psychicsSkillNo`）原文解析成触发（阈值「每集齐N点」/周期「每3个己阵完整回合」）、通灵效果与收集规则；装配时写进单位 `psychic`（形态默认 raceId+1，校验天命技相同；找不到时依次借用「通灵技与天命技都相同」的其他记录的形态、再按 `groupRaceId` 本体查找，全图鉴 593/747 能找到），`aoqi_sim/psychic_runtime.py` 的通用管理器按规则收魂、在完整回合结束后判定触发（阈值型任一方回合末、周期型己方第 3 的倍数回合）、在「通灵」时机执行灵盾/复活、首次换形态技能与立即出手；`Engine.trigger_psychic` 消耗全部真实魂并把消耗量放进「通灵」时机上下文（`psychic_consumed`）。重放（`psychic_external`）按战报代表事件触发、管理器只收魂。只做灵初时代；词表外或未实现的收集规则列入未建模（`psychic_gaps`）。生效通灵技取 `scene.active_psychic`（阵型代码 `sc.p.i`；没有代码时该阵营恰好 1 位通灵师才推定，多位则未知），插件条件 `team.active_psychic_in`；昆仑/无敌/伏妖天命的「之力」按单位计数器累加，效果在 `plugins/entries/` 的词条插件，精灵插件用 `requires` 带上依赖词条；新时机 `获得无法行动`（真正挂上[无法行动]/[灵力枷锁]/`no_action` 状态时），通灵「敌方无法行动」收魂也改用它；`limit.per_turn` 按完整回合限次；[广域打击·N] 让独立运行的群体技能补选 N 位（独立运行时群体技能按技能目标数选人）。精灵试用 trial-32（2026-10-07）：生效条件、[昆仑之力]（每完整回合 1 次连携）、[无敌之力]与[广域打击·2]（每大回合 2 点，每次出手扣 1 点）已核对；[伏妖之力]触发即扣点且最多 1 点（被闪避的攻击也算受击）；生效通灵技已知时 `Engine._bind_psychics` 只绑定选中的通灵师（未选中的不收魂、不通灵）；战报 `trl[]` 中 `isse` 假的条目不是真受击目标。通用翻译第 1 批（`docs/research/2026-10-07-通用翻译第1批规格.md`）：分档句「根据当前大回合释放超杀/出手的次数」「根据[X]的层数」按表头上下文翻译（`assemble` 记表头，档位条件 `owner.actions_round_eq/gte`），[暴击蓄力·X%]（每次出手前消耗最高的一份，`Engine._consume_critical_charge`）、[广域打击]、「获得N次[连携]」、`owner.base_crit_gte`，毁灭伤害 `split_total` 按人数平分，降气势/降格挡之力的更多对象，灵盾回血「、」并列与「（上述所有效果…）」限次。通用翻译第 2 批（`docs/research/2026-10-07-通用翻译第2批规格.md`）：新时机「首次死亡后」「首次受到攻击后」「自身首次出手后/首次出手前」「累计释放N次超杀后」「己阵精灵触发暴击后」「攻击后或受到攻击后」「恢复生命值后或获得[灵力枷锁]后」「敌阵同横排的精灵都死亡时」「第2、3个大回合开始时」「每累计令200%攻击伤害触发格挡」；新条件（身前相邻女性、己阵神属性种类、敌/己阵死亡数、敌阵有[X]存活、生命满、攻击男性、不是神使、攻击目标有灵盾、赋能目标存活、攻击3位不同目标）与对应选择器；赋能记录 `sources.formation_code.element_skills[]` 带 `caster_uid`。未登记状态（[色彩同调]、[影月幽华]等）的片段照旧留下。通灵师收尾（规格 `docs/research/2026-10-07-通灵师收尾A-尼莫妮诺雅昆吾.md`、`…收尾B-梦之队.md`）：尼莫妮[强化出手]（下一次出手替换攻击骨架，`Engine._reinforced_skill`）、「己阵生命值最低N位（包含死亡精灵）」回血可复活；诺雅[星月同辉/异彩]、昆吾 7552[创始合一/开初]（条件 `team.same_god_element_gte`、`team.god_elements_each_and_max_lte`、`team.alive_god_element_kinds_gte`，选择器 `己阵同神属性`、`敌阵格挡之力最多N位`）；技能 target_rule 新增「纵列/横排」（`model.py` 已放行）；梦之队成员 `assemble.LINGCHU_DREAM_TEAM`（打标签 `灵初梦之队`），通用时机 `获得状态后` + 条件 `event.status`（翻译「获得[X]后」），`Engine.refire_status_gain` 重新触发「获得后」效果，暗黑收魂 `回合内出手` 的 tag/extra_per 已实现，王者元素技 `plugins/element/506496-王者.json`，哆啦英雄技按阵型代码英雄技号生效。动态获得[元素共鸣]时在 `add_status` 按名称挂词条效果（特例，待通用化）。以上均待试用。昆仑收魂表经 JSON 往返后键为字符串，`psychic_runtime` 两种键都认。

专用状态第 1 批 A1（规格 `docs/research/2026-10-07-专用状态第1批A1规格.md`，16 只，完全建模 74→90；补齐顺序按未翻译子句数从少到多，用户 2026-10-07 指定）：词条插件[斗志昂扬]（持有期间每个完整回合结束后各加一份）、[气势之种]/[灵盾之种]（积木 `分配状态` 按纵列轮流发放；[气势补给·N] 仿[生命补给]下个大回合开始回气势）、[金玉团子]（`借出暴击率`）、[八卦迷阵]、[天权圣令]（每份独立计时，按每个契约单位职业发放）、[擎天庇佑]（`转移同横排灵盾`）、[苍芜灵力]（累计受击倍率，`reset_excess`）；轮回跃境/止境改首次死亡收魂 2→4/0；积木 `复制状态汇总`、`献祭生命`（不致死）、`创建回合资源`（阵营资源按己阵完整回合发放 N 次）、`付费后执行`、`随机选择执行`、`无操作`；条件 `owner.alive`、`owner.hp_gt`，`event.crit`/`owner.target_same_row` 可比较 false；选择器 `己阵存活终湮神`（只认本体 7580，用户确认）、`目标同纵列所有存活`、`敌阵存活极限战斗力最低1位`、`自身身后随机1位存活精灵`、`目标同横排气势最高N位`、`同横排双防最大值最低其他N位`；target_rule `各横排首位`（跳过隐身，集中照常改目标）、`辅助己阵所有`（无伤害骨架）；「（可触发N次；首次触发时额外令…）」通用翻译。均待验证。

专用状态第 1 批 A2（规格 `…专用状态第1批A2规格.md`，15 只，完全建模 90→105；DeepSeek Harness 实现）：词条插件[终答智慧]、[沉梦初醒]、[净邪断魄]、[圣庭之种]、[色彩同调]/[同调灵力]、[执辉圣骑]、[无极灵力]、[净穹灵力]、[至元御寰]（元素技 507396）、[危机信号]（「拥有N次」按 `params.hits` 开战发放）；`assemble.ENTRY_ON_GAIN_STATUSES` 里的状态由子句内联发放时同时挂上对应词条插件；`ENGINE_ENTRIES` 只放引擎统一处理的词条（「龙尊觉醒」），**不能用来隐藏未建模词条**；天命以「拥有」开头但带冒号的分档行（「拥有5~6点：…」）照常翻译，不按拥有[X]扫词条；「前N个大回合开始时，获得以下效果：…（持续M个X完整回合）」每份挂独立计时状态 `<名>·计时`（`status.py` 每份分存）+ 积木 `独立计时触发` 逐份结算；「（若<条件>，则强化至造成N%攻击伤害）」= 积木 `强化倍率`（装配时倍率取技能条目 `multiplier`，覆盖统计单位取 `attack.multiplier`）；概率[瞬杀]`chance_if` 条件概率；积木 `改灵盾 to`、`移除格挡之力`/`移除阵营资源`（大回合额度 `cap_name`）、`结算危机信号`、`清空灵盾`，`加灵盾.target_block_power`、`加状态.slot_boost`（第 1 纵列 = 格子 0/3/6）；条件 `owner.status_unshared`、`owner.team_sex_count_lte`、`owner.team_same_element_count_gte`、`team.actions_gte`、`team.job_count_cmp` 的 `op: lte` 与整数 right；选择器 `自身横排最前神速`、`己阵生命比例不高于自身随机1位其他存活精灵`、`目标同格子编号`、`己阵存活持有者`、`己阵生命值上限最高N位`。`tests/sim/a2_real_texts.py` 存 15 只的真实原文，供整段装配测试（合成测试过、真实拆句不过的问题靠它防）。均待验证。

专用状态第 1 批 B（规格 `…专用状态第1批B规格.md`，12 只，完全建模 105→118；DeepSeek Harness 实现）：词条插件[魔术变幻]（7 次变色，`变为克制属性.of` 支持 actor/target）、[月相轮转]/[强化消除]（积木 `按顺序移除状态`、`移除状态.value` 按数值取最早一份）、[血冠之力]（点数=状态层数，3 点给选目标覆盖 `末位追击`、5 点给已受击存活单位[固伤提升·2000]）、[信仰之力]、[铁驭征伐]、[孤灯寻秘]、[命运领域·空/诛/降/劫]（含[诛命之力]、[命运骤临·待发]）；[竞技模式]按 `scene.pvp` 发[竞技专精]（排位赛/竞技场预设已带该字段，精灵试用与 PVE 不发）；四只我自不休的[命运领域]用 `psychic_runtime.install_control` 管两个通灵控制状态（层数即解除计数、两者相抵、重放只记录）；`ENGINE_ENTRIES` 仍只放「龙尊觉醒」；新积木 `通灵控制状态`（`turns_step/turns_min/stage` 做「首次N、之后减1」）、`加力量`、`按阵营资源减少`；新时机 `完整回合开始`（`begin_turn` 开头，含连续完整回合）、`闪避后`（闪避判定成立后，`target` 为闪避者）；新限额 `limit.per_target`；新条件 `target.race_in`、`team.psychic_count_lte_enemy`（0 < 己阵累计通灵次数 ≤ 敌阵，按各通灵师 `通灵次数` 计数相加，`Engine.team_psychic_count`；不是消耗的魂数）；新选择器 `己阵/敌阵生效通灵师`（`Engine.bound_psychics`）、`己阵已受到攻击的存活单位`（引擎每段攻击前记 `已受到攻击` 标记）；新筛选 `race_in`；天命无时机的「若…则额外获得[X]」按进入战斗时翻译（`_IMPLICIT_OPEN_EXTRA`）；「获得双攻提升N万点」= 积木 `属性加成`。`tests/sim/b1_real_texts.py` 存 12 只的真实原文。均待验证。

养成战斗效果（设计见 `docs/superpowers/plans/2026-10-03-progression-plugins-plan.md`）：`aoqi_sim/progression_catalog.py` 把星神、天迹星轮、元魂全部条目分为面板（已计入面板，不做插件）、战斗效果、无效果、BOSS 专用、灵初前，`coverage --progression` 输出清单；`aoqi_sim/progression_plugins.py` 按背包编码与等级装配 `plugins/stargods/`、`plugins/badges/` 下的插件（同文案条目经 `SHARED_PLUGINS` 共用一份）。只做灵初时代：天迹星轮只认「星灵·」前缀（「星运·」神运时代、「星迹·」星迹时代都归灵初前；例外保留常用的星运·神盾克星，见 `KEPT_OLD_STARS`），元魂只做专属元魂觉醒的 5% 增减伤（旧觉醒 3% 与旧通用元魂归灵初前）。条件触发的增减伤与特殊属性用积木「条件修正」（开战挂到单位，每段结算按条件生效、不累加）。

**毁灭伤害**（精灵试用 trial-19，茜茜 78 次逐点相等）：「N%双攻最大值」= floor(N% × 双攻最大值) + N（百分数）× ceil(单精度破击率 × 1100)，不减防御、不吃任何增减伤/气势、不会被格挡、免疫、闪避，也不会暴击（用户确认）；固定数值（天煞孤星 50 万）不加破击；记在受击方 `tn.ab_hps`（`-1_-数值_序号`）。积木「毁灭伤害」写 `value`（定值）或 `rate`（双攻倍率，引擎 `destroy_rate`），子句「令目标受到自身N%双攻最大值的毁灭伤害」自动翻译；三条特殊属性规则按官方属性说明实现：破击率固定加伤不受暴击、格挡影响，格挡率在开战转为格挡之力并按倍率 × 100 点消耗，开战暴击率 ≥150% 的存活单位在双方完整回合合计第 10、20 次结束后各永久增加 20% 暴击率；`block_mode` 默认 `power`，可选 `chance` 保留概率格挡，重放新增「格挡判定」检查以比较扣点前的资源预测与战报判定。

**闪避**（精灵试用：白板精英打闪避率 0.40 的精灵未命中 575/1479、0.88 的 65/77，概率 = 面板闪避率；命中率抵消部分验证（trial-28：命中率≥2.34攻击闪避率0.40目标约2000次未闪避）；战报受击目标 `isse` 真且 `ishit` 假即闪避）：直接伤害在「攻击前」后先兑换并判定免疫，再按 `clamp(受击方闪避率 − 攻击方命中率 + 本次加成, 0, 1)` 独立判定闪避；[终湮灵力]必中，毁灭伤害不判闪避。闪避不扣灵盾或生命、不做格挡，但仍计一次受击并触发「受击后」；这些口径待验证，重放缺少伤害字段的受击目标暂按 1 段处理。[闪避灵力]（阵营资源）：每次闪避扣倍率×100；完整回合开始前只在「从对方切换到己方」时扣 max(400, floor(当前×50%))，己阵连续的完整回合（额外完整回合、契约精灵的回合）不重复扣（`Engine.begin_turn` 记 `last_turn_side`；以战报玩家层 buff 200141「通用-闪避灵力」挂上/移除时刻校准，trial-28～31）。元素技（赋能技）目标写在阵型代码 `sc.ts`，战报不记录，试用用 `from-report --code` 输入，插件在 `plugins/element/`。

**免伤**是独立于[免疫]的状态：[免疫]优先，否则[免伤]令直接攻击伤害为 0、不扣灵盾，毁灭伤害不受影响；[终湮灵力]攻击无视且不消耗[免伤]，格挡之力仍按倍率消耗，口径待验证。[免疫]（含[免疫之力]兑换）先结算并消耗，闪避随后独立判定，两者可同时成立；玄皇 104 次免疫中 38 次同时未命中，末炎 51 次中 14 次未命中。防御状态「持续N次攻击」在一次出手所有段结算后按实际受击目标各递减一次（多段计一次，闪避也计一次）。全阵共享次数池由每次状态发放独立建立，池归零时移除本次发放给全体持有者的状态；持续单位为「受击」或未写时，每个受击段（含闪避）扣池1次，「受到攻击」时每次出手按目标扣1次，状态持有者自身不另行递减时长。终湮灵力绕过状态、免疫优先时未消耗的免伤不扣池；其他持续单位不允许与 shared 同用。以上共享和免伤口径均待验证。 trial-28玄皇1748点格挡之力受600%攻击先兑换免疫，不足1200点后改为格挡（免疫4/4、格挡3/3）；女帝5次100%免疫受击中2次同时闪避仍计入收魂，第5次触发+8。

**导出**：`export.py`（灵初）和 `roster_export.py`（roster）共用 `_fill_sheet` 和 `_safe`。`_safe` 用于清除 Excel 不接受的控制字符。

## 数据与测试约定

- 已验证的协议细节、字段含义和数据结构都记录在 `docs/superpowers/specs/` 中，修改相关逻辑前先查阅。实现计划在 `docs/superpowers/plans/`。
- `tests/client/fixtures/` 中的 SWF 是官方公开的静态资源，可以提交。测试辅助工具在 `tests/client/build.py`（构造 SWF 和 ABC）与 `tests/client/netbuild.py`（构造 AMF3、游戏帧和 pcapng）。
- **不要提交真实抓包**：`capture/` 中含有账号数据，已在 `.gitignore` 中，`cache/` 和 `output/` 也已忽略。测试只使用合成数据；真实抓包只用于手动验证。
- `overrides.json` 是手动名称修正表，格式为 `{"<技能ID>": {"name", "desc"}}`。它用来弥补运行时由服务器改名的文本，比如静态配置里的「白玫血誓」在游戏中显示为「自致血誓」。
