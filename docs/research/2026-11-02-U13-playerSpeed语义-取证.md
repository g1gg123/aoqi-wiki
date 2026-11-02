# U13 · `or.team[].players[].sp`（playerSpeed）语义取证

日期：2026-11-02。范围：只读 `tmp/decompiled/{battle,interfaces,battleconfig}`（FFDec 26.4.0 反编译，见 `docs/research/2026-11-01-战斗SWF源码索引.md`）+ 95 场既有 `output/` 输入与 inspection。**未改任何产品代码**（`aoqi_sim/`、`plugins/`、`tests/`、`web/`、`engine.py`），探针与产物都在 `tmp/`（gitignore），见 §5。

路径前缀：`B:` = `tmp/decompiled/battle/scripts/mmo/`、`I:` = `tmp/decompiled/interfaces/scripts/mmo/`、`C:` = `tmp/decompiled/battleconfig/scripts/mmo/`。

---

## 0. 一页结论

| # | 问题 | 结论 | 置信度 |
| --- | --- | --- | --- |
| 1 | `sp` 的赋值点 | 全库只有 **5 行**，全在 `I:battle/data/PlayerInfo.as`（字段 `:33`、构造 `:68`、解析 `:92`、getter `:180-183`）；协议里 `sp` 来自 `or.team[].players[].sp` | 已确认 |
| 2 | `sp` 的读取点 | **0 处**。`battle` / `interfaces` / `battleconfig` 三棵 AS3 树里 `playerSpeed` 只出现在 `PlayerInfo.as` 的定义处，没有任何调用方 | 已确认 |
| 3 | 客户端靠它决定先手吗 | **不靠**。客户端不做任何出手排序：`BattleSyncManager.run()` 按服务端给的记录顺序逐条取出播放，`RoundQueue` 只是把服务端 `seqa`/`seqb` 原样存下来，`BattleFlowManager` 只负责把战线喂进去 | 已确认 |
| 4 | `sp` 到底是什么 | **玩家层的「全队速度总和」**（服务端算好的静态值，一进战场就不再变）。判据：与「参与先手的单位速度之和」对照，123 个「输入干净」的队×场里 **113 个严格相等**、3 个差 −1、4 个差 −1521（输入多带了一只 1521 速度的单位）、3 个差 +15/+25/+30（面板是估算）；190 个 `sp` 全是整数（184–9463）。**不是「本大回合先手方」标记** | 已确认（数据） |
| 5 | `sp` 高队 = 首手方吗 | **是，0 反例**：95 场 1855 个大回合里，扣除 3 个 `sp` 平手回合后，**1852/1852** 个大回合「该回合第一条记录的阵营 = `sp` 高队」；并且 **95/95 场的首手方整场恒定**（与 `sp` 是静态值、与引擎「先手方整场不变」的假设都一致）。用「首条**技能**记录」口径则 1825/1852，27 个错位全部可归因（26 个 [抢占先机] 立即回合 + 1 个 csn 异常场） | 已确认（数据） |
| 6 | 是「语义相等」吗 | **不是**。`sp` 是「速度」，先手是「规则」：`sp` 高的一方先手。客户端只能证到「`sp` 是全队速度」，证不到服务端的排序实现（客户端根本不排序） | — |
| 7 | 对 `first_side` 可做什么 | **不要把 `sp` 当判定源**（那是拿战报自证）。可以用它当**数据质量告警**：`first_side` 的 59 条失分**全部**落在 12 场「`sp` 顶 ≠ 输入口径顶」的场次里，其余 83 场 **740/740 全对** | 已确认（数据） |

**一句话**：`sp` 是「全队速度」而不是「先手标记」；先手是服务端按它排序的结果，客户端零参与。现有 `first_side` 的失分不是规则错，而是**输入的速度面板与真实队伍不符**——用 `sp` 一照就能照出来（12 场、59 条全中）。

---

## 1. 官方 AS3 取证

### 1.1 赋值点（5 行，全在 `PlayerInfo`）

| 位置 | 原文 | 说明 | 置信度 |
| --- | --- | --- | --- |
| `I:battle/data/PlayerInfo.as:33` | `private var _nPlayerSpeed:int;` | 存档字段，`int` | 已确认 |
| `:68` | `this._nPlayerSpeed = param7;` | 构造函数第 7 个参数 | 已确认 |
| `:92` | `var _loc5_:int = int(param1.sp);` | 从 `or.team[].players[].sp` 读，`int()` 截断 | 已确认 |
| `:99` | `... = new PlayerInfo(_loc2_,_loc3_,_loc6_,_loc7_,_loc8_,_loc4_,_loc5_,_loc9_,_loc10_,_loc11_)` | `_loc5_`（=sp）作为第 7 参数传入 | 已确认 |
| `:180-183` | `public function get playerSpeed() : int { return this._nPlayerSpeed; }` | 唯一出口 | 已确认 |

上游链路：`I:battle/data/BattleInfo.as:23-36`（`or` → `team[]`）→ `I:battle/data/TeamInfo.as:19-31`（`team` → `players[]`）→ `PlayerInfo.parseServerResponce`。

### 1.2 读取点：0 处

```powershell
Get-ChildItem tmp\decompiled\interfaces,tmp\decompiled\battle,tmp\decompiled\battleconfig -Recurse -Filter *.as |
  Select-String -Pattern 'playerSpeed'
# → 只有 interfaces\...\battle\data\PlayerInfo.as:180,182 两行（定义 + 返回）
```

| 检查对象 | 结果 | 置信度 |
| --- | --- | --- |
| `playerSpeed` 的调用方 | 0（三棵 AS3 树全覆盖） | 已确认 |
| `_nPlayerSpeed` 的其它写入 | 0（只有构造 `:68`） | 已确认 |
| 与「速度/排序」沾边的其它位置 | `StartBattleFlowCommand.as:280` 是**弹幕播放速度**；`EvolutionPanel.as:225,246` 是**结算面板**的进化前后宠物速度；`SkillNumResult.as:259,452-453` 是**批次号排序**。除这三类（播放倍速 / 结算面板 / 批次号）外，battle 树里没有任何速度读取点 | 已确认 |
| 统计意义 | 这个字段在战斗里「只存不用」——连显示都没有 | 已确认 |

### 1.3 客户端根本不决定出手顺序

| 位置 | 原文要点 | 结论 | 置信度 |
| --- | --- | --- | --- |
| `B:battle/entity/BattleSyncManager.as:106-130` | `run()` 遍历各条战线，每条战线 `roundResults.shift()` 取**一条**记录 → `handleRoundResult` | 播放顺序 = 服务端记录顺序，客户端不比较速度 | 已确认 |
| `B:battle/entity/BattleSyncManager.as:83-104, 111-130` | `insertBattleUnit` 按 `battleLineIndex` 放战线；`run` 里一条战线取一条 | 无「哪方先手」的计算 | 已确认 |
| `I:battle/data/RoundQueue.as:23-37` | `parseServerResponseNext`：`seqa` → `_arrLeft`、`seqb` → `_arrRight`，**原样存** | 队列也是服务端给的 | 已确认 |
| `B:battle/entity/BattleFlowManager.as:60-95` | 只把 `_battleFlow.battleUnits` 依次 `insertBattleUnit`，然后 `run()` | 无排序逻辑 | 已确认 |
| 战报结构佐证 | 95 场里 `fr` 都是 4 条战线槽位，**记录全在 `fr[0].rl`**（例：455 条），其余槽位为空 → 实际只有一条顺序流 | 播放顺序 = `fr[0].rl` 的服务端顺序 | 已确认（数据） |

### 1.4 易混点（不是这个字段）

| 位置 | 是什么 | 与本字段的关系 | 置信度 |
| --- | --- | --- | --- |
| `B:battle/resultpanel/EvolutionPanel.as:68-246` | 结算面板「进化前后」的速度文本（`_expInfo.orgPetInfo.speed`） | 宠物数据里的 speed，与 `playerSpeed` 无关 | 已确认 |
| `B:battle/command/playbattle/StartBattleFlowCommand.as:280` | `playSpeed`（弹幕/播放倍速） | 无关 | 已确认 |
| `PetBattlePropertyType.as:32-172`（`interfaces/.../pet/battle/`） | 速度种族/个体/学习/装备等**养成属性**分类 | 面板速度的构成，不是协议字段 | 已确认 |

---

## 2. 战报实测（95 场）

### 2.1 口径定义（本文用两套，别混）

| 口径 | 定义 | 用途 |
| --- | --- | --- |
| **A（本文主口径）** | 大回合 = `rl[].csn` 变化；**首手方 = 该大回合第一条记录（任意 kind，含 `representer_event`）的阵营**（`cti`） | 问「服务端把哪一方排在前面」 |
| **B（现有 `first_side` 口径）** | 只看 `kind == "skill"` 且有 `source` 的记录，取该大回合第一条技能记录 | 与 `aoqi_sim/replay.py:1570-1620` 对齐 |

两套口径的差别只在「大回合首条记录是代表事件、且首条技能记录属于另一方的额外回合」时出现。

### 2.2 主结果（口径 A）

| 项 | 数值 | 证据 |
| --- | --- | --- |
| 场次 | 95 | `tmp/u13_first.json` → `stats.battles` |
| 大回合数（csn 变化计） | **1855** | `stats.rounds` |
| `sp` 平手（无顶队）的大回合 | 3（来自 1 场：`f21-f3-c`，1559/1559） | `stats.skipped_tie` |
| 可比大回合 | **1852** | `stats.comparable` |
| 首条记录阵营 = `sp` 高队 | **1852 / 1852（100%）** | `stats.any_match` / `any_miss = 0` |
| 反例 | **0** | `tmp/u13_first.json` → `mismatch: []` |
| **先手方是否一场内变化** | **95/95 场恒定**（按口径 A，没有任何一场的首手方在回合间变化） | `tmp/u13_const.py`（§5 第 9 条） |

> 也就是说：**「先手方」是整场恒定的一个值**，与 `sp` 是静态值一致，也与引擎现有假设一致（`engine.py:664`「先手方在第一个大回合按全员速度决定，整场不变」）。之前观察到的「7 场首手方变化」是用「首条**技能**记录」口径造成的假象（[抢占先机] 立即回合），口径 A 下**一场都没有**。

### 2.3 口径 B 的 27 个错位（可全部归因）

| 归因 | 条数 | 说明 | 证据 |
| --- | --- | --- | --- |
| `[抢占先机]` 立即回合排在队首 | **26** | 该回合首条记录是持有者的立即回合（代表事件队 = `sp` 顶队，首条**技能**记录却是对方），引擎侧 `preempt` 标记全为真 | `tmp/u13_exceptions.json` |
| csn 异常（全场 `csn=1`） | **1** | `new-10-07-青年秩序`：21 条技能记录全部 `csn=1`，唯一「大回合」的首条记录队 1（`sp` 顶）而首条技能记录队 0 | 同上 + `tmp/u13_raw.json` → `bad_csn` |
| 未解释 | **0** | — | — |

> 即：口径 B 的 27 个「不符」没有一个是「`sp` 高队却没先手」的真实反例，全部是**参考值取哪条记录**的问题 + 1 个 csn 坏数据。

### 2.4 `sp` 到底是什么：与「全队速度之和」逐场对照

口径：`aoqi_sim/lineup.team_speed_detail`（**与引擎判先手完全同一谓词**：参与先手的单位 = `relation.kind ∈ TEAM_SPEED_KINDS` 且存活；契约/召唤/神使/异灵不计，克隆计入，见 `aoqi_sim/lineup.py:1449-1499`、`rules/order.py:13-20`、`engine.py:665-668`）。

| 子集 | 队×场 | 结果 | 说明 |
| --- | --- | --- | --- |
| **输入干净**（输入单位数 = 战报 `cts` 数、无缺速度、无 0 速） | **123** | **113 严格相等**；3 个差 −1；4 个差 **−1521**；3 个差 +15/+25/+30 | `tmp/u13_probe.json` + 本次 clean 过滤脚本（§5 第 5 条） |
| 其余（有未知速度/单位数不符/0 速白板） | 67 | 差很大 | 全部是输入缺单位或面板是估算（白板 0 速、对手重建只 1 只） |
| 全量（190 个 `sp` 值） | 190 | 全是整数，范围 184–9463 | `tmp/u13_probe.json` |

对 10 个「不相等」的干净队×场逐个解释：

| 场次 | 队 | `sp` | 面板和 | 差 | 解释 |
| --- | --- | --- | --- | --- | --- |
| `new-10-05-nmn-vs-sbn` / `尼莫妮vs女帝`(0) / `女帝`(1) | 0/1 | 9197 / 9197 / 9367 | 9198 / 9198 / 9368 | −1 | 服务端取整（面板是整数，真实值带小数） |
| `new-10-07-qiji+yisa` | 0 | 9356 | 10877 | −1521 | 输入多带一只 1521 速度的单位 |
| `new-10-09-A1-2` | 0 | 1519 | 3040 | −1521 | 两只 1520 的单位里只有一只真的入场 |
| `e21-e11-a` / `e21-e11-b` | 0 | 4519 / 4588 | 6040 / 6109 | −1521 | 同上（多一只 1521） |
| `new-10-07-青年秩序` | 1 | 9419 | 9404 | +15 | 面板是估算 |
| `e21-e8` | 0 | 6078 | 6053 | +25 | 同上 |
| `f21-e14-e15` | 0 | 9444 | 9414 | +30 | 同上 |

> 结论：**`sp` 就是「全队速度」这个量**（服务端算、带取整），不是别的编码。

### 2.5 平手与 tiebreak（1 个样本）

| 项 | 值 | 证据 |
| --- | --- | --- |
| 平手场次 | `f21-f3-c`（双方 1559/1559，阵容完全相同：7580+7573） | `tmp/u13_probe.json` |
| 战报首手方 | 3 个回合全是队 0 | `tmp/u13_first.json` |
| 该场 challenger | `scene.challenger = 0` | 输入 JSON |
| 引擎结果 | `first_side` 检查 1/1（另 2 个回合被跳过）；replay 的观察里引擎 3/3 与战报一致（引擎的 tiebreak 是「平手挑战方先手」，`rules/order.py:18-19`） | `tmp/t22_after.json`；`tmp/u13_probe.json` → `engine_matched=3` |

只能记作「与平手→挑战方先手**相容**」，1 场 3 回合**不足以定论**（见 §4 U1）。

### 2.6 与 `first_side` 基线的关系（59 条失分全部可归因）

基线（`tmp/t22_after.json`）：`first_side` **740/799**，跳过 1056 = 「有主体单位缺少速度面板」1020 + 「首条是[抢占先机]」36。

把 95 场按「`sp` 顶队 vs 输入口径（全队速度面板之和）顶队」分类：

| 类别 | 场次 | `first_side` 一致/检验 |
| --- | --- | --- |
| `sp` 顶 = 输入口径顶 | **83** | **740 / 740（全对）** |
| `sp` 顶 ≠ 输入口径顶 | **12** | **0 / 59（全错）** |
| `sp` 平手（无顶队） | 1（`f21-f3-c`） | 1 / 1（引擎按挑战方先手，恰好对上） |

12 场分歧场（`sp` 顶 ≠ 面板顶）与各自的 `first_side`：

| 场次 | `sp`（队0/队1） | 面板和（队0/队1） | `first_side` |
| --- | --- | --- | --- |
| `l3fin-s1-1` | 1805 / 1618 | 1590 / 1618 | 0/4 |
| `l3fin-s1-3` | 1863 / 1618 | 1590 / 1618 | 0/5 |
| `l3nr-b1-1` | 1760 / 1488 | 1487 / 1488 | 0/10 |
| `l3nr-b1-2` | 1752 / 1488 | 1487 / 1488 | 0/11 |
| `l3nr-b1-3` | 1764 / 1488 | 1487 / 1488 | 0/11 |
| `new-10-06-longhuangars+神攻-vs-vspl` | 2668 / 1498 | 1492 / 1498 | 0/0（全被跳过） |
| `new-10-06-xym-vs-xly+垫子` | 1618 / 2520 | 1618 / 1486 | 0/3 |
| `new-10-06-xym-vs-xly+2垫子` | 3135 / 3838 | 3135 / 1486 | 0/2 |
| `new-10-06-xym-vs-xly+2垫子（2）` | 3135 / 3972 | 3135 / 1486 | 0/0 |
| `new-10-06-xym-vs-xly+3垫子` | 3135 / 4956 | 3135 / 1486 | 0/1 |
| `new-10-09-A1-2` | 1519 / 1755 | 3040 / 1486 | 0/0 |
| `trial-28-c` | 3205 / 3329 | 3205 / 3112 | 0/12 |
| （平手）`f21-f3-c` | 1559 / 1559 | 1559 / 1559 | 1/1 |

> 读法：**引擎的先手规则（全队速度和，高者先手）本身没错**；错的是这 12 场的**输入**——多带了没入场的单位、或把对手面板估成了白板。`sp` 正好是照出这类输入问题的现成镜子。

---

## 3. 最小改动方案（只写，不实施）

前提：**`sp` 的语义不是「先手方」，所以任务书里「若语义相等就改 first_side 数据源」这一支不成立**。下面三个方案按推荐度排列，都只动 `aoqi_sim/replay.py`（不动 `engine.py`）。

### 方案 A（推荐）：把 `sp` 当「输入速度面板」的数据质量告警

| 项 | 内容 |
| --- | --- |
| 做什么 | 在每个大回合开始的 `first_side` 分支里，比较「战报 `sp` 顶队」与「引擎算出的全队速度顶队」；不一致时写一条诊断（记录号 + 两队 `sp`/面板和 + 可能原因），并给该场的 `first_side` 打一个可查询的标记（例如 `speed_input_mismatch: true`），**判定本身不改** |
| 改动点 | `aoqi_sim/replay.py:1590-1620`（`begin_round` 之后、`checks["first_side"]` 之前）；复用现成的 `_sp_observation` 与 `eng` 的 `speed` 求和（`engine.py:665-668` 已有同口径） |
| 预期收益 | 12 场分歧会被标记（另 1 场 `sp` 平手单独标注「无法判顶队」）；**59 条 `first_side` 失分 100% 落在被标记的场次里**，其余 83 场 740/740 干净——页面/回归里一眼能分开「规则错」与「输入错」 |
| 门禁影响 | 一致项**零变化**（只加诊断字段）；`replay.json` 多一个字段，前端可选展示 |
| 风险 | 低。唯一要注意的是 `eng` 的速度求和用的是「存活单位」，大回合开始时如果已经有单位阵亡，面板和会小于 `sp`（`sp` 是开战值）——所以比较时要么取开战快照，要么只在第 1 大回合比较（建议后者，实现更小） |

### 方案 B（不建议）：把 `sp` 当 `first_side` 的判定源

| 项 | 内容 |
| --- | --- |
| 做什么 | 在「有主体单位缺少速度面板」时，用 `_sp_first(battle["team_speeds"])` 代替 `eng.begin_round` 的结果，把 1020 条跳过变成可判定 |
| 预期数字 | 覆盖率 799 → 约 1819；一致率会接近 100%（本次口径 A 是 1852/1852） |
| 为什么不做 | 这是**拿战报里的 `sp` 去预测战报里的出手顺序**，等于把「引擎先手模型」的检查换成「`sp` 与战报的一致性」检查——分子涨了，但测的东西没了。与交接文档 §6.3 记的「同步量进预测有自证风险」是同一类问题 |
| 如果一定要做 | 必须**新开一个模块键**（如 `first_side_sp`）并明确标注「相关性观察，不计入 `first_side`」，绝不能顶替 `first_side` 的分母 |

### 方案 C（可选）：参考值口径从「首条技能记录」改成「首条记录」

| 项 | 内容 |
| --- | --- |
| 做什么 | 大回合首手方的**参考值**改成「该大回合第一条记录（含 `representer_event`）的阵营」；`sp` 顶与之一致 1852/1852（口径 A） |
| 改动点 | `aoqi_sim/replay.py:1551-1553`（目前代表事件在 `round_start` 之前就被 `continue` 掉）+ `:1570-1620` 的 `round_start` 处理 |
| 预期收益 | 27 个「口径 B 错位」回合（26 抢占先机 + 1 csn 异常）从「跳过/错判」变成「可判定且正确」；`first_side` 分母 +27 左右 |
| 风险 | **中**。`round_start` 这一段同时负责 `end_turn_with_psychic_check`、`eng.end_round()`、`begin_turn`、`preempt_round` 的建立——把代表事件提到这里会改变回合边界归属，可能牵动 `psychic_trigger` / `turn_side` / 通灵回合末结算。**建议单独开一轮评估，不与本轮合并** |

---

## 4. 明确未确认项

| # | 未确认点 | 卡点 | 怎么定 |
| --- | --- | --- | --- |
| U1 | `sp` 平手时谁先手 | 只有 1 场（`f21-f3-c`，3 回合都是队 0 先手，challenger=0）——与「平手→挑战方先手」相容，但 1 个样本定不了 | 找更多 `sp` 完全相等的战报（双方同阵容对打），看是否总是挑战方先手 |
| U2 | `sp` 是否包含神使/异灵/克隆 | 干净样本里 113/123 严格等于「`TEAM_SPEED_KINDS` 之和」（该口径**不含**契约/召唤/神使/异灵、**含**克隆）；神使/异灵在开战就在场但速度贡献无法单独分离 | 找带神使/异灵且其它单位速度已知的场次，看 `sp` 是否多出那一份 |
| U3 | 那 3 个 −1 从哪来 | 面板是整数、`sp` 也是整数；可能是服务端按精确值求和后取整，或面板取整方向不同 | 只能靠服务端口径/更多样本；**不影响结论**（差 1 不改变顶队判断，除非两队差 1） |
| U4 | `new-10-07-青年秩序` 的 csn 为什么全是 1 | 21 条技能记录 `csn` 全为 1（其余场次正常递增），是战报本身的坏数据或特殊场景 | 抓同场景新战报对照；本轮按「csn 坏数据」排除 |
| U5 | 是否有别的 SWF（UI/大厅）显示 `sp` | 本次只导出三个 SWF（battle/interfaces/battleconfig），三者都没有读取点 | 若要彻底确认「界面不显示」，需导出 UI 侧 SWF 再 grep |
| U6 | `sp` 会不会在战斗中途变化 | 它只在开战包 `or` 里出现一次，战报没有更新它的字段 | 结构上没有更新通道 → 视为静态（数据也无法反驳） |

---

## 5. 复现

```powershell
# 1) sp 全库读取点（应只命中 PlayerInfo 的定义）
Get-ChildItem tmp\decompiled\battle,tmp\decompiled\interfaces,tmp\decompiled\battleconfig -Recurse -Filter *.as |
  Select-String -Pattern 'playerSpeed|_nPlayerSpeed'

# 2) 客户端播放入口（无排序）
Select-String -Path tmp\decompiled\battle\scripts\mmo\battle\entity\BattleSyncManager.as -Pattern 'roundResults.shift|insertBattleUnit'
Select-String -Path tmp\decompiled\interfaces\scripts\mmo\interfaces\battle\data\RoundQueue.as -Pattern 'seqa|seqb'

# 3) 95 场 sp ↔ 首手方（口径 A/B、平手场、反例归因）→ tmp/u13_first.json
python tmp\u13_first.py u13_first

# 4) 原始口径重算（含 csn 健康检查）→ tmp/u13_raw.json
python tmp\u13_raw.py u13_raw

# 5) sp ↔ 全队速度面板（引擎同一谓词）→ tmp/u13_teamspeed.json
python tmp\u13_teamspeed.py u13_teamspeed

# 6) 27 个错位逐个标注 [抢占先机] / csn → tmp/u13_exceptions.json
python tmp\u13_attr.py

# 7) replay 的 first_side_observations 与逐回合明细
python tmp\u13_probe.py u13_probe
python tmp\u13_rounds.py l3fin-s1-1 e21-e5

# 8) sp 顶 vs 面板顶 的分歧场次与各自 first_side 失分（§2.6 的交叉表）
python tmp\u13_which2.py

# 9) 先手方是否一场恒定（§2.2 最后一行）
python tmp\u13_const.py

# 10) 把本文所有数字一次性复核（读上面几步的产物）
python tmp\u13_verify.py
```

本轮只读，未改任何产品代码、未提交。脚本：`tmp/u13_probe.py`、`tmp/u13_raw.py`、`tmp/u13_first.py`、`tmp/u13_teamspeed.py`、`tmp/u13_attr.py`、`tmp/u13_rounds.py`、`tmp/u13_which2.py`、`tmp/u13_const.py`；产物：`tmp/u13_probe.json`、`tmp/u13_raw.json`、`tmp/u13_first.json`、`tmp/u13_teamspeed.json`、`tmp/u13_exceptions.json`。

---

## 附录 A. 关键 AS3 原文片段（逐字）

> 省略处用 `...` 标出，其余逐字照抄。

### A1 `sp` 的全部 5 行

```
I:battle/data/PlayerInfo.as:33
      private var _nPlayerSpeed:int;

I:battle/data/PlayerInfo.as:68
         this._nPlayerSpeed = param7;

I:battle/data/PlayerInfo.as:89-99
         var _loc2_:int = int(param1.id);
         var _loc3_:String = param1.name;
         var _loc4_:int = int(param1.fp);
         var _loc5_:int = int(param1.sp);
         var _loc6_:int = int(param1.fm);
         ...
         var _loc12_:PlayerInfo = new PlayerInfo(_loc2_,_loc3_,_loc6_,_loc7_,_loc8_,_loc4_,_loc5_,_loc9_,_loc10_,_loc11_);

I:battle/data/PlayerInfo.as:180-183
      public function get playerSpeed() : int
      {
         return this._nPlayerSpeed;
      }
```

### A2 客户端按服务端顺序播（无排序）

```
B:battle/entity/BattleSyncManager.as:106-130
      public function run() : void
      {
         ...
         var _loc1_:int = 0;
         while(_loc1_ < FormationConsts.MAX_ROW_COUNT)
         {
            _loc2_ = this._arrBattleLines[_loc1_];
            if(_loc2_ != null && _loc2_.roundResults.length > 0)
            {
               _loc3_ = _loc2_.roundResults.shift();
               this.checkInjection(_loc3_);
            }
            _loc1_++;
         }
      }
```

```
I:battle/data/RoundQueue.as:23-37
      public static function parseServerResponseNext(param1:Object, param2:RoundQueue = null) : RoundQueue
      {
         var _loc3_:RoundQueue = param2 != null ? param2.inherit() : new RoundQueue();
         if(param1.hasOwnProperty("seqa"))
         {
            _loc3_._arrLeft = param1["seqa"];
            _loc3_._diffLeft = true;
         }
         if(param1.hasOwnProperty("seqb"))
         {
            _loc3_._arrRight = param1["seqb"];
            _loc3_._diffRight = true;
         }
         return _loc3_;
      }
```

### A3 引擎侧「先手 = 全队速度和」的同一口径（对照用）

```
aoqi_sim/rules/order.py:13-20
def first_side(speed_sum, rule, challenger):
    """speed_sum：{阵营: 全员速度}。相等时挑战方先手。"""
    if rule == "challenger":
        return challenger
    a, b = speed_sum.get(0, 0), speed_sum.get(1, 0)
    if a == b:
        return challenger
    return 0 if a > b else 1
```

```
aoqi_sim/engine.py:664-670
        if self.first_team is None:              # 先手方在第一个大回合按全员速度决定，整场不变（2 种阵容配置实测）
            speed = {t: sum(u.speed or 0 for u in self.units.values()
                            if u.team == t and u.alive
                            and (u.spec["relation"] or {}).get("kind") in (None, "克隆")) for t in (0, 1)}
            self.first_team = first_side(speed, self.rules["first"], self.input["scene"]["challenger"])
        first = self.first_team
        self.queue.start_round(queue_members(self.units.values()), self.rules["order"], first)
```

---

## 附录 B. 两套口径的差别（数字对照）

| 口径 | 大回合总数 | 可比 | 一致 | 不一致的归属 |
| --- | --- | --- | --- | --- |
| A：首条记录（含代表事件） | 1855 | **1852** | **1852** | 0 |
| B：首条技能记录 | 1855 | 1852 | 1825 | 26 [抢占先机] + 1 csn 异常 |
| replay 的 `first_side_observations`（会跳过出手者不在输入的记录） | — | 1798 | 1797 | 1（同 csn 异常场） |

> 三套口径的结论一致：**没有「`sp` 高队却没先手」的真实反例**。差异只来自「取哪条记录当参考值」和「重放跳过哪些记录」。
