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

## 验证方式

```powershell
python -m pytest -q tests/client/test_battle_report.py tests/client/test_battle_report_main.py
python -m pytest -q
```

合成测试覆盖嵌套战报、多份战报、未知版本、结构错误、循环引用、跨队同 ID、多目标、缺帧、外层截断、离线入口和管理员采集错误。它们证明工具的约定行为，不替代与真实游戏播放逐次对照。
