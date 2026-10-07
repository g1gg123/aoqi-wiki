# 闪避建模实施计划

> **For agentic workers:** 依此计划逐项执行；每组先写合成测试、确认失败，再实现并复验。不提交。

**Goal:** 将闪避率、闪避灵力、重放诊断、子句翻译与通灵收集接入现有战斗引擎。

**Architecture:** `Judge` 负责基于命中/闪避修正算概率，`Engine.strike` 在免疫与格挡前裁决闪避并共享受击后时机；完整回合开始前衰减阵营资源。重放注入战报闪避并用回调核对概率下限。子句翻译与通灵运行时沿用现有插件和阵营资源接口。

**Tech Stack:** Python 3.8、pytest、现有战斗引擎与 JSON 插件。

---

### Task 1: 判定与引擎闪避

**Files:** `tests/sim/test_dodge.py`, `tests/sim/test_rules.py`（只在新增返回字段导致精确相等断言过时时更新）, `aoqi_sim/rules/judge.py`, `aoqi_sim/engine.py`, `aoqi_sim/mods.py`

- [ ] 覆盖概率、注入、零概率不耗随机数、终湮必中、毁灭伤害绕过闪避、状态与阵营加成、相邻联袂规则、闪避后事件/资源/受击计数。
- [ ] 在 `strike` 的「攻击前」后判定；闪避绕过伤害/格挡/免疫兑换且正常递减受击状态与触发「受击后」。
- [ ] 在 `begin_turn(side)` 扣减 `max(400, floor(value*0.5))`，并由自由模式与重放在每个完整回合开始调用。

### Task 2: 重放注入与诊断

**Files:** `tests/sim/test_dodge.py`, `aoqi_sim/replay.py`, `aoqi_sim/engine.py`

- [ ] 合成 `isse=True, ishit=False, isIm=False` fighter 记录成为一段 0 伤害闪避并注入 `judgments.dodge`。
- [ ] 新增闪避概率检查；闪避段跳过伤害和格挡检查并记录「闪避」，保持原检查 `checked/matched` 基线不变。

### Task 3: 子句翻译与条件

**Files:** `tests/sim/test_dodge.py`, `tests/sim/test_clauses.py`, `aoqi_sim/clauses.py`, `aoqi_sim/plugins.py`

- [ ] 翻译闪避灵力增益、`闪避率提升`、`联袂闪避`、`event.dodged` 与受击后 `event.immune` 条件。
- [ ] 用现有覆盖报告核实指定 6916、6917、6919、6940 与 6909 文案；翻译不能覆盖时记录原因。

### Task 4: 通灵、规则和文档

**Files:** `tests/sim/test_dodge.py`, `tests/sim/test_psychic.py`, `aoqi_sim/psychic_runtime.py`, `aoqi_sim/rules/__init__.py`, `CLAUDE.md`

- [ ] 启用闪避伤害累计与闪避灵力资源阈值收集规则，移除相应 `psychic_gaps`。
- [ ] 登记三个待验证规则口径，并在毁灭伤害文档段落之后补充闪避口径。

### Task 5: 验收

- [ ] 运行 `python -m pytest -q`，修复实现问题直至全通过。
- [ ] 不读 `capture/`、`output/`，不联网、不提交。
