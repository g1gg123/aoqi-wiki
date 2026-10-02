# 战斗采集与战报检查工具

目前交付的是战报发现、字段映射和诊断工具，尚不是独立对战模拟器。原始战报用于后续校验规则；工具不会从战报推断缺失面板或契约规则。

## 采集一场战斗

在管理员 PowerShell 中进入本工具所在目录，运行：

```powershell
python capture_battle_main.py --capture-dir "C:\Users\86198\Desktop\alx\aoqi-wiki\capture"
```

看到“已开始抓包”后打一场普通对战。战斗结束后回到窗口按回车，工具会停止采集并转换为 pcapng，显示保存路径。沿用项目现有采集模块，文件名为 `roster-日期-时间.pcapng`；文件名不影响战报识别。

游戏操作由使用者在 My 奥奇 Pro 中完成，工具只采集流量。抓包不需要重新登录才能开始；若首份样本缺少双方面板，下一批可在采集期间重新登录并完成对战，或另外导出背包数据。

`--port` 默认 8000，可以按实际游戏连接调整。`--keep-open` 适合从桌面打开窗口，成功或失败后按回车再关闭。

## 检查已有抓包

```powershell
python battle_report_main.py --pcap "C:\Users\86198\Desktop\alx\aoqi-wiki\capture\roster-日期-时间.pcapng" --out "C:\Users\86198\Desktop\alx\aoqi-wiki\output\battle\sample-1"
```

也可以读取直接导出的战报、含 `br` 的消息，或这些消息组成的数组：

```powershell
python battle_report_main.py --json "战报.json" --out "output\battle\sample-1"
```

输出两份文件：

- `battle-inspection.json`：发现位置、协议版本、原始战报、初始单位、行动/目标、服务器报告的最终生命/气势以及警告。
- `battle-log.txt`：便于逐步对照游戏回放的日志。

每批样本建议指定不同输出目录。同一目录重跑会替换该目录的检查结果。无法读取输入或序列化失败时，不覆盖先前文件；遇到损坏抓包时会导出明确标注的诊断结果。

## 状态与退出码

| 情况 | 含义 | 退出码 |
|---|---|---|
| 找到可按客户端字段映射的版本 1 战报 | 可以阅读字段，完整语义仍未实战验证 | 0 |
| 读取或导出失败 | 文件不存在、非法 JSON/pcapng、无法写入等 | 1 |
| 抓包不完整、结构错误或不支持的协议版本 | 原始结果与诊断可用于调查，不能视为可靠完整战报 | 2 |
| 没有发现战报 | 导出命令数量与帧标志等诊断 | 3 |

`found` 表示发现具有 `or/fr` 的候选战报，不等于该战报已通过结构或语义验证。每份战报的 `protocol_status` 分别标注：

- `client_mapped_unverified`：依据官方客户端字段读取路径映射，真实语义待验证。
- `unsupported_version`：保留原始战报，不按已知版本归一化。
- `invalid_structure`：预期数组/对象等结构不符合，保留原始战报并报出字段位置。

`simulation_ready` 始终为 false。每方最多 9 只精灵，上阵数量由场景决定：PVE 我方常见 6+1、敌方常见 8–9 只；排位与经典竞技场双方 6+1；传奇竞技场双方 5+1（N+1 指 N 名主体精灵加 1 名被契约精灵）。本工具不按单位数量推断场景或布阵，也不合并双方可能相同的单位 ID。

## 当前范围与限制

1. 解析端口 8000 的 TCP 下行、flag=1 AMF3 消息；其它帧标志计数并提示尚未解析。
2. 在嵌套活动响应中寻找战报，不只依靠固定命令白名单。
3. 检查 pcapng 外层块截断、TCP 缺口、游戏帧截断和 AMF3 解码失败。
4. 日志保留“记录序号”，不将其未经核验地解释为大回合。血量是服务器报告值，不是本地重新计算出的结果。
5. 不解密上行、不执行战斗指令、不获取服务器规则代码、不推算完整敌方面板。
6. 完整抓包文件在 `capture/`，输出在 `output/`，都由现有忽略规则排除。真实抓包不进入提交；测试采用合成协议数据。

## 逐条查看状态与比较两场战斗

2026-10-02 新增观察轨迹工具。先用上述检查入口取得 `battle-inspection.json`，再运行：

```powershell
python battle_timeline_main.py --inspection "output\battle\sample-20261002-000551\battle-inspection.json" --step 2 --out "output\battle\sample-20261002-timeline"
```

`--step 0` 查看初始状态，`--step 2` 查看第 2 条记录之后，省略 `--step` 查看末条。记录序号不等于大回合。`--battle` 选择检查文件中的第几份战报，默认 1。

输出：

- `battle-timeline.json`：初始状态及每条记录之后的独立快照、生命/气势观测值和来源字段路径。
- `battle-state.txt`：指定记录之后的可读状态。
- 使用 `--compare` 时，另有 `battle-diff.json`：受检字段的第一次差异。

对照另一场的检查输出：

```powershell
python battle_timeline_main.py --inspection "output\battle\sample-1\battle-inspection.json" --compare "output\battle\sample-2\battle-inspection.json" --out "output\battle\comparison-1-2"
```

`--compare-battle` 选择第二份文件中的战报序号。对照先检查初始单位，再检查各条行动的来源、技能、目标、判定、数值和嵌套变化，最后检查服务器报告的胜方。忽略采集位置、战报 ID 和显示名称；同队不同玩家按初始出现顺序对应，战斗单位 ID 必须一致。不自动匹配不同 ID 的精灵。`equal_observations` 只表示受检字段相等，不表示所有协议字段相等，也不表示独立模拟已经通过验证。两条行动一致之前，记录数量不同不能掩盖更早的差异。

轨迹始终为 `partial_observations`。只更新明确报告的生命和气势，0 会正常更新，缺失值保留最后一次观测。快照中的净生命变化可能包含治疗和多个阶段，不等于单次攻击伤害；最后报告值可能过期。初始生命上限、形态、站位和 `ics/is` 标记只保留初始值；召唤、变身、状态和死亡触发仍原样存入 `unresolved_changes`，不据此推断单位已入场或获得行动资格。虚拟代表的数值不会覆盖普通精灵状态，未在初始表找到的单位会输出诊断，不自动创建精灵。

入口拒绝不完整抓包、未知版本、重复初始单位、非法生命/气势值与越界记录号。输入或序列化错误发生时不覆盖旧输出。退出码 0 表示工具完成，包括发现两场不同；1 表示无法生成结果。每次建议指定新输出目录，避免混淆不同实验。

## 开战初始化对账（模拟器第一步）

用官方资源和背包面板算出双方开战时的生命上限、生命、气势，与战报初始单位逐个比较。敌方关卡精灵按布阵配置中的养成模板（目前支持模板 5「挑战用完美极品」）重建完整面板，包括超四维。需要联网读取资源版本，资源文件会缓存。

```powershell
python battle_init_main.py --inspection "outputattle
oster-20261002-104320attle-inspection.json" --formation 33981 --out "outputattle\init-104320"
```

`--formation` 是敌方关卡阵型 ID（灵初路因加德第三阵为 33981），`--roster` 默认读取 `output
oster.json`。输出：

- `battle-init.json`：每个上场单位的面板（敌方含养成编码与模板）、开战预期值、战报值和比较结果。
- `battle-init.txt`：可读的逐单位对账。

退出码：0 全部一致，1 读取或计算失败，2 有单位不一致或缺少输入。初始灵盾值只列出、不判定；伤害、行动与技能结算尚未模拟。规则与核对结果见 `docs/research/2026-10-02-panel-formula-and-enemy-panels.md`。

## 伤害对照（减法模型，待验证）

逐条预测战报中的直接伤害并报告误差。我方面板由背包原始编码重算，`--swap` 可替换星神以复现改动前的配置（会用开战生命自检）；`--pcap` 用同场抓包补齐背包缺少的精灵；`--formation` 给出敌方布阵模板面板；`--taken-down 队伍:比例` 补充关卡规则的额外受伤减少（按加法与英雄技合并）。

```powershell
python damage_check_main.py --inspection "outputattle
oster-20261002-124809attle-inspection.json" --pcap "capture
oster-20261002-124809.pcapng" --swap 1120:78:6:78=63:6:63 --taken-down 1:0.4 --out "outputattle\dmg-124809"
```

输出 `damage-check.json` 与 `damage-check.txt`：每条事件的攻防取值、预测值、比值，以及状态（预测 / 暴击只比 2 倍 / 反推 / 未知 / 跳过及原因）。格挡、免疫、倍率未知或「合计」伤害的技能不预测。工具只用开战面板，不跟踪战斗中的属性变化。结论见 `docs/research/2026-10-02-shenyunsiling-controlled-notes.md`。

## 通用对战模拟（骨架）

先从战报生成战斗输入并保存敌方阵容，再用阵型代码换我方阵容推演；`compare` 用于验收引擎规则。

```powershell
python battle_sim_main.py from-report --inspection "output\battle\roster-20261002-124809\battle-inspection.json" --pcap "capture\roster-20261002-124809.pcapng" --swap 1120:78:6:78=63:6:63 --save-enemy "output\sim\shenyunsiling-4-enemy.json" --out "output\sim\124809-input.json"
python battle_sim_main.py compare --input "output\sim\124809-input.json" --inspection "output\battle\roster-20261002-124809\battle-inspection.json" --out "output\sim\124809-compare"
python battle_sim_main.py from-code --code "AQ…LEGEND" --enemy "output\sim\shenyunsiling-4-enemy.json" --out "output\sim\mine.json"
python battle_sim_main.py run --input "output\sim\mine.json" --out "output\sim\run-1"
```

战斗输入是可手改的 JSON：可以给敌方单位填 `panel`、加标签（例如给精英加 `"tags": ["精英"]`），在 `scene.plugins` 里按阵营启用插件（例如 `{"0": [], "1": ["scene.shenyunsiling-4"]}`），在 `scene.rules` 里切换规则（例如 `{"order": "speed"}`）。插件格式见 `plugins/scene/shenyunsiling-4.json` 与设计文档第 4 节。

`compare` 的第一处差异分三类：「不支持」（之前已有未实现的机制）、「规则偏差」（出手者、技能、目标或出手次数不同）、「数值偏差」（伤害不同）。先修第一处，后面的差异多半是连锁结果。

## 下一批完整战斗怎么采

1. 同一关卡、同一阵容连续打 2–3 场，从进入战斗前开始抓，到结算出现后停止；每场另存文件。说明是否变更养成、英雄技、契约或布阵。
2. 做基础公式实验时，另找双方面板可知、被动较少的受控对战。保存双方生命、双攻双防、速度、特殊属性、初始气势、技能及养成被动、英雄技、契约双方、站位和场景说明。只有完整战报不一定能取得敌方攻防面板。
3. 基准场保留后，每次只改站位或一项属性重打；随机现象用重复场验证。当前 PVE 样本适合研究复杂事件，不适合唯一反推基础公式。

## 验证方式

```powershell
python -m pytest -q tests/client/test_battle_report.py tests/client/test_battle_report_main.py
python -m pytest -q tests/client/test_battle_timeline.py
python -m pytest -q tests/client/test_panel.py tests/sim
python -m pytest -q
```

合成测试覆盖嵌套战报、多份战报、未知版本、结构错误、循环引用、跨队同 ID、多目标、缺帧、外层截断、离线入口和管理员采集错误。它们证明工具的约定行为，不替代与真实游戏播放逐次对照。
