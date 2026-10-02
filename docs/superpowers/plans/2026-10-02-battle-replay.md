# 战报行动队列与逐步重放 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 解析战报自带的行动队列字段，把引擎出手结构改为双队列，新增逐步重放，分模块统计 14 场真实战报的一致率。

**Architecture:** 战报解析层（`aoqi_client/battle_report.py`）只新增归一化字段。`aoqi_sim/rules/order.py` 新增有状态的 `TurnQueue`，引擎主循环改用它，并拆出 `begin`/`begin_round`/`end_round`/`execute`/`sync_unit` 等公开接口。新模块 `aoqi_sim/replay.py` 用这些接口逐条重放战报：先预测、再按战报执行（按战报伤害扣血）、比较、同步。命令行新增 `replay` 子命令。

**Tech Stack:** Python 3.8、pytest；无新依赖。

**Spec:** `docs/superpowers/specs/2026-10-02-battle-replay-design.md`

## Global Constraints

- 兼容 Python 3.8：不用 `list[int]` 这类运行时泛型注解，不用 `match`，不用 `str.removeprefix`。
- 代码注释、日志、报错信息一律使用简体中文。
- 模块保持纯函数或依赖注入；不新增第三方依赖。
- 测试只用合成数据；`capture/`、`output/` 中的真实抓包与导出不进入测试、不提交。
- 原有战报字段与原始值保持不变，只新增字段。
- 自由模式除出手顺序外，伤害、气势、钩子时序不变。
- 重放结果一律标为「诊断（对照模式）」，预测只用此前同步得到的状态。
- 每个任务完成后全套测试必须通过：`python -m pytest -q`。

## Review Focus

- 两队单位 id 重复（真实战报中队 0 与队 1 可能同为 10）：队列与队伍的对应只能用只属于一个队伍的 id 作证据，无法确定时 `team_id` 为 `null` 并记诊断 —— 测试在 Task 1。
- 一方的 `seqa`/`seqb` 全程为空：在只有两个队伍时由另一方推断 —— 测试在 Task 1。
- 战报中出现输入里没有的单位（中途召唤、复制）：记入诊断，不崩溃 —— 测试在 Task 5。
- 预测伤害足以击杀、但战报实际没有击杀：不能触发击杀插件，也不能提前判定胜负 —— 测试在 Task 3（引擎）与 Task 5（重放）。
- 输入里 `stop_on_unsupported` 为真：重放不能因此中止 —— 测试在 Task 5。

## 执行者建议

已有技能 `dispatching-to-codex`（gpt-6-luna、推理强度 xhigh）。规格写死、边界清楚的任务可以交给 Codex，由 Claude 审改动并重跑验收：

| 任务 | 建议执行者 | 理由 |
|---|---|---|
| Task 1 战报解析 | Codex | 字段表与测试都已写全，只改一个文件 |
| Task 2 队列模型 | Codex | 纯数据结构，测试已写全 |
| Task 3 引擎改动 | Claude | 改主循环与时序，出错代价大 |
| Task 4 对照器修正 | Codex | 机械改名加一处逻辑 |
| Task 5 重放核心 | Claude | 检查口径需要整段研究上下文 |
| Task 6 输出与命令行 | Codex | 格式化与参数解析，测试已写全 |
| Task 7 真实数据与文档 | Claude | 要读 `capture/`、`output/` 中的账号数据，不外发 |

---

### Task 1: 战报解析新增队列字段

**Files:**
- Modify: `aoqi_client/battle_report.py`（`_mapped` 的 `actions.append`、`inspect_messages`；新增 `_assign_queues`、`_team_speeds`）
- Test: `tests/client/test_battle_report.py`

**Interfaces:**
- Produces：每条 `kind == "skill"` 的动作新增 `from_normal_queue: bool`、`queue_after: None | [{"side": "left"|"right", "team_id": int|None, "fighter_ids": list}]`；虚拟代表事件两项都为 `None`。战报新增 `team_speeds: [{"team_id", "sp"}]`。队伍对应无法确定时，`battle["limitations"]` 追加一条以「行动队列」开头的说明。

- [ ] **Step 1: 写失败的测试**

在 `tests/client/test_battle_report.py` 末尾追加：

```python
def queue_report():
    raw = report()
    raw["or"]["team"][0]["players"][0]["sp"] = 8412
    raw["or"]["team"][1]["players"][0]["sp"] = 7998
    first = raw["fr"][0]["rl"][0]
    first.update({"fbs": True, "pr": 1, "seqa": [], "seqb": [20]})
    second = {"cti": 1, "cpn": "right", "cci": 20, "si": 206790, "ses": 1, "csn": 1, "pr": 1,
              "cn": {"avg": 50}, "seqa": [], "seqb": [], "trl": []}
    raw["fr"][0]["rl"].append(second)
    raw["fr"][0]["rl"].append({"orrt": 2, "cti": 0, "csn": 1, "epbi": 200047, "trl": [], "prl": []})
    return raw


def test_queue_fields_and_team_speeds_are_mapped():
    battle = inspect_messages([queue_report()])["battles"][0]
    first, second, rep = battle["actions"]
    assert first["from_normal_queue"] is True and second["from_normal_queue"] is False
    assert first["queue_after"] == [{"side": "left", "team_id": 0, "fighter_ids": []},
                                    {"side": "right", "team_id": 1, "fighter_ids": [20]}]
    assert rep["from_normal_queue"] is None and rep["queue_after"] is None
    assert battle["team_speeds"] == [{"team_id": 0, "sp": 8412}, {"team_id": 1, "sp": 7998}]
    assert not any(x.startswith("行动队列") for x in battle["limitations"])


def test_queue_side_inferred_from_the_other_side_when_one_queue_is_always_empty():
    raw = queue_report()
    battle = inspect_messages([raw])["battles"][0]
    assert battle["actions"][1]["queue_after"][0]["team_id"] == 0   # seqa 全程为空，由 seqb 推断


def test_queue_side_unknown_when_ids_are_shared_across_teams():
    raw = queue_report()
    raw["or"]["team"][1]["players"][0]["cts"][0]["id"] = 10
    for rec in raw["fr"][0]["rl"][:2]:
        rec["seqa"], rec["seqb"] = [10], [10]
    battle = inspect_messages([raw])["battles"][0]
    assert battle["actions"][0]["queue_after"][0]["team_id"] is None
    assert battle["actions"][0]["queue_after"][1]["team_id"] is None
    assert any(x.startswith("行动队列") for x in battle["limitations"])


def test_missing_queue_fields_stay_null_without_limitation():
    battle = inspect_messages([report()])["battles"][0]
    assert battle["actions"][0]["queue_after"] is None
    assert battle["actions"][0]["from_normal_queue"] is False
    assert battle["team_speeds"] == [{"team_id": 0, "sp": None}, {"team_id": 1, "sp": None}]
    assert not any(x.startswith("行动队列") for x in battle["limitations"])


def test_malformed_queue_is_invalid_structure():
    raw = queue_report()
    raw["fr"][0]["rl"][0]["seqa"] = "1,2"
    battle = inspect_messages([raw])["battles"][0]
    assert battle["protocol_status"] == "invalid_structure"
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/client/test_battle_report.py -k "queue or team_speeds"`
Expected: FAIL（`KeyError: 'from_normal_queue'` 或 `'team_speeds'`）

- [ ] **Step 3: 实现**

在 `_mapped` 中，`actions.append({...})` 之前先校验队列字段（格式错误抛 `ValueError`，与其他字段一致）：

```python
            kind = ("representer_event" if action.get("orrt") == 2 else
                    "skill" if action.get("orrt", 1) == 1 else "unclassified")
            for key in ("seqa", "seqb"):
                if key in action:
                    _array(action[key], "%s/%s" % (ap, key))
```

把原来 `actions.append` 中的 `"kind": (...)` 改为 `"kind": kind`，并在字典里追加两项：

```python
                "from_normal_queue": (action.get("fbs") is True) if kind == "skill" else None,
                "queue_after": None,
```

在 `_mapped` 之后新增：

```python
def _assign_queues(fighters, actions):
    """确定 seqa/seqb（左/右常规行动队列）对应的队伍，并写入 queue_after。

    只用只属于一个队伍的单位 id 作证据；一方全程为空且共两个队伍时由另一方推断。
    无法确定或矛盾时 team_id 留空，返回一条说明；没有任何队列字段时返回 None。
    """
    teams_of = {}
    for f in fighters:
        teams_of.setdefault(f["fighter_id"], set()).add(f["team_id"])
    team_ids = []
    for f in fighters:
        if f["team_id"] not in team_ids:
            team_ids.append(f["team_id"])
    seen = {"seqa": set(), "seqb": set()}
    present = False
    for a in actions:
        raw = a["raw"]
        if a["kind"] != "skill" or ("seqa" not in raw and "seqb" not in raw):
            continue
        present = True
        for key in seen:
            for fid in raw.get(key) or []:
                teams = teams_of.get(fid)
                if teams is not None and len(teams) == 1:
                    seen[key] |= teams
    if not present:
        return None

    def infer(own, other):
        if len(own) == 1:
            return next(iter(own))
        if not own and len(other) == 1 and len(team_ids) == 2:
            return [t for t in team_ids if t not in other][0]
        return None

    left, right = infer(seen["seqa"], seen["seqb"]), infer(seen["seqb"], seen["seqa"])
    note = None
    if left is None or right is None or left == right:
        left = right = None
        note = "行动队列（seqa/seqb）与队伍的对应无法确定，queue_after 的 team_id 留空"
    for a in actions:
        raw = a["raw"]
        if a["kind"] != "skill" or ("seqa" not in raw and "seqb" not in raw):
            continue
        a["queue_after"] = [{"side": "left", "team_id": left, "fighter_ids": list(raw.get("seqa") or [])},
                            {"side": "right", "team_id": right, "fighter_ids": list(raw.get("seqb") or [])}]
    return note


def _team_speeds(raw):
    """玩家层 sp（界面「全员速度」），每个玩家一项；读不到时 sp 为 None。"""
    out = []
    for team in raw["or"].get("team") or []:
        for player in team.get("players") or []:
            sp = player.get("sp")
            ok = isinstance(sp, (int, float)) and not isinstance(sp, bool)
            out.append({"team_id": team.get("id"), "sp": sp if ok else None})
    return out
```

在 `inspect_messages` 的 `battle = {...}` 字典里加 `"team_speeds": [],`；在 `try` 块里 `_mapped` 成功之后加：

```python
                    battle["team_speeds"] = _team_speeds(raw)
                    note = _assign_queues(battle["fighters"], battle["actions"])
                    if note:
                        battle["limitations"].append(note)
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/client/test_battle_report.py`
Expected: 全部 PASS

- [ ] **Step 5: 全套测试并提交**

Run: `python -m pytest -q`，Expected: 全部 PASS

```bash
git add aoqi_client/battle_report.py tests/client/test_battle_report.py
git commit -m "feat: 战报解析出行动队列、常规出手标记与全员速度"
```

---

### Task 2: 双队列出手模型

**Files:**
- Modify: `aoqi_sim/rules/order.py`（新增 `queue_members`、`TurnQueue`；保留 `side_order`、`first_side`）
- Modify: `aoqi_sim/rules/__init__.py`（`RULE_STATUS` 两项文字）
- Test: `tests/sim/test_rules.py`

**Interfaces:**
- Consumes：`side_order(units, rule)`、`first_side(speed_sum, rule, challenger)`（已有）。
- Produces：
  - `queue_members(units) -> list`：存活且关联类型不是「神使」的单位（单位需有 `alive` 与 `spec` 属性）。
  - `TurnQueue()`：属性 `queues: {0: [uid], 1: [uid]}`、`turns: {0: int, 1: int}`、`last_side`、`first`；方法 `start_round(units, rule, first)`、`next_side() -> int|None`、`take_turn() -> (int, str)|(None, None)`、`remove(uid)`、`snapshot() -> {0: list, 1: list}`、`restore(queues, last_side)`。

- [ ] **Step 1: 写失败的测试**

在 `tests/sim/test_rules.py` 末尾追加：

```python
from types import SimpleNamespace

from aoqi_sim.rules.order import TurnQueue, queue_members


def unit(team, uid, slot, speed=100, alive=True, relation=None):
    return SimpleNamespace(team=team, uid=uid, slot=slot, speed=speed, alive=alive,
                           spec={"relation": relation})


def test_queue_members_skip_dead_and_shenshi():
    units = [unit(0, "a", 0), unit(0, "b", 0, relation={"kind": "神使", "owner": "a"}),
             unit(0, "c", 1, alive=False), unit(0, "d", 2, relation={"kind": "契约", "owner": "a"})]
    assert [u.uid for u in queue_members(units)] == ["a", "d"]


def test_turn_queue_alternates_and_continues_when_one_side_is_empty():
    q = TurnQueue()
    q.start_round([unit(0, "a", 3), unit(0, "b", 0), unit(1, "x", 0)], "slot", 0)
    assert q.snapshot() == {0: ["b", "a"], 1: ["x"]}
    assert q.take_turn() == (0, "b")
    assert q.take_turn() == (1, "x")
    assert q.next_side() == 0
    assert q.take_turn() == (0, "a")
    assert q.take_turn() == (None, None)
    assert q.turns == {0: 2, 1: 1}


def test_turn_queue_first_side_and_turns_accumulate_across_rounds():
    q = TurnQueue()
    units = [unit(0, "a", 0), unit(1, "x", 0)]
    q.start_round(units, "slot", 1)
    assert q.take_turn() == (1, "x")
    assert q.take_turn() == (0, "a")
    q.start_round(units, "slot", 1)
    assert q.take_turn() == (1, "x")
    assert q.turns == {0: 1, 1: 2}


def test_turn_queue_remove_and_restore():
    q = TurnQueue()
    q.start_round([unit(0, "a", 0), unit(0, "b", 1), unit(1, "x", 0)], "slot", 0)
    q.remove("a")
    assert q.snapshot()[0] == ["b"]
    q.restore({0: [], 1: ["x", "x"]}, 1)
    assert q.last_side == 1 and q.next_side() == 1
    assert q.snapshot() == {0: [], 1: ["x", "x"]}
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_rules.py`
Expected: FAIL（`ImportError: cannot import name 'TurnQueue'`）

- [ ] **Step 3: 实现**

把 `aoqi_sim/rules/order.py` 的模块文档改为：

```python
"""出手顺序：双方各一条常规行动队列，按回合交替（战报 seqa/seqb 所示结构，规则待验证）。"""
```

在文件末尾追加：

```python
def queue_members(units):
    """可进入常规队列的单位：存活且不是神使（战报中同格的神使不进队列，待验证）。"""
    return [u for u in units if u.alive and (u.spec.get("relation") or {}).get("kind") != "神使"]


class TurnQueue(object):
    """双方的常规行动队列。turns 是每方累计回合序号，跨大回合不清零（与战报 pr 同义）。"""

    def __init__(self):
        self.queues = {0: [], 1: []}
        self.turns = {0: 0, 1: 0}
        self.last_side = None
        self.first = 0

    def start_round(self, units, rule, first):
        """大回合开始：每方按 rule 建队；first 为先手方。"""
        self.queues = {t: side_order([u for u in units if u.team == t], rule) for t in (0, 1)}
        self.first, self.last_side = first, None

    def next_side(self):
        """下一个回合属于哪一方：先手方开始轮流，一方队列空时另一方继续；双方都空返回 None。"""
        if self.last_side is None:
            order = (self.first, 1 - self.first)
        else:
            order = (1 - self.last_side, self.last_side)
        for side in order:
            if self.queues[side]:
                return side
        return None

    def take_turn(self):
        """开始下一个回合：该方回合序号加 1，队首出队。返回 (阵营, uid)，没有回合时返回 (None, None)。"""
        side = self.next_side()
        if side is None:
            return None, None
        self.turns[side] += 1
        self.last_side = side
        return side, self.queues[side].pop(0)

    def remove(self, uid):
        for q in self.queues.values():
            while uid in q:
                q.remove(uid)

    def snapshot(self):
        return {t: list(q) for t, q in self.queues.items()}

    def restore(self, queues, last_side):
        """按给定快照设置队列（重放同步用）。"""
        self.queues = {t: list(queues.get(t) or []) for t in (0, 1)}
        self.last_side = last_side
```

在 `aoqi_sim/rules/__init__.py` 中把两项改为：

```python
    "出手顺序": "待验证（可用战报队列核对，见 replay）",
    "先手方": "待验证（可用战报队列核对，见 replay）",
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_rules.py`
Expected: 全部 PASS

- [ ] **Step 5: 全套测试并提交**

Run: `python -m pytest -q`，Expected: 全部 PASS

```bash
git add aoqi_sim/rules/order.py aoqi_sim/rules/__init__.py tests/sim/test_rules.py
git commit -m "feat: 双方常规行动队列模型"
```

---

### Task 3: 引擎改用队列并开放重放接口

**Files:**
- Modify: `aoqi_sim/engine.py`
- Modify: `battle_sim_main.py`（`log_text` 中的 `small_round`）
- Test: `tests/sim/test_engine.py`

**Interfaces:**
- Consumes：Task 2 的 `TurnQueue`、`queue_members`、`first_side`。
- Produces（Task 5 使用）：
  - `Engine.queue: TurnQueue`；`Engine.halt_on_end: bool`（默认 `True`，为 `False` 时一方全灭不抛出结束）。
  - `Engine.begin()`：发「开战」事件并触发钩子。
  - `Engine.begin_round(n) -> int`：设大回合序号、触发「大回合开始」、建队，返回预测先手方。
  - `Engine.end_round()`：触发「大回合结束」。
  - `Engine.execute(u, kind, skill, targets=None, judgments=None, applied=None, from_queue=False) -> list`：`kind` 为 `normal`/`ultimate`/`other`，`skill` 为 `{"id", "multiplier"}`；返回每段预测伤害（算不出时为 `None`）。
  - `Engine.strike(actor_uid, target_uid, multiplier, source, judgment=None, applied_value=None) -> int|None`。
  - `Engine.sync_unit(uid, hp=None, shield=None, vigour=None)`。
  - 日志条目的 `small_round` 改为 `turn`；「出手」事件增加 `from_queue`；「伤害」事件增加 `predicted`。

- [ ] **Step 1: 写失败的测试**

在 `tests/sim/test_engine.py` 末尾追加：

```python
def test_turns_alternate_by_queue_and_log_turn_numbers():
    units = [make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0, hp=10 ** 7)]
    result = Engine(make_input(units, max_rounds=1), {}).run()
    acts = kinds(result, "出手")
    assert [(a["actor"], a["turn"], a["from_queue"]) for a in acts] == [
        ("0:1", 1, True), ("1:2", 1, True), ("0:3", 2, True)]


def test_shenshi_is_not_in_the_regular_queue():
    shenshi = make_unit(0, 3, 0, relation={"kind": "神使", "owner": "0:1"})
    units = [make_unit(0, 1, 0), shenshi, make_unit(1, 2, 0, hp=10 ** 7)]
    result = Engine(make_input(units, max_rounds=2), {}).run()
    assert "0:3" not in [a["actor"] for a in kinds(result, "出手")]


def test_strike_with_forced_judgment_and_applied_value():
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    predicted = eng.strike("0:1", "1:2", 1.0, "测试", judgment={"critical": True, "block": False},
                           applied_value=123)
    assert predicted == 980                         # 500 × 1.96
    hit = kinds({"log": eng.log}, "伤害")[0]
    assert (hit["value"], hit["predicted"], hit["critical"], hit["injected"]) == (123, 980, True, True)
    assert eng.units["1:2"].hp == 1000 - 123


def test_applied_value_decides_death_not_the_prediction():
    p = load_plugin({"id": "scene.kill", "name": "击杀加攻", "status": "待验证", "triggers": [
        {"when": "击杀", "target": "己阵全体", "do": [{"effect": "属性加成", "stat": "双攻", "value": 100}]}]})
    enemy = make_unit(1, 2, 0, initial={"max_hp": 1000, "hp": 300, "vigour": 0})
    data = make_input([make_unit(0, 1, 0, plugins=["scene.kill"]), enemy])
    eng = Engine(data, {"scene.kill": p})
    eng.halt_on_end = False
    assert eng.strike("0:1", "1:2", 1.0, "测试", applied_value=100) == 500
    assert eng.units["1:2"].alive and kinds({"log": eng.log}, "效果") == []
    eng.strike("0:1", "1:2", 1.0, "测试", applied_value=200)
    assert not eng.units["1:2"].alive and len(kinds({"log": eng.log}, "效果")) == 2   # 双攻 = 超物攻、超魔攻各一条


def test_applied_value_without_panel_still_deducts():
    enemy = make_unit(1, 2, 0, panel=None, initial={"max_hp": 1000, "hp": 1000, "vigour": 0})
    eng = Engine(make_input([make_unit(0, 1, 0), enemy]), {})
    assert eng.strike("0:1", "1:2", 1.0, "测试", applied_value=50) is None
    assert eng.units["1:2"].hp == 950


def test_execute_with_given_targets_and_other_skill():
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0), make_unit(1, 4, 1)]
    eng = Engine(make_input(units), {})
    u = eng.units["0:1"]
    assert eng.execute(u, "normal", u.spec["skills"]["normal"], targets=["1:4", "1:2"]) == [500, 500]
    assert u.vigour == 50
    assert eng.execute(u, "other", {"id": 999, "multiplier": None}, targets=["1:2"]) == [None]
    assert u.vigour == 50                           # 其他技能不结算基础气势
    assert eng.unsupported_list[-1]["message"] == "技能 999 的伤害倍率未知"


def test_sync_unit_sets_values_and_revives():
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {})
    eng.sync_unit("1:2", hp=0)
    assert not eng.units["1:2"].alive
    eng.sync_unit("1:2", hp=10, shield=5, vigour=70)
    u = eng.units["1:2"]
    assert (u.hp, u.shield, u.vigour, u.alive) == (10, 5, 70, True)
    assert kinds({"log": eng.log}, "同步")[-1]["alive"] is True
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_engine.py`
Expected: 新增测试 FAIL（`KeyError: 'turn'`、`TypeError: strike() got an unexpected keyword argument` 等）

- [ ] **Step 3: 实现**

`aoqi_sim/engine.py` 改动如下。

导入改为：

```python
from .rules.order import TurnQueue, first_side, queue_members
```

模块文档第 3 行改为：

```python
流程：开战 → 大回合（大回合开始 → 双方按常规队列轮流出手 → 大回合结束）→ 胜负。
```

`Engine.__init__` 中把 `self.small_round = 0` 换成：

```python
        self.turn = 0
        self.queue = TurnQueue()
        self.halt_on_end = True
```

把 `run` 的 `try` 块改为：

```python
        try:
            self.begin()
            self._check_end()
            for n in range(1, scene["max_rounds"] + 1):
                self._play_round(n)
            winner, reason = 1 - scene["challenger"], "回合上限"
```

用下面的代码替换整个 `_play_round` 和 `_act`：

```python
    def begin(self):
        self._emit({"type": "开战"})
        self.fire("开战")

    def begin_round(self, n):
        """大回合开始：触发钩子后按存活单位建队，返回先手方。"""
        self.round = n
        self._emit({"type": "大回合开始"})
        self.fire("大回合开始")
        speed = {t: sum(u.speed or 0 for u in self.units.values()
                        if u.team == t and u.alive and u.spec["relation"] is None) for t in (0, 1)}
        first = first_side(speed, self.rules["first"], self.input["scene"]["challenger"])
        self.queue.start_round(queue_members(self.units.values()), self.rules["order"], first)
        return first

    def end_round(self):
        self._emit({"type": "大回合结束"})
        self.fire("大回合结束")

    def _play_round(self, n):
        self.begin_round(n)
        while True:
            side, uid = self.queue.take_turn()
            if side is None:
                break
            self.turn = self.queue.turns[side]
            u = self.units[uid]
            if u.alive:
                self._act(u, from_queue=True)
            self.fire("完整回合结束", event_team=side)    # 本方一个回合结束
        self.end_round()
        self._check_end()

    def _act(self, u, from_queue=False):
        kind = choose_skill(u.vigour, u.spec["skills"], self.rules)
        self.execute(u, kind, u.spec["skills"][kind], from_queue=from_queue)

    def execute(self, u, kind, skill, targets=None, judgments=None, applied=None, from_queue=False):
        """执行一次出手，返回每段预测伤害（算不出时为 None）。

        kind：normal / ultimate / other（other 不结算基础气势）。targets 为 None 时由选目标规则决定；
        judgments、applied 与 targets 一一对应，只供重放使用（判定与实际扣除取自战报）。
        """
        self._emit({"type": "出手", "actor": u.uid, "skill_id": skill["id"], "kind": kind, "vigour": u.vigour,
                    "from_queue": from_queue})
        self.fire("出手前", actor=u)
        predicted = []
        if not u.alive:                          # 出手前钩子里被打死：不再选目标、不结算气势、不触发「出手后」
            return predicted
        if targets is None:
            enemies = [(e.uid, e.slot) for e in self.units.values() if e.team != u.team and e.alive]
            tuid = pick_single(u.slot, enemies)
            targets = [tuid] if tuid else []
        source = "技能 %s" % skill["id"]
        for i, tuid in enumerate(targets):
            if skill["multiplier"] is None:
                self.unsupported("技能 %s 的伤害倍率未知" % skill["id"], source)
                predicted.append(None)
                continue
            predicted.append(self.strike(u.uid, tuid, skill["multiplier"], source,
                                         judgment=judgments[i] if judgments else None,
                                         applied_value=applied[i] if applied else None))
            if not u.alive:                      # 受击反击里被打死：不再结算自身气势，也不触发「出手后」
                return predicted
        target = self.units[targets[0]] if targets else None
        self.fire("出手后", actor=u, target=target)   # 设计 3.2：钩子「出手后」→ 气势变化
        if not u.alive or kind not in ("normal", "ultimate"):
            return predicted
        before = u.vigour
        u.vigour = vigour_after(u.vigour, kind, self.rules)
        self._emit({"type": "气势", "unit": u.uid, "before": before, "after": u.vigour, "source": "出手"})
        return predicted
```

用下面的代码替换整个 `strike`：

```python
    def _predict(self, a, t, multiplier, source, judgment):
        """返回 (预测伤害或 None, 说明, 伤害类型, 判定)。"""
        stats_a = {k: a.stat(k) for k in STATS}
        if stats_a["超物攻"] is None or stats_a["超魔攻"] is None:
            self.unsupported("%s 缺少攻防面板，无法计算伤害" % a.uid, source)
            return None, [], None, None
        kind = attack_kind(stats_a)
        if kind is None:
            self.unsupported("%s 的物攻与魔攻相等，无法判断伤害类型" % a.uid, source)
            return None, [], None, None
        akey, dkey = KINDS[kind]
        defense = t.stat(dkey)
        if defense is None:
            self.unsupported("%s 缺少攻防面板，无法计算伤害" % t.uid, source)
            return None, [], kind, None
        j = dict(judgment, injected=True) if judgment is not None else self.judge.decide(a, t)
        value, notes = hit_damage(stats_a[akey], defense, multiplier, a.flat["伤害提升"], t.flat["受伤减少"],
                                  j["critical"], j["block"], self.rules)
        return value, notes, kind, j

    def strike(self, actor_uid, target_uid, multiplier, source, judgment=None, applied_value=None):
        """一段伤害，返回引擎算出的伤害（算不出时为 None）。applied_value 不为 None 时按它扣血（重放用）。"""
        a, t = self.units[actor_uid], self.units[target_uid]
        if not t.alive:
            return None
        value, notes, kind, j = self._predict(a, t, multiplier, source, judgment)
        if value is None and applied_value is None:
            return None
        if j is None:
            j = dict(judgment or {"critical": False, "block": False}, injected=judgment is not None)
        # 设计 3.2：先钩子「受击」，再扣灵盾、扣生命，然后立即结算死亡
        self.fire("受击", actor=a, target=t)
        if not t.alive:                          # 受击钩子里已经死了：不再扣血、不再结算死亡
            return value
        dealt = value if applied_value is None else applied_value
        absorbed = min(t.shield, dealt)
        t.shield -= absorbed
        t.hp = max(0, t.hp - (dealt - absorbed))
        self._emit({"type": "伤害", "actor": actor_uid, "target": target_uid, "source": source, "value": dealt,
                    "predicted": value, "shield_damage": absorbed, "hp_damage": dealt - absorbed,
                    "critical": j["critical"], "block": j["block"], "injected": j["injected"], "kind": kind,
                    "notes": notes, "hp_after": t.hp})
        if t.hp <= 0 and t.alive:                # 死亡在本函数内立即结算，嵌套反击不会留下 hp=0 却存活
            t.alive = False
            self.queue.remove(target_uid)
            self._emit({"type": "死亡", "unit": target_uid, "by": actor_uid})
            self.fire("击杀", actor=a, target=t)
            if not t.died_once:
                t.died_once = True
                self.fire("首次死亡", actor=a, target=t)
        self._check_end()
        return value

    def sync_unit(self, uid, hp=None, shield=None, vigour=None):
        """按给定值设置单位状态（重放同步用）。生命大于 0 视为存活，包括复活。"""
        u = self.units[uid]
        before = (u.hp, u.shield, u.vigour, u.alive)
        if hp is not None:
            u.hp = hp
        if shield is not None:
            u.shield = shield
        if vigour is not None:
            u.vigour = vigour
        u.alive = u.hp > 0
        if (u.hp, u.shield, u.vigour, u.alive) != before:
            self._emit({"type": "同步", "unit": uid, "hp": u.hp, "shield": u.shield, "vigour": u.vigour,
                        "alive": u.alive, "source": "战报"})
```

`_check_end` 第一行加：

```python
        if not self.halt_on_end:
            return
```

`_emit` 改为：

```python
        self.log.append(dict(entry, seq=len(self.log) + 1, round=self.round, turn=self.turn))
```

`battle_sim_main.py` 的 `log_text` 中：

```python
        head = "#%d 大回合%s 本方回合%s %s" % (e["seq"], e["round"], e["turn"], e["type"])
```

以及

```python
            lines.append("%s %s" % (head, {k: v for k, v in e.items() if k not in ("seq", "round", "turn", "type")}))
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim`
Expected: 全部 PASS。若旧测试因日志字段 `small_round` 失败，把断言里的 `small_round` 改为 `turn` 后重跑；其他旧测试不应改动。

- [ ] **Step 5: 全套测试并提交**

Run: `python -m pytest -q`，Expected: 全部 PASS

```bash
git add aoqi_sim/engine.py battle_sim_main.py tests/sim/test_engine.py
git commit -m "feat: 引擎改用双队列出手并开放重放接口"
```

---

### Task 4: 对照器按常规出手标记统计

**Files:**
- Modify: `aoqi_sim/compare.py`（`report_actions`、`regular_sequence`、`UNCHECKED_FIELDS`、模块文档）
- Test: `tests/sim/test_compare.py`

**Interfaces:**
- Consumes：Task 1 的 `from_normal_queue`。
- Produces：`report_actions` 每项的键 `small_round` 改为 `turn`，新增 `from_queue`；`regular_sequence(battle) -> [(大回合, 本方回合序号, 阵营, uid)]`，只含常规出手。

- [ ] **Step 1: 改测试**

把 `tests/sim/test_compare.py` 的 `act` 改为（新增 `regular` 参数）：

```python
def act(index, actor, skill, target, value, rn=1, prn=1, critical=False, block=False, regular=True):
    return {"index": index, "kind": "skill", "skill_id": skill, "reported_round_number": rn,
            "reported_player_round_number": prn, "from_normal_queue": regular,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "targets": [{"team_id": target[0], "fighter_id": target[1], "critical": critical, "block": block,
                         "raw": {"tn": {"att_hps": str(-value), "att_shps": "0"}}},
                        {"team_id": 9, "fighter_id": 9, "raw": {"tn": {"ahp": 1}}}]}
```

把 `test_regular_sequence_takes_first_actor_per_side` 替换为：

```python
def test_regular_sequence_keeps_only_regular_actions():
    report = {"actions": [act(1, (0, 1), 101, (1, 2), 1, prn=1), act(2, (0, 3), 103, (1, 2), 1, prn=1, regular=False),
                          act(3, (1, 2), 102, (0, 1), 1, prn=1), act(4, (0, 3), 103, (1, 2), 1, prn=2)]}
    assert regular_sequence(report) == [(1, 1, 0, "0:1"), (1, 1, 1, "1:2"), (1, 2, 0, "0:3")]
    assert report_actions(report)[1]["from_queue"] is False and report_actions(report)[0]["turn"] == 1
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_compare.py`
Expected: FAIL（`KeyError: 'turn'`，或返回了额外出手）

- [ ] **Step 3: 实现**

`report_actions` 中 `out.append({...})` 的字典改为：

```python
        out.append({"index": a.get("index"), "actor": uid_of(src["team_id"], src["fighter_id"]),
                    "skill_id": a.get("skill_id"), "round": a.get("reported_round_number"),
                    "turn": a.get("reported_player_round_number"), "from_queue": bool(a.get("from_normal_queue")),
                    "hits": hits})
```

`regular_sequence` 整个替换为：

```python
def regular_sequence(battle):
    """全部常规出手（战报 fbs 为 true）的（大回合、本方回合序号、阵营、出手者）。

    pr 是每方累计回合序号，不是双方共用的小回合；额外出手不计入。
    """
    return [(a["round"], a["turn"], int(a["actor"].split(":")[0]), a["actor"])
            for a in report_actions(battle) if a["from_queue"]]
```

`UNCHECKED_FIELDS` 第一项改为 `"大回合号与本方回合序号"`；模块文档第 4 行同步改为「尚未比较（unchecked_fields）：大回合号与本方回合序号、……」。逐步重放见 `aoqi_sim/replay.py`。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_compare.py`
Expected: 全部 PASS

- [ ] **Step 5: 全套测试并提交**

Run: `python -m pytest -q`，Expected: 全部 PASS

```bash
git add aoqi_sim/compare.py tests/sim/test_compare.py
git commit -m "fix: 对照器按常规出手标记统计常规序列"
```

---

### Task 5: 逐步重放核心

**Files:**
- Create: `aoqi_sim/replay.py`
- Test: `tests/sim/test_replay.py`

**Interfaces:**
- Consumes：Task 3 的 `Engine.begin/begin_round/end_round/execute/sync_unit/queue/halt_on_end`；Task 2 的 `TurnQueue.snapshot/restore/next_side`；Task 1 的 `from_normal_queue`、`queue_after`、`team_speeds`。
- Produces：`replay(battle_input, battle, plugins) -> dict`，键：`status`、`battle_id`、`checks`（列表，每项 `{"key", "name", "checked", "matched", "skipped": {原因: 次数}, "differences": [...]}`，顺序同 `CHECKS`）、`unexplained_queue_changes`（前 20 条）、`unexplained_count`、`diagnostics`、`unsupported_count`、`team_speeds`、`log`。常量 `CHECKS`、`MAX_DIFFS = 20`。

- [ ] **Step 1: 写失败的测试**

新建 `tests/sim/test_replay.py`：

```python
"""逐步重放：合成战报验证每个检查模块的一致、差异与跳过。"""
import copy

from aoqi_sim.plugins import load_plugin
from aoqi_sim.replay import replay
from tests.sim.simbuild import make_input, make_unit


def rec(index, actor, skill, hits=(), rnd=1, turn=1, regular=True, queues=None, avg=50, ahp=None):
    """一条精灵出手。hits：[((队, 单位), 伤害, 受击后生命)]；queues：出手后队列 {队: [单位 id]}。"""
    targets = [{"kind": "fighter", "team_id": t, "fighter_id": f, "critical": False, "block": False,
                "raw": {"tn": {"att_hps": str(-v), "att_shps": "0", "ahp": hp}}} for (t, f), v, hp in hits]
    qa = None
    if queues is not None:
        qa = [{"side": "left", "team_id": 0, "fighter_ids": list(queues.get(0, []))},
              {"side": "right", "team_id": 1, "fighter_ids": list(queues.get(1, []))}]
    cn = {"avg": avg}
    if ahp is not None:
        cn["ahp"] = ahp
    return {"index": index, "path": "$/fr/0/rl/%d" % index, "kind": "skill", "skill_id": skill,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "reported_round_number": rnd, "reported_player_round_number": turn,
            "from_normal_queue": regular, "queue_after": qa, "targets": targets, "raw": {"cn": cn}}


def units():
    return [make_unit(0, 1, 0), make_unit(0, 3, 1), make_unit(1, 2, 0, hp=10 ** 6)]


def battle(records):
    return {"battle_id": "synthetic", "team_speeds": [{"team_id": 0, "sp": 200}, {"team_id": 1, "sp": 100}],
            "actions": records}


def good_records():
    return [rec(1, (0, 1), 101, [((1, 2), 500, 999500)], turn=1, queues={0: [3], 1: [2]}),
            rec(2, (1, 2), 102, [((0, 1), 500, 500)], turn=1, queues={0: [3], 1: []}),
            rec(3, (0, 3), 103, [((1, 2), 500, 999000)], turn=2, queues={0: [], 1: []})]


def by_key(result):
    return {c["key"]: c for c in result["checks"]}


def test_all_modules_match_on_a_consistent_battle():
    out = replay(make_input(units()), battle(good_records()), {})
    c = by_key(out)
    assert (c["queue_init"]["checked"], c["queue_init"]["matched"]) == (2, 2)
    assert (c["first_side"]["checked"], c["first_side"]["matched"]) == (1, 1)
    assert (c["turn_side"]["checked"], c["turn_side"]["matched"]) == (2, 2)
    assert (c["regular_actor"]["checked"], c["regular_actor"]["matched"]) == (2, 2)
    assert c["regular_actor"]["skipped"] == {"大回合首次出手（队列由本条还原）": 1}
    for key in ("skill_choice", "target", "damage_single", "vigour"):
        assert (c[key]["checked"], c[key]["matched"]) == (3, 3), key
    assert out["unexplained_count"] == 0 and out["diagnostics"] == []
    assert out["status"] == "诊断（对照模式）"


def test_damage_and_vigour_differences_are_listed():
    records = good_records()
    records[2]["targets"][0]["raw"]["tn"]["att_hps"] = "-499"
    records[1]["raw"]["cn"]["avg"] = 0
    c = by_key(replay(make_input(units()), battle(records), {}))
    assert c["damage_single"]["matched"] == 2
    d = c["damage_single"]["differences"][0]
    assert (d["record"], d["expected"], d["predicted"], d["target"]) == (3, 499, 500, "1:2")
    assert c["vigour"]["differences"][0]["record"] == 2 and c["vigour"]["differences"][0]["expected"] == 0


def test_later_records_do_not_change_earlier_predictions():
    records = good_records()
    records[2]["targets"][0]["raw"]["tn"]["att_hps"] = "-1"
    records[2]["raw"]["cn"]["avg"] = 999
    out = replay(make_input(units()), battle(records), {})
    diffs = [d for c in out["checks"] for d in c["differences"]]
    assert diffs and all(d["record"] == 3 for d in diffs)


def test_unexplained_queue_change_is_reported():
    records = good_records()
    records[1]["queue_after"][0]["fighter_ids"] = []          # 0:3 中途出队，既不是出手也不是死亡
    out = replay(make_input(units()), battle(records[:2]), {})
    assert out["unexplained_count"] == 1
    change = out["unexplained_queue_changes"][0]
    assert change["record"] == 2 and change["removed"] == ["0:3"] and change["added"] == []


def test_missing_enemy_panel_only_skips_damage():
    enemy = make_unit(1, 2, 0, panel=None, initial={"max_hp": 10 ** 6, "hp": 10 ** 6, "vigour": 0})
    data = make_input([make_unit(0, 1, 0), make_unit(0, 3, 1), enemy], stop_on_unsupported=True)
    c = by_key(replay(data, battle(good_records()), {}))
    assert c["damage_single"]["checked"] == 0 and c["damage_single"]["skipped"] == {"缺少面板": 3}
    assert c["target"]["matched"] == 3 and c["turn_side"]["matched"] == 2
    assert c["first_side"]["skipped"] == {"有主体单位缺少速度面板": 1}


def test_kill_hooks_follow_the_report_not_the_prediction():
    p = load_plugin({"id": "scene.kill", "name": "击杀加攻", "status": "待验证", "triggers": [
        {"when": "击杀", "target": "己阵全体", "do": [{"effect": "属性加成", "stat": "双攻", "value": 100}]}]})
    enemy = make_unit(1, 2, 0, initial={"max_hp": 1000, "hp": 300, "vigour": 0})
    data = make_input([make_unit(0, 1, 0, plugins=["scene.kill"]), enemy])
    records = [rec(1, (0, 1), 101, [((1, 2), 100, 200)], queues={0: [], 1: [2]})]
    out = replay(data, battle(records), {"scene.kill": p})
    assert not [e for e in out["log"] if e["type"] in ("死亡", "效果")]
    assert by_key(out)["damage_single"]["differences"][0]["predicted"] == 500


def test_unknown_units_are_diagnosed_without_crash():
    records = good_records()
    records[0]["targets"].append({"kind": "fighter", "team_id": 1, "fighter_id": 77, "critical": False,
                                  "block": False, "raw": {"tn": {"att_hps": "-5", "ahp": 10}}})
    records.append(rec(4, (1, 88), 999, [], turn=2, regular=False, queues={0: [], 1: []}))
    out = replay(make_input(units()), battle(records), {})
    assert any("1:77" in d for d in out["diagnostics"]) and any("1:88" in d for d in out["diagnostics"])


def test_input_is_not_modified():
    data = make_input(units(), stop_on_unsupported=True)
    before = copy.deepcopy(data)
    replay(data, battle(good_records()), {})
    assert data == before
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_replay.py`
Expected: FAIL（`ModuleNotFoundError: No module named 'aoqi_sim.replay'`）

- [ ] **Step 3: 实现**

新建 `aoqi_sim/replay.py`：

```python
"""逐步重放（对照模式）：按战报顺序逐条推进引擎。

每条精灵出手：先让各规则模块预测（只用此前同步得到的状态，不读后续记录），再按战报执行
（技能、伤害目标、判定、实际伤害都取自战报），比较后把生命、灵盾、气势和队列同步回战报值。
结果是诊断，不是独立预测。设计见 docs/superpowers/specs/2026-10-02-battle-replay-design.md。
"""
import copy
from collections import Counter

from .engine import Engine
from .model import uid_of
from .rules.choice import choose_skill
from .rules.target import pick_single

CHECKS = (("queue_init", "队列初始化"), ("first_side", "先手方"), ("turn_side", "回合交替"),
          ("regular_actor", "常规出手者"), ("skill_choice", "技能选择"), ("target", "选目标"),
          ("damage_single", "伤害（单目标）"), ("damage_multi", "伤害（多目标）"), ("vigour", "气势"))
MAX_DIFFS = 20


class _Check(object):
    def __init__(self, key, name):
        self.key, self.name = key, name
        self.checked, self.matched, self.skipped, self.diffs = 0, 0, {}, []

    def skip(self, reason):
        self.skipped[reason] = self.skipped.get(reason, 0) + 1

    def check(self, ok, ctx, expected, predicted, **extra):
        self.checked += 1
        if ok:
            self.matched += 1
        elif len(self.diffs) < MAX_DIFFS:
            self.diffs.append(dict(ctx, expected=expected, predicted=predicted, **extra))

    def result(self):
        return {"key": self.key, "name": self.name, "checked": self.checked, "matched": self.matched,
                "skipped": dict(self.skipped), "differences": list(self.diffs)}


def _num(v):
    if v is None or v == "":
        return None
    try:
        return float(v)
    except (TypeError, ValueError):
        return None


def _queues(rec):
    """queue_after → {阵营: [uid]}；缺字段或队伍对应未知时返回 None。"""
    qa = rec.get("queue_after")
    if not qa:
        return None
    out = {}
    for side in qa:
        if side.get("team_id") not in (0, 1):
            return None
        out[side["team_id"]] = [uid_of(side["team_id"], f) for f in side.get("fighter_ids") or []]
    if set(out) != {0, 1}:
        return None
    return out


def _sync(eng, uid, numbers, diagnostics, where):
    if uid not in eng.units:
        diagnostics.append("%s：单位 %s 不在输入中，跳过同步" % (where, uid))
        return
    eng.sync_unit(uid, hp=_num(numbers.get("ahp")), shield=_num(numbers.get("ashp")),
                  vigour=_num(numbers.get("avg")))


def _sync_targets(eng, rec, diagnostics, where):
    for t in rec.get("targets") or []:
        if t.get("kind", "fighter") != "fighter":
            continue
        _sync(eng, uid_of(t["team_id"], t["fighter_id"]), (t.get("raw") or {}).get("tn") or {},
              diagnostics, where)


def _hits(rec, eng, diagnostics, where):
    out = []
    for t in rec.get("targets") or []:
        if t.get("kind", "fighter") != "fighter":
            continue
        tn = (t.get("raw") or {}).get("tn") or {}
        if "att_hps" not in tn and "att_shps" not in tn:
            continue
        uid = uid_of(t["team_id"], t["fighter_id"])
        if uid not in eng.units:
            diagnostics.append("%s：伤害目标 %s 不在输入中，这段伤害不执行" % (where, uid))
            continue
        value = -((_num(tn.get("att_hps")) or 0) + (_num(tn.get("att_shps")) or 0))
        out.append({"uid": uid, "value": int(round(value)), "critical": bool(t.get("critical")),
                    "block": bool(t.get("block"))})
    return out


def _died(rec, actor):
    dead = set()
    cn = (rec.get("raw") or {}).get("cn") or {}
    if _num(cn.get("ahp")) == 0:
        dead.add(actor)
    for t in rec.get("targets") or []:
        if t.get("kind", "fighter") == "fighter" and _num(((t.get("raw") or {}).get("tn") or {}).get("ahp")) == 0:
            dead.add(uid_of(t["team_id"], t["fighter_id"]))
    return dead


def _sp_first(team_speeds):
    total = {}
    for s in team_speeds or []:
        if s.get("sp") is not None:
            total[s["team_id"]] = total.get(s["team_id"], 0) + s["sp"]
    if len(total) != 2 or len(set(total.values())) != 2:
        return None
    return max(total, key=total.get)


def replay(battle_input, battle, plugins):
    inp = copy.deepcopy(battle_input)
    inp.setdefault("scene", {})["stop_on_unsupported"] = False
    eng = Engine(inp, plugins)
    eng.halt_on_end = False
    checks = {key: _Check(key, name) for key, name in CHECKS}
    unexplained, diagnostics = [], []
    current_round, turns = None, {}
    eng.begin()
    for rec in battle.get("actions") or []:
        where = "第 %s 条记录" % rec.get("index")
        if rec.get("kind") == "representer_event":
            _sync_targets(eng, rec, diagnostics, where)
            continue
        src = rec.get("source")
        if rec.get("kind") != "skill" or not src:
            continue
        team, actor = src["team_id"], uid_of(src["team_id"], src["fighter_id"])
        rnd, turn = rec.get("reported_round_number"), rec.get("reported_player_round_number")
        regular = bool(rec.get("from_normal_queue"))
        after = _queues(rec)
        ctx = {"record": rec.get("index"), "path": rec.get("path"), "round": rnd, "turn": turn, "unit": actor}
        if actor not in eng.units:
            diagnostics.append("%s：出手者 %s 不在输入中，跳过整条记录" % (where, actor))
            _sync_targets(eng, rec, diagnostics, where)
            if after is not None:
                eng.queue.restore(after, team)
            continue
        round_start = rnd != current_round
        if round_start:
            if current_round is not None:
                eng.end_round()
            current_round = rnd
            first = eng.begin_round(rnd if isinstance(rnd, int) else eng.round + 1)
            predicted = eng.queue.snapshot()
            if after is None:
                checks["queue_init"].skip("队伍对应未知或缺少队列字段")
            else:
                actual = {t: list(q) for t, q in after.items()}
                if regular:
                    actual[team].insert(0, actor)
                for t in (0, 1):
                    checks["queue_init"].check(predicted[t] == actual[t], dict(ctx, unit="阵营 %d" % t),
                                               actual[t], predicted[t])
                eng.queue.restore(actual, None)
            missing = [u.uid for u in eng.units.values()
                       if u.alive and u.spec["relation"] is None and u.speed is None]
            if missing:
                checks["first_side"].skip("有主体单位缺少速度面板")
                diagnostics.append("第 %s 大回合先手：按战报 sp 判断为阵营 %s，实际为阵营 %d"
                                   % (rnd, _sp_first(battle.get("team_speeds")), team))
            else:
                checks["first_side"].check(first == team, ctx, team, first,
                                           sp_prediction=_sp_first(battle.get("team_speeds")))
            eng.queue.last_side = team
            turns[team] = turn
        elif turn != turns.get(team):
            side = eng.queue.next_side()
            checks["turn_side"].check(side == team, ctx, team, side)
            eng.queue.last_side = team
            turns[team] = turn
        before = eng.queue.snapshot()
        u = eng.units[actor]
        if regular:
            if round_start:
                checks["regular_actor"].skip("大回合首次出手（队列由本条还原）")
            elif after is None:
                checks["regular_actor"].skip("队伍对应未知或缺少队列字段")
            else:
                head = before[team][0] if before[team] else None
                checks["regular_actor"].check(head == actor, ctx, actor, head)
        skills = u.spec["skills"]
        sid = rec.get("skill_id")
        kind = ("normal" if sid == skills["normal"]["id"] else
                "ultimate" if sid == skills["ultimate"]["id"] else "other")
        if not regular:
            checks["skill_choice"].skip("额外出手")
        elif kind == "other":
            checks["skill_choice"].skip("其他技能")
        else:
            pred = choose_skill(u.vigour, skills, eng.rules)
            checks["skill_choice"].check(pred == kind, dict(ctx, vigour=u.vigour), kind, pred)
        hits = _hits(rec, eng, diagnostics, where)
        if not regular:
            checks["target"].skip("额外出手")
        elif len(hits) != 1:
            checks["target"].skip("非单一伤害目标")
        else:
            enemies = [(e.uid, e.slot) for e in eng.units.values() if e.team != u.team and e.alive]
            pred = pick_single(u.slot, enemies)
            checks["target"].check(pred == hits[0]["uid"], ctx, hits[0]["uid"], pred)
        skill = skills[kind] if kind != "other" else {"id": sid, "multiplier": None}
        if not u.alive:
            diagnostics.append("%s：出手者 %s 在同步状态下已死亡，本条不执行" % (where, actor))
            predicted_hits = []
        else:
            predicted_hits = eng.execute(u, kind, skill, targets=[h["uid"] for h in hits],
                                         judgments=[{"critical": h["critical"], "block": h["block"]} for h in hits],
                                         applied=[h["value"] for h in hits], from_queue=regular)
        dkey = "damage_single" if len(hits) == 1 else "damage_multi"
        for i, h in enumerate(hits):
            p = predicted_hits[i] if i < len(predicted_hits) else None
            if kind == "other":
                checks[dkey].skip("其他技能")
            elif skill["multiplier"] is None:
                checks[dkey].skip("技能倍率未知")
            elif p is None:
                checks[dkey].skip("缺少面板")
            else:
                checks[dkey].check(p == h["value"], ctx, h["value"], p, target=h["uid"],
                                   critical=h["critical"], block=h["block"],
                                   ratio=round(h["value"] / p, 4) if p else None)
        cn = (rec.get("raw") or {}).get("cn") or {}
        actual_v = _num(cn.get("avg"))
        if actual_v is None:
            checks["vigour"].skip("战报缺少该值")
        elif not u.alive:
            checks["vigour"].skip("出手者已死亡")
        else:
            checks["vigour"].check(u.vigour == actual_v, ctx, actual_v, u.vigour)
        if after is not None:
            expected = {t: list(q) for t, q in before.items()}
            if regular and actor in expected[team]:
                expected[team].remove(actor)
            dead = _died(rec, actor)
            expected = {t: [x for x in q if x not in dead] for t, q in expected.items()}
            if expected != after:
                removed, added = [], []
                for t in (0, 1):
                    removed += list((Counter(expected[t]) - Counter(after[t])).elements())
                    added += list((Counter(after[t]) - Counter(expected[t])).elements())
                unexplained.append(dict(ctx, removed=removed, added=added))
        _sync(eng, actor, cn, diagnostics, where)
        _sync_targets(eng, rec, diagnostics, where)
        if after is not None:
            eng.queue.restore(after, eng.queue.last_side)
    return {"status": "诊断（对照模式）", "battle_id": battle.get("battle_id"),
            "checks": [checks[k].result() for k, _ in CHECKS],
            "unexplained_queue_changes": unexplained[:MAX_DIFFS], "unexplained_count": len(unexplained),
            "diagnostics": diagnostics, "unsupported_count": len(eng.unsupported_list),
            "team_speeds": battle.get("team_speeds"), "log": eng.log}
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_replay.py`
Expected: 全部 PASS。若 `test_all_modules_match_on_a_consistent_battle` 的计数不符，逐条打印 `out["checks"]` 核对口径，修实现而不是改断言（断言按规格第 6 节推得）。

- [ ] **Step 5: 全套测试并提交**

Run: `python -m pytest -q`，Expected: 全部 PASS

```bash
git add aoqi_sim/replay.py tests/sim/test_replay.py
git commit -m "feat: 逐步重放与分模块检查"
```

---

### Task 6: 重放输出与命令行

**Files:**
- Modify: `aoqi_sim/replay.py`（新增 `replay_text`、`summarize`、`summary_text`）
- Modify: `battle_sim_main.py`（模块文档、`cmd_replay`、`replay` 子命令）
- Test: `tests/sim/test_replay.py`、`tests/sim/test_sim_main.py`

**Interfaces:**
- Consumes：Task 5 的 `replay` 结果结构。
- Produces：`replay_text(result) -> str`；`summarize(results) -> dict`（键 `battles`：每场 `{"battle_id", "rates": {key: 一致率或 None}}`；`checks`：按模块合计 `{"key", "name", "checked", "matched", "skipped"}`；`unexplained_count`）；`summary_text(summary) -> str`。

- [ ] **Step 1: 写失败的测试**

在 `tests/sim/test_replay.py` 末尾追加：

```python
from aoqi_sim.replay import replay_text, summarize, summary_text


def test_text_and_summary():
    good = replay(make_input(units()), battle(good_records()), {})
    records = good_records()
    records[2]["targets"][0]["raw"]["tn"]["att_hps"] = "-499"
    bad = replay(make_input(units()), battle(records), {})
    text = replay_text(bad)
    assert "伤害（单目标）" in text and "2/3" in text and "第 3 条记录" in text
    s = summarize([good, bad])
    dmg = [c for c in s["checks"] if c["key"] == "damage_single"][0]
    assert (dmg["checked"], dmg["matched"]) == (6, 5)
    assert s["battles"][1]["rates"]["damage_single"] == round(2 / 3, 4)
    assert s["battles"][0]["rates"]["damage_multi"] is None
    assert "伤害（单目标）" in summary_text(s)
```

在 `tests/sim/test_sim_main.py` 末尾追加：

```python
from tests.sim.test_replay import battle as replay_battle, good_records, units as replay_units


def replay_files(tmp_path, name):
    inp = write(tmp_path / ("%s-in.json" % name), make_input(replay_units()))
    insp = write(tmp_path / ("%s-insp.json" % name), {"status": "found", "capture_complete": True,
                                                       "battles": [replay_battle(good_records())]})
    return inp, insp


def test_replay_single_and_multiple(tmp_path):
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    a_in, a_insp = replay_files(tmp_path, "a")
    b_in, b_insp = replay_files(tmp_path, "b")
    assert app.main(["replay", "--input", a_in, "--inspection", a_insp, "--plugins", str(plugins),
                     "--out", str(tmp_path / "one")]) == 0
    assert (tmp_path / "one" / "replay.json").exists() and (tmp_path / "one" / "replay.txt").exists()
    assert app.main(["replay", "--input", a_in, "--inspection", a_insp, "--input", b_in, "--inspection", b_insp,
                     "--plugins", str(plugins), "--out", str(tmp_path / "many")]) == 0
    assert (tmp_path / "many" / "1-synthetic" / "replay.json").exists()
    assert (tmp_path / "many" / "2-synthetic" / "replay.txt").exists()
    summary = json.loads((tmp_path / "many" / "replay-summary.json").read_text(encoding="utf-8"))
    assert len(summary["battles"]) == 2


def test_replay_rejects_unpaired_arguments(tmp_path):
    a_in, a_insp = replay_files(tmp_path, "a")
    assert app.main(["replay", "--input", a_in, "--input", a_in, "--inspection", a_insp,
                     "--out", str(tmp_path / "x")]) == 1
    assert not (tmp_path / "x").exists()
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_replay.py tests/sim/test_sim_main.py`
Expected: FAIL（`ImportError: cannot import name 'replay_text'`；`invalid choice: 'replay'`）

- [ ] **Step 3: 实现**

在 `aoqi_sim/replay.py` 末尾追加：

```python
def _rate(c):
    return round(c["matched"] / c["checked"], 4) if c["checked"] else None


def _skipped_text(skipped):
    return "；".join("%s %d" % (k, v) for k, v in sorted(skipped.items())) or "—"


def replay_text(result):
    lines = ["奥奇传说战报逐步重放（%s）：战报 %s" % (result["status"], result.get("battle_id")),
             "每一步按战报执行并同步，各模块的一致率互不连带；这不是独立预测。",
             "", "模块 | 一致/检验 | 一致率 | 跳过"]
    for c in result["checks"]:
        rate = _rate(c)
        lines.append("%s | %d/%d | %s | %s" % (c["name"], c["matched"], c["checked"],
                                              "—" if rate is None else "%.1f%%" % (rate * 100),
                                              _skipped_text(c["skipped"])))
    lines.append("待解释的队列变化：%d 条" % result["unexplained_count"])
    lines.append("未实现机制记录：%d 处" % result["unsupported_count"])
    for c in result["checks"]:
        if not c["differences"]:
            continue
        lines += ["", "【%s】前 %d 条差异" % (c["name"], min(5, len(c["differences"])))]
        for d in c["differences"][:5]:
            extra = {k: v for k, v in d.items()
                     if k not in ("record", "path", "round", "turn", "unit", "expected", "predicted")}
            lines.append("  第 %s 条记录（大回合 %s，本方回合 %s，%s）：战报 %s，预测 %s %s" % (
                d["record"], d["round"], d["turn"], d["unit"], d["expected"], d["predicted"], extra or ""))
    if result["unexplained_queue_changes"]:
        lines += ["", "【待解释的队列变化】前 5 条"]
        for d in result["unexplained_queue_changes"][:5]:
            lines.append("  第 %s 条记录（%s 出手）：出队 %s，入队 %s" % (
                d["record"], d["unit"], d["removed"] or "无", d["added"] or "无"))
    if result["diagnostics"]:
        lines += ["", "诊断："] + ["  " + x for x in result["diagnostics"]]
    return "\n".join(lines) + "\n"


def summarize(results):
    total = {}
    for r in results:
        for c in r["checks"]:
            t = total.setdefault(c["key"], {"key": c["key"], "name": c["name"], "checked": 0, "matched": 0,
                                            "skipped": {}})
            t["checked"] += c["checked"]
            t["matched"] += c["matched"]
            for k, v in c["skipped"].items():
                t["skipped"][k] = t["skipped"].get(k, 0) + v
    return {"battles": [{"battle_id": r.get("battle_id"), "rates": {c["key"]: _rate(c) for c in r["checks"]}}
                        for r in results],
            "checks": [total[k] for k, _ in CHECKS if k in total],
            "unexplained_count": sum(r["unexplained_count"] for r in results)}


def summary_text(summary):
    lines = ["奥奇传说战报逐步重放汇总：%d 场（诊断，不是独立预测）" % len(summary["battles"]),
             "", "模块 | 一致/检验 | 一致率 | 跳过"]
    for c in summary["checks"]:
        rate = _rate(c)
        lines.append("%s | %d/%d | %s | %s" % (c["name"], c["matched"], c["checked"],
                                              "—" if rate is None else "%.1f%%" % (rate * 100),
                                              _skipped_text(c["skipped"])))
    lines.append("待解释的队列变化：%d 条" % summary["unexplained_count"])
    names = [n for _, n in CHECKS]
    lines += ["", "每场一致率：战报 | " + " | ".join(names)]
    for b in summary["battles"]:
        lines.append("%s | %s" % (b["battle_id"], " | ".join(
            "—" if b["rates"].get(k) is None else "%.0f%%" % (b["rates"][k] * 100) for k, _ in CHECKS)))
    return "\n".join(lines) + "\n"
```

`battle_sim_main.py`：

1. 模块文档的子命令列表追加一行：`  replay       逐步重放：按战报逐条执行并同步，分模块统计一致率（可一次多场）`。
2. 导入加：`import re` 与 `from aoqi_sim.replay import replay, replay_text, summarize, summary_text`。
3. 在 `cmd_compare` 之后新增：

```python
def cmd_replay(a):
    inputs, inspections = a.input or [], a.inspection or []
    if not inputs or len(inputs) != len(inspections):
        raise ValueError("--input 与 --inspection 必须成对给出（现在 %d 个对 %d 个）" % (len(inputs), len(inspections)))
    pairs = [(_read_json(i), load_battle(s, a.battle), i, s) for i, s in zip(inputs, inspections)]
    plugins = load_dir(a.plugins)
    out, results = Path(a.out), []
    for n, (inp, battle, ipath, spath) in enumerate(pairs, 1):
        r = replay(inp, battle, plugins)
        r["input"], r["inspection"] = ipath, spath
        name = re.sub(r"[^0-9A-Za-z_.-]+", "_", str(battle.get("battle_id") or "battle"))
        target = out if len(pairs) == 1 else out / ("%d-%s" % (n, name))
        _write(target, {"replay.json": _dump(r), "replay.txt": replay_text(r)})
        results.append(r)
    if len(results) > 1:
        s = summarize(results)
        _write(out, {"replay-summary.json": _dump(s), "replay-summary.txt": summary_text(s)})
    print("重放完成：%d 场，结果在 %s" % (len(results), a.out))
    return 0
```

4. 在 `main` 中 `for name, helptext in ...` 循环之后加：

```python
    rp = sub.add_parser("replay", help="逐步重放：按战报逐条执行并分模块统计一致率")
    rp.add_argument("--input", action="append", help="战斗输入 JSON，可重复，与 --inspection 按顺序配对")
    rp.add_argument("--inspection", action="append", help="战报检查结果 JSON，可重复")
    rp.add_argument("--battle", type=int, default=1)
    rp.add_argument("--plugins", default=str(HERE / "plugins"))
    rp.add_argument("--out", required=True, help="输出目录")
```

5. 把 `main` 末尾的 `return cmd_compare(a)` 改为：

```python
        if a.command == "replay":
            return cmd_replay(a)
        return cmd_compare(a)
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_replay.py tests/sim/test_sim_main.py`
Expected: 全部 PASS

- [ ] **Step 5: 全套测试并提交**

Run: `python -m pytest -q`，Expected: 全部 PASS

```bash
git add aoqi_sim/replay.py battle_sim_main.py tests/sim/test_replay.py tests/sim/test_sim_main.py
git commit -m "feat: 重放报告、多场汇总与 replay 命令"
```

---

### Task 7: 14 场真实战报重放与文档

只在本地运行，真实数据和输出不提交。

**Files:**
- Modify: `docs/research/2026-10-02-shenyunsiling-controlled-notes.md`
- Modify: `CLAUDE.md`
- Modify: `docs/superpowers/plans/2026-10-01-battle-simulator-roadmap.md`（第 13 节）
- Modify: `aoqi_sim/rules/__init__.py`（按结果更新 `RULE_STATUS`）

- [ ] **Step 1: 重新生成 14 场检查结果（带新字段）**

```bash
for t in 104320 104417 104445 120523 120551 120609 120629 120725 121112 124809 124836 125213 125230; do python battle_report_main.py --pcap capture/roster-20261002-$t.pcapng --out output/battle/roster-20261002-$t; done
python battle_report_main.py --pcap capture/roster-20261002-000551.pcapng --out output/battle/sample-20261002-000551
```

Expected：每场退出码 0；`battle-inspection.json` 的动作带 `queue_after`，战报带 `team_speeds`，`limitations` 中没有「行动队列」开头的说明。

- [ ] **Step 2: 运行重放**

灵初路因加德 4 场用 `output/sim/<场次>-input.json`，神运死令 10 场用带场景插件的 `output/sim/<场次>-input-plugin.json`。现有输入是在引擎改动前生成的，结构不变，可以直接用。

```bash
python battle_sim_main.py replay --input output/sim/104320-input.json --inspection output/battle/roster-20261002-104320/battle-inspection.json --input output/sim/104417-input.json --inspection output/battle/roster-20261002-104417/battle-inspection.json --input output/sim/104445-input.json --inspection output/battle/roster-20261002-104445/battle-inspection.json --input output/sim/000551-input.json --inspection output/battle/sample-20261002-000551/battle-inspection.json --out output/sim/replay-lingchu
python battle_sim_main.py replay --input output/sim/120523-input-plugin.json --inspection output/battle/roster-20261002-120523/battle-inspection.json --input output/sim/120551-input-plugin.json --inspection output/battle/roster-20261002-120551/battle-inspection.json --input output/sim/120609-input-plugin.json --inspection output/battle/roster-20261002-120609/battle-inspection.json --input output/sim/120629-input-plugin.json --inspection output/battle/roster-20261002-120629/battle-inspection.json --input output/sim/120725-input-plugin.json --inspection output/battle/roster-20261002-120725/battle-inspection.json --input output/sim/121112-input-plugin.json --inspection output/battle/roster-20261002-121112/battle-inspection.json --input output/sim/124809-input-plugin.json --inspection output/battle/roster-20261002-124809/battle-inspection.json --input output/sim/124836-input-plugin.json --inspection output/battle/roster-20261002-124836/battle-inspection.json --input output/sim/125213-input-plugin.json --inspection output/battle/roster-20261002-125213/battle-inspection.json --input output/sim/125230-input-plugin.json --inspection output/battle/roster-20261002-125230/battle-inspection.json --out output/sim/replay-shenyun
```

Expected：两条命令退出码 0，各自生成 `replay-summary.txt`。任何一场崩溃都先按 superpowers:systematic-debugging 查原因，修代码并补合成测试，再重跑。

- [ ] **Step 3: 阅读结果并核对口径**

读两份 `replay-summary.txt` 与每场 `replay.txt`。至少核对：
- 队列初始化的差异是否都能归入「一回合多次行动」「神使/关联推断」两类；不能归类的逐条记下。
- 回合交替的差异，与同一方连续多个回合的位置是否对得上。
- 伤害（单目标）在灵初关的一致率与比值分布；神运死令的伤害应主要跳过「缺少面板」。
- 气势差异是否集中在灵初单位（灵初被动：攻击不增加自身气势）。

- [ ] **Step 4: 更新文档与规则状态**

1. `docs/research/2026-10-02-shenyunsiling-controlled-notes.md`：把「本样本 `or`/`fr` 的全部字段里没有队列类字段……」一句改为：每条精灵出手带 `seqa`/`seqb`（出手后双方剩余常规队列）、`fbs`（常规出手）、`pr`（每方累计回合序号），旧口径的「0/10」因此不能用来排除候选。在出手顺序一节末尾新增「逐步重放（14 场）」小节：两张汇总表（灵初、神运死令）、Step 3 的核对结论、尚未解释的现象。只写 raceId、格子、场次编号，不写账号与实例信息。
2. `aoqi_sim/rules/__init__.py`：若两类样本的队列初始化在排除「一回合多次行动」「神使」后全部一致，把「出手顺序」改为 `"部分验证（2 种阵容配置，队列按格子编号；多次行动与中途出队待研究）"`；若先手方全部一致，把「先手方」改为 `"部分验证（2 种阵容配置，全员速度高者先手）"`。否则保持「待验证」，并在研究笔记写明原因。
3. `CLAUDE.md`：
   - 战报一段补充「精灵出手映射 `from_normal_queue`（`fbs`）与 `queue_after`（`seqa`/`seqb`，按单位 id 核对队伍）；`pr` 是每方累计回合序号；战报层有 `team_speeds`」。
   - 通用引擎一段把「`engine.py` 固定主循环（大回合 → 小回合双方交替出手）」改为「（大回合 → 双方常规队列按回合轮流出手）」，并补一句「`replay.py` 逐步重放：按战报执行、同步，分模块统计一致率」。
   - 「常用命令」里在 `compare` 之后加一行：`python battle_sim_main.py replay --input output/sim/input.json --inspection output/battle/sample-1/battle-inspection.json --out output/sim/replay-1`。
   - 项目概述中 `battle_sim_main.py` 一条，把子命令列表补上 `replay`。
4. 路线图第 13 节末尾追加一段「2026-10-02 行动队列与逐步重放」，写明：新发现的字段、14 场重放的模块一致率摘要、规则状态变化、下一轮（技能建模）的输入清单。

- [ ] **Step 5: 全套测试并提交**

Run: `python -m pytest -q`，Expected: 全部 PASS

```bash
git add docs/research/2026-10-02-shenyunsiling-controlled-notes.md CLAUDE.md docs/superpowers/plans/2026-10-01-battle-simulator-roadmap.md aoqi_sim/rules/__init__.py
git commit -m "docs: 14 场战报逐步重放结果与出手顺序结论更正"
```
