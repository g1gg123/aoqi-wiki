# 通用子句翻译第 1 批实施计划

> **执行说明：** 本计划由当前会话内执行；每项先写失败测试、确认失败原因，再实现并复测。用户明确要求不提交，因此计划不包含提交步骤。

**目标：** 按 `docs/research/2026-10-07-通用翻译第1批规格.md` 为分档子句、暴击蓄力、额外出手、毁灭伤害、气势与格挡对象、灵盾回血组合和指定目标补充通用翻译及必要引擎行为。

**架构：** 保留 `clauses.translate` / `translate_partial` 的公共入口和未知片段保留机制，在翻译器中识别条件表头、分档和并列动作。只在引擎缺少明确通用语义时增加条件、选择器或状态结算；不增加精灵专属插件或 raceId 分支。

**技术栈：** Python 3.8、pytest、现有 `aoqi_sim` 插件与战斗引擎。

---

## 文件职责

- 新建 `tests/sim/test_clause_batch1.py`：规格中的合成原句和本批新增引擎行为回归测试。
- 修改 `aoqi_sim/clauses.py`：分档句、状态、对象、组合积木、限制括号与部分翻译。
- 按测试暴露的缺口修改 `aoqi_sim/assemble.py`：让分档表头上下文可以跨拆分子句保留，并为精灵超杀分档传递当前技能来源。
- 修改 `aoqi_sim/plugins.py`：注册并校验新增条件、选择器，运行时匹配条件与选择目标。
- 修改 `aoqi_sim/engine.py`：暴击蓄力消耗与暴击率读取、同一死亡单位仅计一次、毁灭伤害分摊，以及可能需要的阵营周期状态处理。
- 仅在需要时修改 `aoqi_sim/effects.py`、`aoqi_sim/status.py` 或 `aoqi_sim/rules/__init__.py`：为新的积木字段/状态行为提供验证与结算，并登记规则状态。
- 只有当翻译覆盖率旧断言因本批新增通用覆盖而变化时，更新对应旧测试并逐项记录原因。

## 任务 1：建立合成规格测试

**文件：** 新建 `tests/sim/test_clause_batch1.py`。

- [ ] 用 `pytest.mark.parametrize` 收录规格中每一条原文，按装配时使用的 `source` 调用 `translate`；可部分翻译的句子调用 `translate_partial`。检查插件能通过 `load_plugin`，并核对触发时机、条件、选择器、积木、次数限制和剩余原文。
- [ ] 为 `owner.actions_round_eq` 与 `owner.base_crit_gte` 写插件条件匹配行为测试；用真实 `Engine` 和合成单位验证本回合计数（含当前出手）与基础面板暴击率边界。
- [ ] 为选择器写行为测试，覆盖存活过滤、按当前生命排序、同行/同站位关系、排除自身、身后相邻与敌方首位。
- [ ] 为毁灭伤害合计平分、暴击蓄力多份取最高且逐次消耗、轮回灵力按每个单位首次死亡计数写引擎行为测试。
- [ ] 运行 `python -m pytest -q tests/sim/test_clause_batch1.py`，确认失败来自尚未实现的句式或行为，而非测试构造错误。

示例断言使用真实翻译入口并检查插件形状：

```python
plugin = translate("出手后，获得2次[连携]", "ultimate", "子句:测试")
assert plugin is not None
trigger = plugin["triggers"][0]
assert trigger["when"] == "出手结算后"
assert trigger["do"] == [{"effect": "额外出手", "kind": "连携", "times": 2}]
```

## 任务 2：分档表头、条件与状态翻译

**文件：** 修改 `aoqi_sim/clauses.py`、`aoqi_sim/assemble.py`、`aoqi_sim/plugins.py`、`aoqi_sim/engine.py`、`tests/sim/test_clause_batch1.py`。

- [ ] 增加分档翻译：`第N次` 生成等值条件，`第N次及以上` / `第N次及以后` / `N层以上` 生成大于等于条件；承接已拆行的表头上下文。档内显式时机优先于表头时机。
- [ ] 超杀次数分档使用 `owner.actions_round_eq` 的 `skill_kind: "ultimate"` 过滤；通用出手次数不带种类过滤。若档位用状态层数，输出 `owner.status_stacks_gte` 或当前计数条件的既有等价形式。
- [ ] 实现 `owner.actions_round_eq` 校验与匹配，并确保「出手前」比较包含当前行动、「出手后」读取已完成的计数；不改变既有 `owner.actions_round_gte` 的历史含义。
- [ ] 实现 `owner.base_crit_gte`，只读开战面板 `owner.panel["暴击率"]`，不把战斗中增益并入“基础”值。
- [ ] 登记 `[暴击蓄力·X%]` 与 `[广域打击·N]` 状态解析；连击/连携的 `times` 保持原有额外出手积木协议。
- [ ] 按红灯测试增加暴击蓄力运行时逻辑：每次出手最多消耗一份，选择数值最高的一份作为本次暴击率加成；通过状态持续/次数逻辑逐次消耗。
- [ ] 为未支持的 `[战意]`、强化条件等留下对应档位或片段，不将未知语义强行映射。

## 任务 3：毁灭伤害与目标选择

**文件：** 修改 `aoqi_sim/clauses.py`、`aoqi_sim/plugins.py`、`aoqi_sim/effects.py`、`aoqi_sim/engine.py`、`tests/sim/test_clause_batch1.py`。

- [ ] 注册新选择器：敌阵当前生命最低 K 位存活单位、目标所在横排敌方存活单位、敌阵首位、目标身后相邻一位、敌阵同行前 K 位、与持有者同站位的敌方存活单位、己方同行（不含自身）生命最低一位。
- [ ] 扩充毁灭伤害语法；指定多目标“合计受到”时以实际选中人数平分倍率，使双攻项与破击加伤都按同一比例缩放。单目标原有译法不变。
- [ ] 对“移除/降低 N 点[格挡之力]”统一翻译为负向计数积木；按既有 `cost` 与触发限制解析器处理抵抗之力和 `per_round`。
- [ ] 对“攻击后”沿用 `受击后` 时机和 `actor.is_owner` 约束；只有明确的出手后句仍按 `出手结算后`。
- [ ] 跑新增的翻译形状和行为测试，再跑 `tests/sim/test_destroy_rate.py`、`tests/sim/test_plugins.py`。

## 任务 4：灵盾、回血、计数与组合动作

**文件：** 修改 `aoqi_sim/clauses.py`、`aoqi_sim/assemble.py`、必要的 `aoqi_sim/effects.py` / `aoqi_sim/engine.py`、`tests/sim/test_clause_batch1.py`。

- [ ] 扩展灵盾与回血的两种基础生命百分比词序，以及“灵盾值/灵盾”变体。
- [ ] 支持“、”“与”“和”组合中不同积木共用末尾括号次数限制；逐项自带限制时只对语义范围明确的项应用限制。
- [ ] `[集中·全体]` 的低生命移除说明按永久效果翻译，并在插件 `note` 标明该说明未建模；其他未知状态保留原片段。
- [ ] 支持降低己阵/敌阵阵营资源的通用动作，按完整回合结束周期发放并解析持续时间和触发次数；轮回灵力在 `首次死亡` 时对持有者计数，每个死亡单位仅触发一次。
- [ ] 对死亡复生对象等暂不支持的宾语使用 `translate_partial` 留下原文，同时保留同一子句中可明确翻译的其他效果。
- [ ] 检查 `assemble_unit` 对已拆分子句、分档上下文和含前置时机的动作片段的调用方式，补测试确保装配输出保持原始子句来源且未知片段进入未建模列表。

## 任务 5：全量回归与差异盘点

**文件：** 按实际变化补充 `tests/sim/test_clause_batch1.py`；必要时更新具体旧测试。

- [ ] 运行新增批次测试及相关子集：`python -m pytest -q tests/sim/test_clause_batch1.py tests/sim/test_clauses.py tests/sim/test_assemble.py tests/sim/test_conditions.py tests/sim/test_plugins.py tests/sim/test_destroy_rate.py`。
- [ ] 若失败，先读完整断言与调用链，定位数据流根因，再添加针对性的失败测试后修复；不通过删断言规避失败。
- [ ] 对每一条规格原文列出整句翻译、部分翻译和遗留片段，说明原因；逐条列明更新的旧断言，以及实现中对规格的任何简化。
- [ ] 最后运行验收命令 `python -m pytest -q`；若出现规格提到的偶发 Windows access violation 或随机类型错误，记录首次输出并按规格重跑一次。

## 自审

- 六组规格均由任务 1 覆盖；相应通用解析和行为分别在任务 2–4 实现。
- 轮回灵力首次死亡行为由任务 4 与任务 1 的引擎行为测试覆盖。
- 文件、命令、类型约束和不提交要求均已写明；不读取 `capture/`、`output/`，不使用网络。
