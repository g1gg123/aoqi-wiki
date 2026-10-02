# 通用对战模拟引擎（骨架优先）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 做出通用对战模拟引擎的骨架：固定主循环 + 时机钩子 + JSON 插件积木，能从阵型代码或战报生成输入、完整跑完一场战斗，并与真实战报逐条对照、定位第一处差异。

**Architecture:** 新代码在 `aoqi_sim/` 中：`model.py`（输入结构与校验）→ `rules/`（可替换规则模块）→ `effects.py`/`plugins.py`（积木与插件）→ `engine.py`（主循环）→ `inputs.py`（输入来源）→ `compare.py`（战报对照），入口 `battle_sim_main.py`。已验证的 `aoqi_sim/initial.py`、`damage.py`、`sources.py` 保持原位，由新模块导入复用，原入口行为不变。设计文档拟定的 `hooks.py` 不单独建文件：时机常量在 `plugins.py`，分发在 `engine.fire`，二者体量都很小。

**Tech Stack:** Python 3.8 标准库（`random`、`json`、`copy`、`math`）、pytest；复用 `aoqi_client` 的阵型代码、面板、资源模块。

**Spec:** `docs/superpowers/specs/2026-10-02-battle-engine-design.md`

## Global Constraints

- 代码兼容 Python 3.8：不用 `list[int]` 这类运行时泛型注解，不用 `match`，不用 `str.removeprefix`。
- 代码注释、日志、报错信息一律使用简体中文；字符串格式化沿用仓库的 `%` 写法。
- 战斗输入、插件、敌方阵容都是 JSON；读取用 `encoding="utf-8-sig"`，写出用 `utf-8`、`ensure_ascii=False`。
- 每方最多 9 格，格子编号 0–8；战报坐标换算为 `slot = y * 3 + x`（已用灵初路因加德第三阵布阵 `ps` 与战报坐标核对）。
- 回合达到上限仍未分出胜负：挑战方（`scene.challenger`，默认 0 即我方）判负。
- 遇到未实现的机制：记录「不支持」并继续运行，不静默跳过。
- 配置中出现未知积木、未知字段、未知选择器、未知时机：拒绝加载并指出位置。
- 面板（已含养成）与战斗中加成分开存储，不重复叠加。
- 测试只用合成数据；真实抓包、`output/`、`cache/`、`capture/` 不提交。
- 每个任务末尾的提交步骤，执行前需先征得用户同意（仓库约定：用户要求时才提交）。

## Review Focus

1. 手写的战斗输入有错（缺生命、重复格子、关联对象不存在、引用不存在的插件）：应给出指向具体位置的中文报错，而不是堆栈。→ Task 1、Task 4 的测试覆盖。
2. 敌方面板缺失（如神运死令敌人）：涉及它的伤害标记「不支持」，战斗继续而不崩溃。→ Task 4 `test_missing_panel_marks_unsupported_and_hits_round_limit`。
3. 双方都打不出伤害（倍率未知或面板缺失）：应跑到回合上限、判挑战方负，而不是死循环。→ 同上测试。
4. 插件互相触发形成循环（受击反击再受击……）：应在触发深度超限时报错。→ Task 4 `test_trigger_loop_raises`。
5. 阵型代码里有未拥有的精灵、或同一本体有多只：未拥有的跳过并警告，多只默认取战斗力最高者，可指定实例。→ Task 6 的测试。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `aoqi_sim/model.py` | BattleInput 结构常量、`normalize_input` 校验与补全 |
| `aoqi_sim/rules/__init__.py` | 默认规则、规则验证状态、`merge_rules` |
| `aoqi_sim/rules/order.py` | 小回合内出手顺序、先手方 |
| `aoqi_sim/rules/target.py` | 单体选目标 |
| `aoqi_sim/rules/choice.py` | 技能选择与气势变化 |
| `aoqi_sim/rules/judge.py` | 暴击/格挡判定（随机或注入） |
| `aoqi_sim/rules/hit.py` | 单次伤害（复用 `damage.py` 的减法公式） |
| `aoqi_sim/effects.py` | 积木注册、校验与执行 |
| `aoqi_sim/plugins.py` | 插件加载校验、条件匹配、目标选择 |
| `aoqi_sim/engine.py` | 主循环、出手流程、钩子分发、安全保护 |
| `aoqi_sim/inputs.py` | 战报 / 阵型代码 + 背包 / 敌方阵容 → BattleInput |
| `aoqi_sim/compare.py` | 判定注入、逐条对照、出手顺序研究辅助 |
| `battle_sim_main.py` | 命令行：from-report、from-code、run、compare |
| `plugins/scene/shenyunsiling-4.json` | 示例场景插件 |
| `tests/sim/simbuild.py` | 测试辅助：构造单位与输入 |
| `tests/sim/test_model.py`、`test_rules.py`、`test_plugins.py`、`test_engine.py`、`test_inputs.py`、`test_compare.py`、`test_sim_main.py` | 对应测试 |

---

### Task 1: 战斗输入模型与校验

**Files:**
- Create: `aoqi_sim/model.py`
- Create: `tests/sim/simbuild.py`
- Test: `tests/sim/test_model.py`

**Interfaces:**
- Consumes: 无
- Produces:
  - `InputError(ValueError)`
  - 常量 `PANEL_KEYS`（15 项面板字段名元组）、`STATS = ("超物攻", "超魔攻", "超物防", "超魔防")`、`SKILL_KINDS = ("normal", "ultimate")`、`RELATIONS = ("契约", "召唤", "神使")`、`DEFAULT_SCENE`（dict）
  - `uid_of(team, fighter_id) -> str`，格式 `"队伍:单位ID"`
  - `normalize_input(data) -> (dict, list)`：返回补全后的新输入和警告列表，不修改入参；结构不对时抛 `InputError`
  - 测试辅助 `make_unit(team, fid, slot, **kw) -> dict`、`make_input(units, heroes=None, **scene) -> dict`

- [ ] **Step 1: 写测试辅助**

`tests/sim/simbuild.py`：

```python
"""测试用的战斗输入构造工具（合成数据）。"""


def make_unit(team, fid, slot, hp=1000, pa=600, ma=100, pd=100, md=100, speed=100,
              normal=1.0, ultimate=2.0, start_vigour=0, **extra):
    unit = {
        "uid": "%d:%s" % (team, fid), "team": team, "fighter_id": fid, "race_id": 1,
        "name": "单位%s" % fid, "slot": slot,
        "panel": {"生命": hp, "速度": speed, "超物攻": pa, "超魔攻": ma, "超物防": pd, "超魔防": md,
                  "暴击率": 0.0, "防暴率": 0.0, "格挡率": 0.0, "破击率": 0.0, "起始气势": start_vigour},
        "skills": {"normal": {"id": 100 + fid, "multiplier": normal},
                   "ultimate": {"id": 200 + fid, "multiplier": ultimate}},
        "relation": None, "plugins": [], "tags": [], "initial": None,
    }
    unit.update(extra)
    return unit


def make_input(units, heroes=None, **scene):
    sc = {"seed": 0, "max_rounds": 20, "challenger": 0, "plugins": {"0": [], "1": []},
          "rules": {}, "lineup": None, "resources": {"0": {}, "1": {}}, "stop_on_unsupported": False}
    sc.update(scene)
    return {"version": 1, "units": units, "heroes": heroes or {"0": None, "1": None},
            "scene": sc, "sources": {}}
```

- [ ] **Step 2: 写失败测试**

`tests/sim/test_model.py`：

```python
import copy

import pytest

from aoqi_sim.model import InputError, normalize_input, uid_of
from tests.sim.simbuild import make_input, make_unit


def base():
    return make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])


def test_normalize_fills_defaults_and_keeps_input():
    data = base()
    del data["units"][0]["tags"]
    del data["scene"]["resources"]
    snapshot = copy.deepcopy(data)
    out, warnings = normalize_input(data)
    assert data == snapshot                         # 不修改入参
    assert out["units"][0]["tags"] == [] and out["scene"]["resources"] == {"0": {}, "1": {}}
    assert warnings == [] and uid_of(1, 2) == "1:2"


@pytest.mark.parametrize("mutate, message", [
    (lambda d: d.update(version=2), "version=1"),
    (lambda d: d["units"][0].pop("slot"), "units[0] 缺少 slot"),
    (lambda d: d["units"][0].update(slot=9), "slot 应为 0–8"),
    (lambda d: d["units"][1].update(uid="0:1"), "uid 0:1 重复"),
    (lambda d: d["units"][0]["panel"].update(攻击=1), "未知字段：攻击"),
    (lambda d: d["units"][0].update(panel=None), "需要面板生命或开战值"),
    (lambda d: d["units"][0]["skills"].pop("ultimate"), "skills.ultimate"),
    (lambda d: d["units"][0].update(relation={"kind": "契约", "owner": "0:9"}), "关联对象 0:9 不存在"),
    (lambda d: d["units"].append(make_unit(0, 3, 0)), "0 号格有多个单位"),
    (lambda d: d.update(units=[make_unit(0, 1, 0)]), "阵营 1 没有单位"),
    (lambda d: d["scene"].update(max_rounds=0), "max_rounds"),
    (lambda d: d["scene"]["plugins"].update({"0": "x"}), "plugins"),
    (lambda d: d["scene"].update(stop_on_unsupported="是"), "stop_on_unsupported"),
])
def test_invalid_inputs_point_to_location(mutate, message):
    data = base()
    mutate(data)
    with pytest.raises(InputError, match=message):
        normalize_input(data)


def test_related_unit_may_share_slot_and_lineup_warns():
    data = base()
    data["units"].append(make_unit(0, 3, 0, relation={"kind": "神使", "owner": "0:1"}))
    data["units"].extend(make_unit(0, 10 + n, n + 1) for n in range(6))
    data["scene"]["lineup"] = "6+1"
    out, warnings = normalize_input(data)
    assert len(out["units"]) == 9
    assert warnings == ["阵营 0 的主体单位有 7 个，超过上阵规则 6+1"]


def test_unit_without_panel_but_with_initial_is_allowed():
    data = base()
    data["units"][1].update(panel=None, initial={"max_hp": 5000, "hp": 5000, "vigour": 100})
    out, _ = normalize_input(data)
    assert out["units"][1]["initial"]["shield"] == 0


def test_heroes_accept_int_keys_and_validate_fields():
    data = base()
    data["heroes"] = {0: {"skill_id": 306260, "stats": 25000, "hp": 50000, "damage_up": 0.25,
                          "damage_taken_down": 0.2, "parsed": True}}
    out, _ = normalize_input(data)
    assert out["heroes"]["0"]["stats"] == 25000 and out["heroes"]["1"] is None
    data["heroes"] = {"0": {"skill_id": 1, "stats": "多"}}
    with pytest.raises(InputError, match="heroes.0.stats"):
        normalize_input(data)
```

- [ ] **Step 3: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_model.py`
Expected: FAIL，`ModuleNotFoundError: No module named 'aoqi_sim.model'`

- [ ] **Step 4: 实现 `aoqi_sim/model.py`**

```python
"""对战输入 BattleInput 的结构与校验。

BattleInput 是纯 dict（便于 JSON 往返）：
{
  "version": 1,
  "units": [单位, ...],
  "heroes": {"0": 英雄技或 None, "1": 英雄技或 None},
  "scene": {"seed", "max_rounds", "challenger", "plugins": {"0": [插件ID], "1": [...]},
            "rules": {规则覆盖}, "lineup": "6+1" 等或 None, "resources": {"0": {名称: {"value", "max"}}},
            "stop_on_unsupported": 遇到未实现的机制是否立即中止（默认 false：记录并继续）},
  "sources": {来源说明，引擎不读取}
}
单位：{"uid", "team", "fighter_id", "race_id", "name", "slot", "panel", "skills",
       "relation", "plugins", "tags", "initial"}
英雄技：{"skill_id", "stats"（四项超属性定值）, "hp"（生命定值）, "damage_up", "damage_taken_down", "parsed"}
"""
import copy
import re

PANEL_KEYS = ("生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防", "暴击率", "防暴率", "命中率",
              "闪避率", "破击率", "格挡率", "强化之力", "抵抗之力", "起始气势")
STATS = ("超物攻", "超魔攻", "超物防", "超魔防")
SKILL_KINDS = ("normal", "ultimate")
RELATIONS = ("契约", "召唤", "神使")
DEFAULT_SCENE = {"seed": 0, "max_rounds": 20, "challenger": 0, "plugins": {"0": [], "1": []},
                 "rules": {}, "lineup": None, "resources": {"0": {}, "1": {}}, "stop_on_unsupported": False}
_LINEUP = re.compile(r"^(\d)\+(\d)$")


class InputError(ValueError):
    pass


def uid_of(team, fighter_id):
    return "%d:%s" % (team, fighter_id)


def _num(v):
    return isinstance(v, (int, float)) and not isinstance(v, bool)


def normalize_input(data):
    """校验并补全战斗输入，返回 (新输入, 警告列表)；不修改入参。"""
    if not isinstance(data, dict) or data.get("version") != 1:
        raise InputError("战斗输入应为 version=1 的对象")
    out = copy.deepcopy(data)
    units = out.get("units")
    if not isinstance(units, list) or not units:
        raise InputError("units 应为非空列表")
    seen = {}
    for n, u in enumerate(units):
        _check_unit(u, "units[%d]" % n)
        if u["uid"] in seen:
            raise InputError("units[%d]：uid %s 重复" % (n, u["uid"]))
        seen[u["uid"]] = u
    for n, u in enumerate(units):
        rel = u["relation"]
        if rel is not None:
            owner = seen.get(rel["owner"])
            if owner is None or owner["team"] != u["team"]:
                raise InputError("units[%d]：关联对象 %s 不存在或不在同一阵营" % (n, rel["owner"]))
    _check_slots(units)
    for team in (0, 1):
        if not any(u["team"] == team for u in units):
            raise InputError("阵营 %d 没有单位" % team)
    out["heroes"] = _check_heroes(out.get("heroes"))
    out["scene"] = _check_scene(out.get("scene"))
    out.setdefault("sources", {})
    return out, _lineup_warnings(units, out["scene"])


def _check_unit(u, where):
    if not isinstance(u, dict):
        raise InputError("%s 应为对象" % where)
    for key in ("uid", "team", "fighter_id", "race_id", "name", "slot", "skills"):
        if key not in u:
            raise InputError("%s 缺少 %s" % (where, key))
    if u["team"] not in (0, 1):
        raise InputError("%s：team 应为 0 或 1" % where)
    slot = u["slot"]
    if not isinstance(slot, int) or isinstance(slot, bool) or not 0 <= slot <= 8:
        raise InputError("%s：slot 应为 0–8" % where)
    for key, default in (("panel", None), ("relation", None), ("plugins", []), ("tags", []), ("initial", None)):
        u.setdefault(key, copy.deepcopy(default))
    panel = u["panel"]
    if panel is not None:
        if not isinstance(panel, dict):
            raise InputError("%s.panel 应为对象" % where)
        unknown = sorted(set(panel) - set(PANEL_KEYS))
        if unknown:
            raise InputError("%s.panel 有未知字段：%s" % (where, "、".join(unknown)))
        for k, v in panel.items():
            if v is not None and not _num(v):
                raise InputError("%s.panel.%s 应为数值" % (where, k))
    initial = u["initial"]
    if initial is not None:
        if not isinstance(initial, dict):
            raise InputError("%s.initial 应为对象" % where)
        for k in ("max_hp", "hp", "vigour"):
            if not _num(initial.get(k)):
                raise InputError("%s.initial.%s 应为数值" % (where, k))
        initial.setdefault("shield", 0)
    has_hp = panel is not None and _num(panel.get("生命")) and panel["生命"] > 0
    if not has_hp and initial is None:
        raise InputError("%s：需要面板生命或开战值 initial" % where)
    skills = u["skills"]
    for kind in SKILL_KINDS:
        s = skills.get(kind) if isinstance(skills, dict) else None
        if not isinstance(s, dict) or "id" not in s or "multiplier" not in s:
            raise InputError("%s.skills.%s 应包含 id 与 multiplier" % (where, kind))
        if s["multiplier"] is not None and not _num(s["multiplier"]):
            raise InputError("%s.skills.%s.multiplier 应为数值或 null" % (where, kind))
    rel = u["relation"]
    if rel is not None and (not isinstance(rel, dict) or rel.get("kind") not in RELATIONS or not rel.get("owner")):
        raise InputError("%s.relation 应为 {kind: 契约/召唤/神使, owner: uid}" % where)
    for key in ("plugins", "tags"):
        if not isinstance(u[key], list) or not all(isinstance(x, str) for x in u[key]):
            raise InputError("%s.%s 应为字符串列表" % (where, key))


def _check_slots(units):
    groups = {}
    for u in units:
        groups.setdefault((u["team"], u["slot"]), []).append(u)
    for (team, slot), group in groups.items():
        uids = {u["uid"] for u in group}
        mains = [u for u in group if not (u["relation"] and u["relation"]["owner"] in uids)]
        if len(mains) > 1:
            raise InputError("阵营 %d 的 %d 号格有多个单位（只有关联单位可以同格）" % (team, slot))


def _check_heroes(heroes):
    out = {"0": None, "1": None}
    for key, hero in (heroes or {}).items():
        key = str(key)
        if key not in out:
            raise InputError("heroes 的键应为 0 或 1")
        if hero is None:
            continue
        if not isinstance(hero, dict):
            raise InputError("heroes.%s 应为对象或 null" % key)
        for field, optional in (("skill_id", False), ("stats", False), ("hp", False),
                                ("damage_up", True), ("damage_taken_down", True)):
            v = hero.get(field)
            if v is None and optional:
                continue
            if not _num(v):
                raise InputError("heroes.%s.%s 应为数值" % (key, field))
        out[key] = dict(hero)
    return out


def _check_scene(scene):
    out = copy.deepcopy(DEFAULT_SCENE)
    for key, value in (scene or {}).items():
        if key not in out:
            raise InputError("scene 有未知字段：%s" % key)
        out[key] = value
    if not isinstance(out["seed"], int):
        raise InputError("scene.seed 应为整数")
    if not isinstance(out["max_rounds"], int) or out["max_rounds"] < 1:
        raise InputError("scene.max_rounds 应为正整数")
    if out["challenger"] not in (0, 1):
        raise InputError("scene.challenger 应为 0 或 1")
    plugins = out["plugins"]
    if not isinstance(plugins, dict) or any(not isinstance(plugins.get(k, []), list) for k in plugins):
        raise InputError("scene.plugins 应为 {\"0\": [插件ID], \"1\": [插件ID]}")
    out["plugins"] = {"0": list(plugins.get("0", [])), "1": list(plugins.get("1", []))}
    if not isinstance(out["rules"], dict):
        raise InputError("scene.rules 应为对象")
    if not isinstance(out["stop_on_unsupported"], bool):
        raise InputError("scene.stop_on_unsupported 应为 true 或 false")
    if out["lineup"] is not None and not _LINEUP.match(str(out["lineup"])):
        raise InputError("scene.lineup 应为「主体数+关联数」，例如 6+1")
    resources = out["resources"] or {}
    out["resources"] = {"0": dict(resources.get("0", {})), "1": dict(resources.get("1", {}))}
    return out


def _lineup_warnings(units, scene):
    if scene["lineup"] is None:
        return []
    mains_max, related_max = [int(x) for x in _LINEUP.match(scene["lineup"]).groups()]
    team = scene["challenger"]
    mains = [u for u in units if u["team"] == team and u["relation"] is None]
    related = [u for u in units if u["team"] == team and u["relation"] is not None]
    warnings = []
    if len(mains) > mains_max:
        warnings.append("阵营 %d 的主体单位有 %d 个，超过上阵规则 %s" % (team, len(mains), scene["lineup"]))
    if len(related) > related_max:
        warnings.append("阵营 %d 的关联单位有 %d 个，超过上阵规则 %s" % (team, len(related), scene["lineup"]))
    return warnings
```

- [ ] **Step 5: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_model.py`
Expected: PASS（17 项）

- [ ] **Step 6: 提交（先征得用户同意）**

```bash
git add aoqi_sim/model.py tests/sim/simbuild.py tests/sim/test_model.py
git commit -m "feat: 对战输入模型与校验"
```

---

### Task 2: 可替换规则模块

**Files:**
- Create: `aoqi_sim/rules/__init__.py`、`aoqi_sim/rules/order.py`、`aoqi_sim/rules/target.py`、`aoqi_sim/rules/choice.py`、`aoqi_sim/rules/judge.py`、`aoqi_sim/rules/hit.py`
- Test: `tests/sim/test_rules.py`

**Interfaces:**
- Consumes: `aoqi_sim.model.InputError`；`aoqi_sim.damage.damage(attack, defense, multiplier, damage_up, damage_taken_down)`
- Produces:
  - `rules.DEFAULT_RULES`（dict）、`rules.RULE_STATUS`（dict）、`rules.merge_rules(overrides) -> dict`（未知键或非法取值抛 `InputError`）
  - `order.side_order(units, rule) -> list[uid]`：`units` 为有 `uid/slot/speed` 属性的对象列表
  - `order.first_side(speed_sum, rule, challenger) -> int`
  - `target.row_of(slot)`、`target.depth_of(slot)`、`target.pick_single(attacker_slot, enemies) -> uid 或 None`，`enemies` 为 `[(uid, slot)]`
  - `choice.choose_skill(vigour, skills, rules) -> "normal"/"ultimate"`、`choice.vigour_after(vigour, kind, rules) -> int`
  - `judge.Judge(seed=0, injected=None)`，方法 `decide(actor, target) -> {"critical", "block", "injected"}`；`actor/target` 需有 `uid` 与 `panel`（dict）属性；注入键为 `(攻方uid, 守方uid, 第n次)`
  - `hit.hit_damage(attack, defense, multiplier, damage_up, damage_taken_down, critical, block, rules) -> (int, list[str])`

- [ ] **Step 1: 写失败测试**

`tests/sim/test_rules.py`：

```python
import pytest

from aoqi_sim.model import InputError
from aoqi_sim.rules import DEFAULT_RULES, RULE_STATUS, merge_rules
from aoqi_sim.rules.choice import choose_skill, vigour_after
from aoqi_sim.rules.hit import hit_damage
from aoqi_sim.rules.judge import Judge
from aoqi_sim.rules.order import first_side, side_order
from aoqi_sim.rules.target import pick_single


class U(object):
    def __init__(self, uid, slot, speed=100, panel=None):
        self.uid, self.slot, self.speed, self.panel = uid, slot, speed, panel or {}


def test_merge_rules_validates():
    assert merge_rules({"order": "speed"})["order"] == "speed"
    assert merge_rules(None) == DEFAULT_RULES and RULE_STATUS["开战生命"] == "已验证"
    with pytest.raises(InputError, match="未知规则项"):
        merge_rules({"顺序": 1})
    with pytest.raises(InputError, match="order"):
        merge_rules({"order": "random"})


def test_side_order_and_first_side():
    units = [U("0:1", 4, 300), U("0:2", 0, 100), U("0:3", 2, 200)]
    assert side_order(units, "slot") == ["0:2", "0:3", "0:1"]
    assert side_order(units, "speed") == ["0:1", "0:3", "0:2"]
    assert first_side({0: 8412, 1: 7998}, "team_speed", 0) == 0
    assert first_side({0: 100, 1: 200}, "team_speed", 0) == 1
    assert first_side({0: 100, 1: 100}, "team_speed", 1) == 1
    assert first_side({0: 1, 1: 9}, "challenger", 0) == 0


def test_pick_single_prefers_same_row_front():
    # 格子 = y*3 + x；横排为 x（slot % 3），纵深为 y（slot // 3）
    enemies = [("1:a", 7), ("1:b", 4), ("1:c", 0)]
    assert pick_single(1, enemies) == "1:b"          # 攻方在横排 1：同排中纵深最浅的是 4
    assert pick_single(2, [("1:a", 7), ("1:c", 0)]) == "1:a"   # 横排 2 没人：取距离为 1 的横排 1
    assert pick_single(0, []) is None


def test_choose_skill_and_vigour():
    skills = {"normal": {"id": 1, "multiplier": 1.0}, "ultimate": {"id": 2, "multiplier": 2.0}}
    assert choose_skill(99, skills, DEFAULT_RULES) == "normal"
    assert choose_skill(100, skills, DEFAULT_RULES) == "ultimate"
    no_ult = {"normal": skills["normal"], "ultimate": {"id": None, "multiplier": None}}
    assert choose_skill(300, no_ult, DEFAULT_RULES) == "normal"
    assert vigour_after(130, "ultimate", DEFAULT_RULES) == 0
    assert vigour_after(130, "ultimate", dict(DEFAULT_RULES, ult_cost=100)) == 30
    assert vigour_after(50, "normal", DEFAULT_RULES) == 100


def test_judge_random_is_reproducible_and_injection_wins():
    a = U("0:1", 0, panel={"暴击率": 0.5, "破击率": 0.0})
    t = U("1:2", 0, panel={"防暴率": 0.0, "格挡率": 0.0})
    seq1 = [Judge(seed=7).decide(a, t)["critical"] for _ in range(1)]
    j1, j2 = Judge(seed=7), Judge(seed=7)
    assert [j1.decide(a, t)["critical"] for _ in range(20)] == [j2.decide(a, t)["critical"] for _ in range(20)]
    assert seq1 in ([True], [False])
    sure = Judge(seed=0)
    always = U("0:9", 0, panel={"暴击率": 1.96})
    assert sure.decide(always, t) == {"critical": True, "block": False, "injected": False}
    forced = Judge(seed=0, injected={("0:1", "1:2", 2): {"critical": False, "block": True}})
    forced.decide(a, t)
    assert forced.decide(a, t) == {"critical": False, "block": True, "injected": True}


def test_hit_damage_subtractive_and_approximations():
    assert hit_damage(649534, 405794, 1.0, 0.25, 0.2, False, False, DEFAULT_RULES) == (255927, [])
    value, notes = hit_damage(600, 100, 1.0, 0, 0, True, True, DEFAULT_RULES)
    assert value == int(500 * 1.96 * 0.5) and notes == ["暴击倍率为近似值", "格挡倍率为近似值"]
    assert hit_damage(100, 600, 1.0, 0, 0, False, False, DEFAULT_RULES) == (0, ["攻击低于防御，按 0 计（待验证）"])
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_rules.py`
Expected: FAIL，`ModuleNotFoundError: No module named 'aoqi_sim.rules'`

- [ ] **Step 3: 实现规则模块**

`aoqi_sim/rules/__init__.py`：

```python
"""可替换的规则模块。每项规则独立，带验证状态；scene.rules 可覆盖默认值。"""
from ..model import InputError

DEFAULT_RULES = {
    "order": "slot",             # 小回合内各方出手顺序：slot 按格子编号 / speed 按速度降序（待研究）
    "first": "team_speed",       # 每个小回合的先手方：team_speed 全员速度高者 / challenger 挑战方（待研究）
    "target": "front_same_row",  # 单体选目标（待研究）
    "ult_threshold": 100,        # 气势达到该值放超杀（待研究）
    "ult_cost": "all",           # 放超杀后的气势：all 清零 / 数值 扣除（待研究）
    "normal_gain": 50,           # 普攻后自身气势增加（待研究）
    "crit_factor": 1.96,         # 暴击倍率（近似，实测约 1.96 并另有常数项）
    "block_factor": 0.5,         # 格挡倍率（近似）
}

RULE_STATUS = {
    "开战生命": "已验证",
    "伤害公式": "部分验证（减法、攻防同系数、增减伤加法已确认）",
    "暴击": "近似",
    "格挡": "近似",
    "出手顺序": "待研究",
    "先手方": "待研究",
    "选目标": "待研究",
    "技能选择与气势": "待研究",
    "命中暴击格挡概率": "待研究",
}

_CHOICES = {"order": ("slot", "speed"), "first": ("team_speed", "challenger"), "target": ("front_same_row",)}


def merge_rules(overrides):
    out = dict(DEFAULT_RULES)
    for key, value in (overrides or {}).items():
        if key not in DEFAULT_RULES:
            raise InputError("未知规则项：%s" % key)
        out[key] = value
    for key, allowed in _CHOICES.items():
        if out[key] not in allowed:
            raise InputError("规则 %s 应为 %s 之一" % (key, "、".join(allowed)))
    if out["ult_cost"] != "all" and not isinstance(out["ult_cost"], (int, float)):
        raise InputError("规则 ult_cost 应为 all 或数值")
    return out
```

`aoqi_sim/rules/order.py`：

```python
"""小回合内的出手顺序与先手方（待研究，见设计文档 3.3）。"""


def side_order(units, rule):
    """units：一方可出手单位（有 uid/slot/speed 属性）。返回 uid 列表。"""
    if rule == "speed":
        key = lambda u: (-(u.speed or 0), u.slot, u.uid)
    else:
        key = lambda u: (u.slot, u.uid)
    return [u.uid for u in sorted(units, key=key)]


def first_side(speed_sum, rule, challenger):
    """speed_sum：{阵营: 全员速度}。相等时挑战方先手。"""
    if rule == "challenger":
        return challenger
    a, b = speed_sum.get(0, 0), speed_sum.get(1, 0)
    if a == b:
        return challenger
    return 0 if a > b else 1
```

`aoqi_sim/rules/target.py`：

```python
"""单体选目标（待研究）。

格子编号 = y*3 + x（战报坐标）；横排为 x = slot % 3，纵深为 y = slot // 3。
首版假设：优先攻击同横排中纵深最浅的单位；同排没有时，按横排距离、横排编号、纵深依次选。
"""


def row_of(slot):
    return slot % 3


def depth_of(slot):
    return slot // 3


def pick_single(attacker_slot, enemies):
    """enemies：[(uid, slot)]，只含可被攻击的存活单位。没有时返回 None。"""
    if not enemies:
        return None
    r = row_of(attacker_slot)
    return min(enemies, key=lambda e: (abs(row_of(e[1]) - r), row_of(e[1]), depth_of(e[1]), e[0]))[0]
```

`aoqi_sim/rules/choice.py`：

```python
"""技能选择与气势变化（待研究）。"""


def choose_skill(vigour, skills, rules):
    """气势达到阈值且有超杀时放超杀，否则普攻。"""
    if vigour >= rules["ult_threshold"] and skills["ultimate"]["id"] is not None:
        return "ultimate"
    return "normal"


def vigour_after(vigour, kind, rules):
    if kind == "ultimate":
        cost = rules["ult_cost"]
        return 0 if cost == "all" else max(0, vigour - int(cost))
    return vigour + rules["normal_gain"]
```

`aoqi_sim/rules/judge.py`：

```python
"""暴击/格挡判定。自由模式用带种子的随机数；对照模式注入战报中的判定结果。

概率为首版假设：暴击率 = 攻方暴击率 − 守方防暴率，格挡率 = 守方格挡率 − 攻方破击率，截断到 [0, 1]。
"""
import random


def _p(unit, key):
    return (unit.panel or {}).get(key) or 0.0


def _clamp(x):
    return max(0.0, min(1.0, x))


class Judge(object):
    def __init__(self, seed=0, injected=None):
        self.rng = random.Random(seed)
        self.injected = injected or {}
        self.counts = {}

    def decide(self, actor, target):
        key = (actor.uid, target.uid)
        n = self.counts.get(key, 0) + 1
        self.counts[key] = n
        forced = self.injected.get(key + (n,))
        if forced is not None:
            return {"critical": bool(forced.get("critical")), "block": bool(forced.get("block")), "injected": True}
        crit = _clamp(_p(actor, "暴击率") - _p(target, "防暴率"))
        block = _clamp(_p(target, "格挡率") - _p(actor, "破击率"))
        return {"critical": self.rng.random() < crit, "block": self.rng.random() < block, "injected": False}
```

`aoqi_sim/rules/hit.py`：

```python
"""单次攻击伤害：减法公式（部分验证）+ 暴击、格挡近似倍率。"""
import math

from ..damage import damage


def hit_damage(attack, defense, multiplier, damage_up, damage_taken_down, critical, block, rules):
    """返回 (向下取整的伤害, 说明列表)。说明列出本次用到的近似或假设。"""
    notes = []
    base = damage(attack, defense, multiplier, damage_up, damage_taken_down)
    if base < 0:
        base = 0.0
        notes.append("攻击低于防御，按 0 计（待验证）")
    if critical:
        base *= rules["crit_factor"]
        notes.append("暴击倍率为近似值")
    if block:
        base *= rules["block_factor"]
        notes.append("格挡倍率为近似值")
    return int(math.floor(base)), notes
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_rules.py`
Expected: PASS（6 项）

- [ ] **Step 5: 提交（先征得用户同意）**

```bash
git add aoqi_sim/rules tests/sim/test_rules.py
git commit -m "feat: 模拟器可替换规则模块"
```

---

### Task 3: 积木与插件

**Files:**
- Create: `aoqi_sim/effects.py`、`aoqi_sim/plugins.py`
- Create: `plugins/scene/shenyunsiling-4.json`
- Test: `tests/sim/test_plugins.py`

**Interfaces:**
- Consumes: `aoqi_sim.model.STATS`
- Produces:
  - `effects.PluginError(ValueError)`、`effects.STAT_GROUPS`、`effects.IMPLEMENTED`、`effects.NEEDS_TARGET`、`effects.PLANNED`
  - `effects.validate_effect(d, where) -> dict`
  - `effects.apply_effect(engine, effect, targets, ctx, source)`：调用引擎的 `add_bonus(uid, key, value, mode, source)`、`change_vigour(uid, delta, source)`、`change_resource(team, name, delta, source)`、`strike(actor_uid, target_uid, multiplier, source)`、`unsupported(message, source)`
  - `plugins.TIMINGS`、`plugins.SELECTORS`、`plugins.CONDITIONS`、`plugins.STATUSES`
  - `plugins.load_plugin(data, where="插件") -> dict`、`plugins.load_dir(path) -> {id: plugin}`
  - `plugins.side_of(unit_team, binding_team) -> "己阵"/"敌阵"`
  - `plugins.matches(cond, ctx) -> bool`、`plugins.select(selector, filt, ctx, units) -> list[uid]`
  - ctx 结构：`{"actor": 单位或None, "target": 单位或None, "owner": 单位或None, "team": 绑定阵营, "event_team": 阵营或None}`；单位对象需有 `uid/team/slot/tags/alive`

- [ ] **Step 1: 写失败测试**

`tests/sim/test_plugins.py`：

```python
import json

import pytest

from aoqi_sim.effects import PluginError, apply_effect
from aoqi_sim.plugins import load_dir, load_plugin, matches, select


class U(object):
    def __init__(self, uid, team, slot, tags=(), alive=True):
        self.uid, self.team, self.slot, self.tags, self.alive = uid, team, slot, set(tags), alive


def plugin(**trigger):
    t = {"when": "击杀", "target": "己阵全体", "do": [{"effect": "属性加成", "stat": "双攻", "value": 100000}]}
    t.update(trigger)
    return {"id": "scene.test", "name": "测试", "status": "待验证", "triggers": [t]}


def test_load_plugin_normalizes():
    p = load_plugin(plugin(**{"if": {"actor.side": "己阵", "actor.tag": "精英"}, "limit": {"per_round": 2}}))
    t = p["triggers"][0]
    assert t["if"] == {"actor.side": "己阵", "actor.tag": "精英"} and t["filter"] == {}
    assert t["limit"] == {"per_round": 2} and p["source"] == {}


@pytest.mark.parametrize("trigger, message", [
    ({"when": "开场"}, "未知时机"),
    ({"do": [{"effect": "神秘积木"}]}, "未知积木 神秘积木"),
    ({"do": [{"effect": "属性加成", "stat": "双攻", "value": 1, "颜色": "红"}]}, "不支持字段 颜色"),
    ({"do": [{"effect": "属性加成", "stat": "攻击", "value": 1}]}, "属性应为"),
    ({"target": None}, "需要 target"),
    ({"target": "随机一位"}, "未知选择器"),
    ({"if": {"actor.mood": "开心"}}, "未知条件"),
    ({"if": {"actor.side": "左边"}}, "己阵或敌阵"),
    ({"limit": {"per_battle": 0}}, "limit"),
    ({"filter": {"颜色": "红"}}, "未知筛选"),
])
def test_load_plugin_rejects_with_location(trigger, message):
    with pytest.raises(PluginError, match=message) as e:
        load_plugin(plugin(**trigger), "测试文件")
    assert "测试文件" in str(e.value)


def test_planned_effect_loads():
    p = load_plugin(plugin(do=[{"effect": "加灵盾", "value": 1}]))
    assert p["triggers"][0]["do"][0]["effect"] == "加灵盾"


def test_load_dir_and_duplicate_ids(tmp_path):
    (tmp_path / "a").mkdir()
    (tmp_path / "a" / "x.json").write_text(json.dumps(plugin(), ensure_ascii=False), encoding="utf-8")
    assert list(load_dir(str(tmp_path))) == ["scene.test"]
    (tmp_path / "y.json").write_text(json.dumps(plugin(), ensure_ascii=False), encoding="utf-8")
    with pytest.raises(PluginError, match="重复"):
        load_dir(str(tmp_path))
    (tmp_path / "y.json").write_text("{坏", encoding="utf-8")
    with pytest.raises(PluginError, match="读取失败"):
        load_dir(str(tmp_path))


def test_matches_and_select():
    a, b, c = U("0:1", 0, 0, tags=["精英"]), U("1:2", 1, 1), U("1:3", 1, 0, alive=False)
    units = {u.uid: u for u in (a, b, c)}
    ctx = {"actor": a, "target": b, "owner": None, "team": 0, "event_team": 0}
    assert matches({"actor.side": "己阵", "actor.tag": "精英", "target.side": "敌阵", "event.side": "己阵"}, ctx)
    assert not matches({"target.tag": "精英"}, ctx)
    assert not matches({"actor.is_owner": True}, ctx)
    assert select("敌阵全体", {}, ctx, units) == ["1:2"]             # 死亡单位不入选
    assert select("己阵全体", {"not_tag": "精英"}, ctx, units) == []
    assert select("目标", {}, ctx, units) == ["1:2"] and select(None, {}, ctx, units) == []


class FakeEngine(object):
    def __init__(self):
        self.calls = []

    def add_bonus(self, *args):
        self.calls.append(("add_bonus",) + args)

    def change_vigour(self, *args):
        self.calls.append(("change_vigour",) + args)

    def change_resource(self, *args):
        self.calls.append(("change_resource",) + args)

    def strike(self, *args):
        self.calls.append(("strike",) + args)

    def unsupported(self, *args):
        self.calls.append(("unsupported",) + args)


def test_apply_effect_dispatches():
    eng, owner = FakeEngine(), U("0:1", 0, 0)
    ctx = {"actor": None, "target": None, "owner": owner, "team": 0, "event_team": None}
    apply_effect(eng, {"effect": "属性加成", "stat": "双攻", "value": 5}, ["0:1"], ctx, "插件 x")
    apply_effect(eng, {"effect": "改阵营资源", "resource": "通灵之魂", "value": -3, "side": "敌阵"}, [], ctx, "插件 x")
    apply_effect(eng, {"effect": "百分比伤害", "multiplier": 0.5}, ["1:2"], ctx, "插件 x")
    apply_effect(eng, {"effect": "加灵盾", "value": 1}, ["0:1"], ctx, "插件 x")
    assert eng.calls == [
        ("add_bonus", "0:1", "超物攻", 5, "flat", "插件 x"), ("add_bonus", "0:1", "超魔攻", 5, "flat", "插件 x"),
        ("change_resource", 1, "通灵之魂", -3, "插件 x"), ("strike", "0:1", "1:2", 0.5, "插件 x"),
        ("unsupported", "积木 加灵盾 尚未实现", "插件 x")]
    eng.calls = []
    apply_effect(eng, {"effect": "百分比伤害", "multiplier": 0.5}, ["1:2"], dict(ctx, owner=None), "插件 y")
    assert eng.calls == [("unsupported", "场景插件的百分比伤害没有攻击者", "插件 y")]


def test_example_scene_plugin_is_valid():
    plugins = load_dir("plugins")
    assert "scene.shenyunsiling-4" in plugins
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_plugins.py`
Expected: FAIL，`ModuleNotFoundError: No module named 'aoqi_sim.effects'`

- [ ] **Step 3: 实现 `aoqi_sim/effects.py`**

```python
"""积木：插件可用的最小效果单元。

首版只实现骨架用得到的积木；PLANNED 中的积木可以写进配置并通过加载校验，
运行到时记录「不支持」。「击杀后加属性」= 时机「击杀」+ 积木「属性加成」，不是单独积木。
"""
from .model import STATS


class PluginError(ValueError):
    pass


STAT_GROUPS = {"超物攻": ("超物攻",), "超魔攻": ("超魔攻",), "超物防": ("超物防",), "超魔防": ("超魔防",),
               "双攻": ("超物攻", "超魔攻"), "双防": ("超物防", "超魔防"), "四项": STATS}
IMPLEMENTED = {
    "属性加成": {"stat": "stat", "value": "number", "mode?": "mode"},
    "伤害提升": {"value": "number"},
    "受伤减少": {"value": "number"},
    "改气势": {"value": "number"},
    "改阵营资源": {"resource": "str", "value": "number", "side": "side"},
    "百分比伤害": {"multiplier": "number"},
}
NEEDS_TARGET = {"属性加成", "伤害提升", "受伤减少", "改气势", "百分比伤害"}
PLANNED = ("毁灭伤害", "固定伤害", "加灵盾", "回血", "加状态", "移除状态", "额外出手", "额外回合", "变身")


def validate_effect(d, where):
    if not isinstance(d, dict) or "effect" not in d:
        raise PluginError("%s 缺少 effect" % where)
    name = d["effect"]
    if name in PLANNED:
        return dict(d)
    spec = IMPLEMENTED.get(name)
    if spec is None:
        raise PluginError("%s：未知积木 %s" % (where, name))
    allowed = {k.rstrip("?") for k in spec} | {"effect"}
    extra = sorted(set(d) - allowed)
    if extra:
        raise PluginError("%s：积木 %s 不支持字段 %s" % (where, name, "、".join(extra)))
    for key, kind in spec.items():
        optional, key = key.endswith("?"), key.rstrip("?")
        if key not in d:
            if optional:
                continue
            raise PluginError("%s：积木 %s 缺少 %s" % (where, name, key))
        _check_value(d[key], kind, "%s.%s" % (where, key))
    return dict(d)


def _check_value(v, kind, where):
    if kind == "number" and not (isinstance(v, (int, float)) and not isinstance(v, bool)):
        raise PluginError("%s 应为数值" % where)
    if kind == "str" and not (isinstance(v, str) and v):
        raise PluginError("%s 应为非空字符串" % where)
    if kind == "stat" and v not in STAT_GROUPS:
        raise PluginError("%s：属性应为 %s 之一" % (where, "、".join(STAT_GROUPS)))
    if kind == "mode" and v not in ("flat", "rate"):
        raise PluginError("%s 应为 flat 或 rate" % where)
    if kind == "side" and v not in ("己阵", "敌阵"):
        raise PluginError("%s 应为己阵或敌阵" % where)


def apply_effect(engine, effect, targets, ctx, source):
    name = effect["effect"]
    if name in PLANNED:
        engine.unsupported("积木 %s 尚未实现" % name, source)
        return
    if name == "属性加成":
        for uid in targets:
            for stat in STAT_GROUPS[effect["stat"]]:
                engine.add_bonus(uid, stat, effect["value"], effect.get("mode", "flat"), source)
    elif name in ("伤害提升", "受伤减少"):
        for uid in targets:
            engine.add_bonus(uid, name, effect["value"], "flat", source)
    elif name == "改气势":
        for uid in targets:
            engine.change_vigour(uid, effect["value"], source)
    elif name == "改阵营资源":
        team = ctx["team"] if effect["side"] == "己阵" else 1 - ctx["team"]
        engine.change_resource(team, effect["resource"], effect["value"], source)
    elif name == "百分比伤害":
        owner = ctx.get("owner")
        if owner is None:
            engine.unsupported("场景插件的百分比伤害没有攻击者", source)
            return
        for uid in targets:
            engine.strike(owner.uid, uid, effect["multiplier"], source)
```

- [ ] **Step 4: 实现 `aoqi_sim/plugins.py`**

```python
"""插件：一组触发器 + 元数据。一个关卡、一套 PVP 加成、一个技能、一颗星神、一个词条各是一个插件文件。

触发器：{"when": 时机, "if": {条件}, "target": 选择器, "filter": {筛选}, "do": [积木], "limit": 次数限制}
条件与选择器中的「己阵/敌阵」相对于插件绑定的阵营：单位插件绑定到该单位所在阵营，场景插件由
scene.plugins 指定阵营。
"""
import json
import os

from .effects import NEEDS_TARGET, PluginError, validate_effect

TIMINGS = ("开战", "大回合开始", "出手前", "受击", "击杀", "首次死亡", "出手后", "完整回合结束", "大回合结束")
SELECTORS = ("自身", "行动者", "目标", "己阵全体", "敌阵全体")
CONDITIONS = ("actor.side", "target.side", "event.side", "actor.tag", "target.tag", "actor.is_owner",
              "target.is_owner")
FILTERS = ("tag", "not_tag")
STATUSES = ("文档确认", "实战验证", "待验证")
_PLUGIN_KEYS = ("id", "name", "status", "source", "triggers", "note")
_TRIGGER_KEYS = ("when", "if", "target", "filter", "do", "limit")


def load_plugin(data, where="插件"):
    if not isinstance(data, dict):
        raise PluginError("%s 应为对象" % where)
    for key in ("id", "name", "status", "triggers"):
        if key not in data:
            raise PluginError("%s 缺少 %s" % (where, key))
    extra = sorted(set(data) - set(_PLUGIN_KEYS))
    if extra:
        raise PluginError("%s 有未知字段：%s" % (where, "、".join(extra)))
    if data["status"] not in STATUSES:
        raise PluginError("%s：status 应为 %s 之一" % (where, "、".join(STATUSES)))
    triggers = data["triggers"]
    if not isinstance(triggers, list) or not triggers:
        raise PluginError("%s：triggers 应为非空列表" % where)
    label = "%s（%s）" % (where, data["id"])
    return {"id": data["id"], "name": data["name"], "status": data["status"],
            "source": data.get("source") or {},
            "triggers": [_check_trigger(t, "%s.triggers[%d]" % (label, n)) for n, t in enumerate(triggers)]}


def _check_trigger(t, where):
    if not isinstance(t, dict):
        raise PluginError("%s 应为对象" % where)
    extra = sorted(set(t) - set(_TRIGGER_KEYS))
    if extra:
        raise PluginError("%s 有未知字段：%s" % (where, "、".join(extra)))
    if t.get("when") not in TIMINGS:
        raise PluginError("%s：未知时机 %r" % (where, t.get("when")))
    cond = t.get("if") or {}
    for key, value in cond.items():
        if key not in CONDITIONS:
            raise PluginError("%s：未知条件 %s" % (where, key))
        if key.endswith(".side") and value not in ("己阵", "敌阵"):
            raise PluginError("%s：条件 %s 应为己阵或敌阵" % (where, key))
        if key.endswith(".is_owner") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key.endswith(".tag") and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 %s 应为标签名" % (where, key))
    target = t.get("target")
    if target is not None and target not in SELECTORS:
        raise PluginError("%s：未知选择器 %r" % (where, target))
    filt = t.get("filter") or {}
    for key, value in filt.items():
        if key not in FILTERS or not isinstance(value, str):
            raise PluginError("%s：未知筛选 %s" % (where, key))
    do = t.get("do")
    if not isinstance(do, list) or not do:
        raise PluginError("%s：do 应为非空积木列表" % where)
    effects = [validate_effect(e, "%s.do[%d]" % (where, n)) for n, e in enumerate(do)]
    for e in effects:
        if e["effect"] in NEEDS_TARGET and target is None:
            raise PluginError("%s：积木 %s 需要 target" % (where, e["effect"]))
    limit = t.get("limit")
    if limit is not None:
        ok = (isinstance(limit, dict) and len(limit) == 1 and list(limit)[0] in ("per_battle", "per_round")
              and isinstance(list(limit.values())[0], int) and list(limit.values())[0] >= 1)
        if not ok:
            raise PluginError("%s：limit 应为 {per_battle: 正整数} 或 {per_round: 正整数}" % where)
    return {"when": t["when"], "if": dict(cond), "target": target, "filter": dict(filt), "do": effects,
            "limit": dict(limit) if limit else None}


def load_dir(path):
    """递归读取目录下全部 .json 插件，返回 {插件ID: 插件}。"""
    plugins = {}
    for root, dirs, files in os.walk(path):
        dirs.sort()
        for name in sorted(files):
            if not name.endswith(".json"):
                continue
            full = os.path.join(root, name)
            try:
                with open(full, encoding="utf-8-sig") as stream:
                    data = json.load(stream)
            except (OSError, ValueError) as e:
                raise PluginError("插件 %s 读取失败：%s" % (full, e))
            p = load_plugin(data, full)
            if p["id"] in plugins:
                raise PluginError("插件 ID %s 重复：%s" % (p["id"], full))
            plugins[p["id"]] = p
    return plugins


def side_of(unit_team, binding_team):
    return "己阵" if unit_team == binding_team else "敌阵"


def matches(cond, ctx):
    for key, want in cond.items():
        who, attr = key.split(".")
        if who == "event":
            team = ctx.get("event_team")
            if team is None or side_of(team, ctx["team"]) != want:
                return False
            continue
        unit = ctx.get(who)
        if unit is None:
            return False
        if attr == "side" and side_of(unit.team, ctx["team"]) != want:
            return False
        if attr == "tag" and want not in unit.tags:
            return False
        if attr == "is_owner":
            owner = ctx.get("owner")
            if (owner is not None and unit.uid == owner.uid) != want:
                return False
    return True


def select(selector, filt, ctx, units):
    """返回存活单位的 uid 列表；全体选择按 (格子, uid) 排序。"""
    if selector is None:
        return []
    if selector == "自身":
        picked = [ctx.get("owner")]
    elif selector == "行动者":
        picked = [ctx.get("actor")]
    elif selector == "目标":
        picked = [ctx.get("target")]
    else:
        mine = selector == "己阵全体"
        picked = sorted((u for u in units.values() if (u.team == ctx["team"]) == mine),
                        key=lambda u: (u.slot, u.uid))
    picked = [u for u in picked if u is not None and u.alive]
    if "tag" in filt:
        picked = [u for u in picked if filt["tag"] in u.tags]
    if "not_tag" in filt:
        picked = [u for u in picked if filt["not_tag"] not in u.tags]
    return [u.uid for u in picked]
```

- [ ] **Step 5: 写示例场景插件**

`plugins/scene/shenyunsiling-4.json`（绑定到敌方阵营 1 使用；精英单位需在敌方阵容里加标签 `精英`）：

```json
{
  "id": "scene.shenyunsiling-4",
  "name": "神运死令第四关（幽冥破界 永夜神殒）",
  "status": "待验证",
  "source": {"type": "关卡", "ref": "挑战规则截图 2026-10-02；docs/research/2026-10-02-shenyunsiling-controlled-notes.md"},
  "note": "绑定到敌方阵营。非精英 40% 减伤按加法与英雄技合并；击杀加双攻的触发者范围待验证（实测非精英出手时也出现了阶梯）。",
  "triggers": [
    {"when": "开战", "target": "己阵全体", "filter": {"not_tag": "精英"},
     "do": [{"effect": "受伤减少", "value": 0.4}]},
    {"when": "击杀", "if": {"actor.side": "己阵", "actor.tag": "精英"}, "target": "己阵全体",
     "do": [{"effect": "属性加成", "stat": "双攻", "value": 100000}]}
  ]
}
```

- [ ] **Step 6: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_plugins.py`
Expected: PASS（16 项）

- [ ] **Step 7: 提交（先征得用户同意）**

```bash
git add aoqi_sim/effects.py aoqi_sim/plugins.py plugins/scene/shenyunsiling-4.json tests/sim/test_plugins.py
git commit -m "feat: 模拟器积木与插件加载"
```

---

### Task 4: 引擎主循环

**Files:**
- Create: `aoqi_sim/engine.py`
- Test: `tests/sim/test_engine.py`

**Interfaces:**
- Consumes: Task 1 `normalize_input`、`InputError`、`STATS`；Task 2 全部规则函数与 `Judge`；Task 3 `apply_effect`、`matches`、`select`；现有 `aoqi_sim.initial.BASE_VIGOUR`、`aoqi_sim.damage.attack_kind`、`aoqi_sim.damage.KINDS`
- Produces:
  - `SimulationError(RuntimeError)`、常量 `MAX_EVENTS = 20000`、`MAX_DEPTH = 30`
  - `UnitState`：属性 `uid/team/slot/tags/panel/spec/max_hp/hp/shield/vigour/alive/died_once/flat/rate`，属性方法 `speed`，方法 `stat(key)`（面板缺失返回 None）
  - `Engine(battle_input, plugins, judge=None, max_events=MAX_EVENTS)`；`run() -> dict`，返回 `{"winner", "reason", "rounds", "log", "unsupported", "warnings", "final", "rules", "rule_status"}`
  - 日志条目统一含 `seq/round/small_round/type`；`type` 取值：开战、大回合开始、出手（actor, skill_id, kind, vigour）、伤害（actor, target, source, value, shield_damage, hp_damage, critical, block, injected, kind, notes, hp_after）、死亡（unit, by）、气势（unit, before, after, source）、效果（effect, unit, key, value, mode, source）、阵营资源（team, resource, before, after, source）、不支持（message, source）、大回合结束、结束（winner, reason）
  - 技能伤害的 `source` 固定为 `"技能 %s" % 技能ID`（Task 7 依赖）

- [ ] **Step 1: 写失败测试**

`tests/sim/test_engine.py`：

```python
import pytest

from aoqi_sim.engine import Engine, SimulationError
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_plugin
from aoqi_sim.rules.judge import Judge
from tests.sim.simbuild import make_input, make_unit


def kinds(result, t):
    return [e for e in result["log"] if e["type"] == t]


def test_basic_duel_runs_to_victory():
    result = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}).run()
    hits = kinds(result, "伤害")
    assert [(h["actor"], h["target"], h["value"]) for h in hits] == [
        ("0:1", "1:2", 500), ("1:2", "0:1", 500), ("0:1", "1:2", 1000)]
    acts = kinds(result, "出手")
    assert [(a["actor"], a["kind"]) for a in acts] == [("0:1", "normal"), ("1:2", "normal"), ("0:1", "ultimate")]
    assert result["winner"] == 0 and result["reason"] == "全灭" and result["rounds"] == 2
    assert result["final"]["1:2"]["hp"] == 0 and result["final"]["1:2"]["alive"] is False
    assert kinds(result, "死亡") == [dict(kinds(result, "死亡")[0], unit="1:2", by="0:1")]
    assert [e["seq"] for e in result["log"]] == list(range(1, len(result["log"]) + 1))


def test_hero_bonus_applies_to_stats_hp_and_rates():
    hero = {"skill_id": 1, "stats": 100, "hp": 50, "damage_up": 0.25, "damage_taken_down": 0.2}
    result = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)], heroes={"0": hero, "1": None}), {}).run()
    first = kinds(result, "伤害")[0]
    assert first["value"] == 750                     # 1.0 × (1 + 0.25) × (700 − 100)
    assert kinds(result, "伤害")[1]["value"] == 320  # 1.0 × (1 − 0.2) × (600 − 200)
    assert result["final"]["0:1"]["max_hp"] == 1050


def test_initial_values_override_panel():
    enemy = make_unit(1, 2, 0, initial={"max_hp": 3000, "hp": 2500, "vigour": 100, "shield": 300})
    result = Engine(make_input([make_unit(0, 1, 0), enemy]), {}).run()
    first = kinds(result, "伤害")[0]
    assert (first["shield_damage"], first["hp_damage"], first["hp_after"]) == (300, 200, 2300)
    assert kinds(result, "出手")[1]["kind"] == "ultimate"


def test_missing_panel_marks_unsupported_and_hits_round_limit():
    enemy = make_unit(1, 2, 0, panel=None, initial={"max_hp": 1000, "hp": 1000, "vigour": 50})
    result = Engine(make_input([make_unit(0, 1, 0), enemy], max_rounds=3), {}).run()
    assert result["winner"] == 1 and result["reason"] == "回合上限" and result["rounds"] == 3
    assert kinds(result, "伤害") == []
    assert len(result["unsupported"]) == 6
    assert "缺少攻防面板" in result["unsupported"][0]["message"]


def test_unknown_multiplier_is_unsupported():
    me = make_unit(0, 1, 0, normal=None)
    result = Engine(make_input([me, make_unit(1, 2, 0)], max_rounds=1), {}).run()
    assert result["unsupported"][0]["message"] == "技能 101 的伤害倍率未知"
    with pytest.raises(SimulationError, match="按设置中止：技能 101 的伤害倍率未知"):
        Engine(make_input([me, make_unit(1, 2, 0)], stop_on_unsupported=True), {}).run()


def test_speed_order_rule():
    units = [make_unit(0, 1, 0, speed=100), make_unit(0, 3, 1, speed=200), make_unit(1, 2, 0, hp=10 ** 6)]
    result = Engine(make_input(units, max_rounds=1, rules={"order": "speed"}), {}).run()
    assert kinds(result, "出手")[0]["actor"] == "0:3"


def test_kill_trigger_adds_attack_with_limit():
    p = load_plugin({"id": "scene.kill", "name": "击杀加攻", "status": "待验证", "triggers": [
        {"when": "击杀", "if": {"actor.side": "己阵"}, "target": "己阵全体", "limit": {"per_battle": 1},
         "do": [{"effect": "属性加成", "stat": "双攻", "value": 100}]}]})
    # 敌方两只速度合计 200 > 100，第 1 回合敌方先手；第二只敌人攻击很低，保证我方活到第 2 回合
    units = [make_unit(0, 1, 0), make_unit(1, 2, 0, hp=400), make_unit(1, 3, 1, hp=10 ** 6, pa=150)]
    data = make_input(units, max_rounds=2, plugins={"0": ["scene.kill"], "1": []})
    result = Engine(data, {"scene.kill": p}).run()
    effects = kinds(result, "效果")
    assert [(e["unit"], e["key"], e["value"]) for e in effects] == [("0:1", "超物攻", 100), ("0:1", "超魔攻", 100)]
    mine = [h["value"] for h in kinds(result, "伤害") if h["actor"] == "0:1"]
    assert mine == [500, 1200]          # 第 2 回合超杀：2.0 × (700 − 100)
    assert result["reason"] == "回合上限"


def test_missing_plugin_is_rejected():
    data = make_input([make_unit(0, 1, 0, plugins=["skill.none"]), make_unit(1, 2, 0)])
    with pytest.raises(InputError, match="不存在的插件 skill.none"):
        Engine(data, {})


def test_trigger_loop_raises():
    counter = {"id": "skill.counter", "name": "反击", "status": "待验证", "triggers": [
        {"when": "受击", "if": {"target.is_owner": True}, "target": "行动者",
         "do": [{"effect": "百分比伤害", "multiplier": 0.01}]}]}
    p = load_plugin(counter)
    units = [make_unit(0, 1, 0, hp=10 ** 9, plugins=["skill.counter"]),
             make_unit(1, 2, 0, hp=10 ** 9, plugins=["skill.counter"])]
    with pytest.raises(SimulationError, match="触发链"):
        Engine(make_input(units), {"skill.counter": p}).run()


def test_event_cap_raises():
    with pytest.raises(SimulationError, match="事件数超过上限"):
        Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}, max_events=5).run()


def test_injected_judgement_forces_crit():
    judge = Judge(seed=0, injected={("0:1", "1:2", 1): {"critical": True, "block": False}})
    result = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}, judge=judge).run()
    first = kinds(result, "伤害")[0]
    assert first["value"] == 980 and first["critical"] and first["injected"]


def test_resource_effect_respects_cap():
    p = load_plugin({"id": "skill.soul", "name": "收魂", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True},
         "do": [{"effect": "改阵营资源", "resource": "通灵之魂", "value": 5, "side": "己阵"}]}]})
    units = [make_unit(0, 1, 0, hp=10 ** 6, plugins=["skill.soul"]), make_unit(1, 2, 0, hp=10 ** 6)]
    data = make_input(units, max_rounds=4, resources={"0": {"通灵之魂": {"value": 0, "max": 14}}, "1": {}})
    result = Engine(data, {"skill.soul": p}).run()
    assert [e["after"] for e in kinds(result, "阵营资源")] == [5, 10, 14, 14]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_engine.py`
Expected: FAIL，`ModuleNotFoundError: No module named 'aoqi_sim.engine'`

- [ ] **Step 3: 实现 `aoqi_sim/engine.py`**

```python
"""通用对战引擎（骨架）：固定主循环 + 时机钩子 + 插件积木。

流程：开战 → 大回合（大回合开始 → 小回合：双方按顺序交替出手 → 大回合结束）→ 胜负。
具体规则由 aoqi_sim.rules 中的可替换模块决定，多数仍待研究，见 RULE_STATUS。
"""
import math
from collections import defaultdict

from .damage import KINDS, attack_kind
from .effects import apply_effect
from .initial import BASE_VIGOUR
from .model import STATS, InputError, normalize_input
from .plugins import matches, select
from .rules import RULE_STATUS, merge_rules
from .rules.choice import choose_skill, vigour_after
from .rules.hit import hit_damage
from .rules.judge import Judge
from .rules.order import first_side, side_order
from .rules.target import pick_single

MAX_EVENTS = 20000
MAX_DEPTH = 30


class SimulationError(RuntimeError):
    pass


class _BattleOver(Exception):
    def __init__(self, winner, reason):
        Exception.__init__(self, reason)
        self.winner, self.reason = winner, reason


class UnitState(object):
    """一个单位的战斗中状态。面板（已含养成）与战斗中加成（flat 定值、rate 比例）分开保存。"""

    def __init__(self, spec, hero):
        self.spec = spec
        self.uid, self.team, self.slot = spec["uid"], spec["team"], spec["slot"]
        self.tags = set(spec["tags"])
        self.panel = spec["panel"] or {}
        self.flat = defaultdict(float)
        self.rate = defaultdict(float)
        init = spec["initial"]
        if init is not None:
            self.max_hp, self.hp = init["max_hp"], init["hp"]
            self.vigour, self.shield = init["vigour"], init.get("shield", 0)
        else:
            self.max_hp = math.floor(self.panel["生命"]) + ((hero or {}).get("hp") or 0)
            self.hp = self.max_hp
            self.vigour, self.shield = BASE_VIGOUR + int(self.panel.get("起始气势") or 0), 0
        self.alive = self.hp > 0
        self.died_once = False

    @property
    def speed(self):
        return self.panel.get("速度")

    def stat(self, key):
        base = self.panel.get(key)
        if base is None:
            return None
        return base * (1 + self.rate[key]) + self.flat[key]


class Engine(object):
    def __init__(self, battle_input, plugins, judge=None, max_events=MAX_EVENTS):
        self.input, self.warnings = normalize_input(battle_input)
        scene = self.input["scene"]
        self.rules = merge_rules(scene["rules"])
        self.judge = judge or Judge(scene["seed"])
        self.max_events = max_events
        self.units = {}
        for spec in self.input["units"]:
            hero = self.input["heroes"].get(str(spec["team"]))
            u = UnitState(spec, hero)
            if hero:
                for k in STATS:
                    u.flat[k] += hero.get("stats") or 0
                u.flat["伤害提升"] += hero.get("damage_up") or 0
                u.flat["受伤减少"] += hero.get("damage_taken_down") or 0
            self.units[u.uid] = u
        self.resources = {0: {}, 1: {}}
        for team in (0, 1):
            for name, r in scene["resources"][str(team)].items():
                self.resources[team][name] = {"value": r.get("value", 0), "max": r.get("max")}
        self.bindings = self._bind(plugins)
        self.counters = defaultdict(int)
        self.round = 0
        self.small_round = 0
        self.depth = 0
        self.log = []
        self.unsupported_list = []

    def _bind(self, plugins):
        out = []
        for spec in self.input["units"]:
            for pid in spec["plugins"]:
                if pid not in plugins:
                    raise InputError("单位 %s 引用了不存在的插件 %s" % (spec["uid"], pid))
                out.append((plugins[pid], spec["team"], spec["uid"]))
        for team in (0, 1):
            for pid in self.input["scene"]["plugins"][str(team)]:
                if pid not in plugins:
                    raise InputError("阵营 %d 的场景插件 %s 不存在" % (team, pid))
                out.append((plugins[pid], team, None))
        return out

    # ---- 主循环 ----
    def run(self):
        scene = self.input["scene"]
        try:
            self._emit({"type": "开战"})
            self.fire("开战")
            self._check_end()
            for n in range(1, scene["max_rounds"] + 1):
                self.round = n
                self._play_round()
            winner, reason = 1 - scene["challenger"], "回合上限"
        except _BattleOver as over:
            winner, reason = over.winner, over.reason
        self._emit({"type": "结束", "winner": winner, "reason": reason})
        return {"winner": winner, "reason": reason, "rounds": self.round, "log": self.log,
                "unsupported": self.unsupported_list, "warnings": self.warnings,
                "final": {uid: {"hp": u.hp, "max_hp": u.max_hp, "shield": u.shield, "vigour": u.vigour,
                                "alive": u.alive} for uid, u in self.units.items()},
                "rules": self.rules, "rule_status": RULE_STATUS}

    def _play_round(self):
        self.small_round = 0
        self._emit({"type": "大回合开始"})
        self.fire("大回合开始")
        orders = {t: side_order([u for u in self.units.values() if u.team == t and u.alive], self.rules["order"])
                  for t in (0, 1)}
        speed = {t: sum(u.speed or 0 for u in self.units.values()
                        if u.team == t and u.alive and u.spec["relation"] is None) for t in (0, 1)}
        first = first_side(speed, self.rules["first"], self.input["scene"]["challenger"])
        for k in range(max(len(orders[0]), len(orders[1]))):
            self.small_round = k + 1
            for team in (first, 1 - first):
                if k < len(orders[team]):
                    u = self.units[orders[team][k]]
                    if u.alive:
                        self._act(u)
            for team in (first, 1 - first):
                self.fire("完整回合结束", event_team=team)
        self._emit({"type": "大回合结束"})
        self.fire("大回合结束")
        self._check_end()

    def _act(self, u):
        kind = choose_skill(u.vigour, u.spec["skills"], self.rules)
        skill = u.spec["skills"][kind]
        self._emit({"type": "出手", "actor": u.uid, "skill_id": skill["id"], "kind": kind, "vigour": u.vigour})
        self.fire("出手前", actor=u)
        enemies = [(e.uid, e.slot) for e in self.units.values() if e.team != u.team and e.alive]
        tuid = pick_single(u.slot, enemies)
        target = self.units[tuid] if tuid else None
        source = "技能 %s" % skill["id"]
        if target is not None:
            if skill["multiplier"] is None:
                self.unsupported("技能 %s 的伤害倍率未知" % skill["id"], source)
            else:
                self.strike(u.uid, target.uid, skill["multiplier"], source)
        before = u.vigour
        u.vigour = vigour_after(u.vigour, kind, self.rules)
        self._emit({"type": "气势", "unit": u.uid, "before": before, "after": u.vigour, "source": "出手"})
        self.fire("出手后", actor=u, target=target)

    # ---- 积木调用的引擎接口 ----
    def strike(self, actor_uid, target_uid, multiplier, source):
        a, t = self.units[actor_uid], self.units[target_uid]
        if not t.alive:
            return
        stats_a = {k: a.stat(k) for k in STATS}
        if stats_a["超物攻"] is None or stats_a["超魔攻"] is None:
            self.unsupported("%s 缺少攻防面板，无法计算伤害" % actor_uid, source)
            return
        kind = attack_kind(stats_a)
        if kind is None:
            self.unsupported("%s 的物攻与魔攻相等，无法判断伤害类型" % actor_uid, source)
            return
        akey, dkey = KINDS[kind]
        defense = t.stat(dkey)
        if defense is None:
            self.unsupported("%s 缺少攻防面板，无法计算伤害" % target_uid, source)
            return
        j = self.judge.decide(a, t)
        value, notes = hit_damage(stats_a[akey], defense, multiplier, a.flat["伤害提升"], t.flat["受伤减少"],
                                  j["critical"], j["block"], self.rules)
        absorbed = min(t.shield, value)
        t.shield -= absorbed
        t.hp = max(0, t.hp - (value - absorbed))
        self._emit({"type": "伤害", "actor": actor_uid, "target": target_uid, "source": source, "value": value,
                    "shield_damage": absorbed, "hp_damage": value - absorbed, "critical": j["critical"],
                    "block": j["block"], "injected": j["injected"], "kind": kind, "notes": notes,
                    "hp_after": t.hp})
        self.fire("受击", actor=a, target=t)
        if t.hp <= 0 and t.alive:
            t.alive = False
            self._emit({"type": "死亡", "unit": target_uid, "by": actor_uid})
            self.fire("击杀", actor=a, target=t)
            if not t.died_once:
                t.died_once = True
                self.fire("首次死亡", actor=a, target=t)
        self._check_end()

    def add_bonus(self, uid, key, value, mode, source):
        u = self.units[uid]
        (u.rate if mode == "rate" else u.flat)[key] += value
        self._emit({"type": "效果", "effect": "属性加成", "unit": uid, "key": key, "value": value, "mode": mode,
                    "source": source})

    def change_vigour(self, uid, delta, source):
        u = self.units[uid]
        before = u.vigour
        u.vigour = max(0, u.vigour + delta)
        self._emit({"type": "气势", "unit": uid, "before": before, "after": u.vigour, "source": source})

    def change_resource(self, team, name, delta, source):
        r = self.resources[team].setdefault(name, {"value": 0, "max": None})
        before = r["value"]
        value = before + delta
        if r["max"] is not None:
            value = min(value, r["max"])
        r["value"] = max(0, value)
        self._emit({"type": "阵营资源", "team": team, "resource": name, "before": before, "after": r["value"],
                    "source": source})

    def unsupported(self, message, source):
        item = {"message": message, "source": source, "round": self.round}
        self.unsupported_list.append(item)
        self._emit(dict(item, type="不支持"))
        if self.input["scene"]["stop_on_unsupported"]:
            raise SimulationError("遇到未实现的机制，按设置中止：%s（%s）" % (message, source))

    # ---- 钩子与安全保护 ----
    def fire(self, timing, actor=None, target=None, event_team=None):
        if self.depth >= MAX_DEPTH:
            raise SimulationError("效果触发链超过 %d 层，可能存在循环" % MAX_DEPTH)
        self.depth += 1
        try:
            for bi, (plugin, team, owner_uid) in enumerate(self.bindings):
                owner = self.units.get(owner_uid) if owner_uid else None
                if owner is not None and not owner.alive and target is not owner:
                    continue
                ctx = {"actor": actor, "target": target, "owner": owner, "team": team, "event_team": event_team}
                for ti, trig in enumerate(plugin["triggers"]):
                    if trig["when"] != timing or not matches(trig["if"], ctx):
                        continue
                    if not self._take_limit(bi, ti, trig["limit"]):
                        continue
                    targets = select(trig["target"], trig["filter"], ctx, self.units)
                    for eff in trig["do"]:
                        apply_effect(self, eff, targets, ctx, "插件 %s" % plugin["id"])
        finally:
            self.depth -= 1

    def _take_limit(self, bi, ti, limit):
        if limit is None:
            return True
        if "per_battle" in limit:
            key, cap = (bi, ti, "battle"), limit["per_battle"]
        else:
            key, cap = (bi, ti, "round", self.round), limit["per_round"]
        if self.counters[key] >= cap:
            return False
        self.counters[key] += 1
        return True

    def _check_end(self):
        alive = {t: any(u.alive for u in self.units.values() if u.team == t) for t in (0, 1)}
        if not alive[0] and not alive[1]:
            raise _BattleOver(1 - self.input["scene"]["challenger"], "双方同时全灭（挑战方判负，待验证）")
        if not alive[0]:
            raise _BattleOver(1, "全灭")
        if not alive[1]:
            raise _BattleOver(0, "全灭")

    def _emit(self, entry):
        if len(self.log) >= self.max_events:
            raise SimulationError("事件数超过上限 %d，可能存在循环" % self.max_events)
        self.log.append(dict(entry, seq=len(self.log) + 1, round=self.round, small_round=self.small_round))
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_engine.py`
Expected: PASS（12 项）。若 `test_missing_panel_marks_unsupported_and_hits_round_limit` 的不支持条数不是 6，按日志核对：每回合双方各出手一次、各报一条「缺少攻防面板」，3 回合共 6 条；先修实现，不改断言。

- [ ] **Step 5: 运行全部模拟器测试**

Run: `python -m pytest -q tests/sim`
Expected: PASS

- [ ] **Step 6: 提交（先征得用户同意）**

```bash
git add aoqi_sim/engine.py tests/sim/test_engine.py
git commit -m "feat: 模拟器主循环与钩子分发"
```

---

### Task 5: 从战报生成输入，保存与读取敌方阵容

**Files:**
- Create: `aoqi_sim/inputs.py`
- Test: `tests/sim/test_inputs.py`

**Interfaces:**
- Consumes: Task 1 `DEFAULT_SCENE`、`PANEL_KEYS`、`uid_of`；现有 `aoqi_sim.sources` 的 `_skill_desc(src, sid)`、`apply_swaps(raw, swaps)`、`enemy_panels(src, formation_id)`、`hero_bonus(desc)`、`panel_from_raw(src, raw)`、`team_heroes(battle)`；`aoqi_sim.damage.skill_multiplier(desc)`
- Produces:
  - `slot_from_xy(x, y) -> int`
  - `skill_entry(src, sid) -> {"id", "multiplier"}`
  - `hero_entry(src, sid) -> dict 或 None`（字段同 model 中的英雄技，额外 `parsed: bool`）
  - `from_report(src, battle, raws, swaps=(), formation_id=None, enemy_panel_overrides=None, scene=None) -> (input, warnings)`；`raws` 为 `{实例ID: 背包原始记录}`；`enemy_panel_overrides` 为 `{"单位ID字符串": 面板}`
  - `lineup_from_input(inp) -> dict`、`save_lineup(path, lineup)`、`load_lineup(path) -> dict`；阵容格式 `{"version": 1, "units": [队伍1单位], "hero": 英雄技或None, "sources": {...}}`

- [ ] **Step 1: 写失败测试**

`tests/sim/test_inputs.py`：

```python
import json

import pytest

from aoqi_client.panel import parse_base_stats, sacred_plans
from aoqi_sim.engine import Engine
from aoqi_sim.inputs import (from_report, hero_entry, lineup_from_input, load_lineup, save_lineup,
                             skill_entry, slot_from_xy)
from aoqi_sim.model import normalize_input
from tests.client.test_panel import EQUIP_NAMES, GIFT_NAMES, PROP_NAMES, STAGE, STAR, XML
from tests.client.test_progression import CFG, RAW

HERO_DESC = "属性效果：己阵精灵增加全属性25000点、生命50000点，伤害提升25%，受伤减少20%；"
SKILLS = {"306260": {"name": "彗矢天狩", "desc": HERO_DESC},
          "106982": {"name": "普攻", "desc": "攻击1位精灵，造成100%伤害"},
          "206982": {"name": "超杀", "desc": "攻击1位精灵，造成200%伤害"},
          "100713": {"name": "疾风", "desc": "冲天疾风破"}}


def src_stub():
    return {"skills": SKILLS, "cfg": CFG, "base": parse_base_stats(XML, PROP_NAMES), "gift_names": GIFT_NAMES,
            "equip_names": EQUIP_NAMES, "star_plans": sacred_plans(STAR), "stage_plans": sacred_plans(STAGE)}


def fighter(team, fid, x, y, hp, nskill, uskills, shp=0.0):
    return {"team_id": team, "fighter_id": fid, "race_id": 6982, "name": "单位%s" % fid, "hp": hp, "max_hp": hp,
            "vigour": 150, "position": {"x": x, "y": y},
            "raw": {"nskill": nskill, "uskills": uskills, "shp": shp}}


def battle():
    return {"battle_id": 1, "raw": {"or": {"team": [{"id": 0, "players": [{"hs": 306260}]},
                                                    {"id": 1, "players": [{"hs": 0}]}]}},
            "fighters": [fighter(0, 2102, 0, 0, 4511586.0, 106982, "206982"),
                         fighter(1, 5, 1, 2, 12050000.0, 100713, "200713,200714", shp=800000.0)]}


def test_slot_from_xy_matches_formation_ps():
    # 灵初路因加德第三阵：ps 第 n 项的单位在战报坐标 (x, y)，n = y*3 + x
    assert [slot_from_xy(x, y) for x, y in [(0, 0), (2, 0), (0, 1), (1, 1), (2, 1), (0, 2), (1, 2), (2, 2)]] == \
        [0, 2, 3, 4, 5, 6, 7, 8]


def test_skill_and_hero_entries():
    src = src_stub()
    assert skill_entry(src, "206982") == {"id": 206982, "multiplier": 2.0}
    assert skill_entry(src, "200713,200714") == {"id": 200713, "multiplier": None}
    assert skill_entry(src, 0) == {"id": None, "multiplier": None}
    assert hero_entry(src, 306260) == {"skill_id": 306260, "stats": 25000, "hp": 50000, "damage_up": 0.25,
                                       "damage_taken_down": 0.2, "parsed": True}
    assert hero_entry(src, 0) is None
    assert hero_entry(src, 999)["parsed"] is False


def test_from_report_builds_valid_input_with_recomputed_panel():
    raw = dict(RAW, ip="120#0#0#0#0#0#0#120#100#100#100#100", lv=120, r=6982)
    inp, warnings = from_report(src_stub(), battle(), {2102: raw})
    out, _ = normalize_input(inp)
    me, boss = out["units"]
    assert me["uid"] == "0:2102" and me["slot"] == 0 and me["panel"]["生命"] == 4461586
    assert me["skills"]["ultimate"] == {"id": 206982, "multiplier": 2.0}
    assert boss["slot"] == 7 and boss["panel"] is None and boss["initial"]["shield"] == 800000.0
    assert out["heroes"]["0"]["stats"] == 25000 and out["heroes"]["1"] is None
    assert warnings == ["队 1 单位 5（单位5）没有面板，涉及它的伤害将标记为不支持"]
    assert out["sources"]["kind"] == "report"


def test_from_report_uses_enemy_panel_override():
    panel = {"生命": 3000000, "速度": 1500, "超物攻": 900000, "超魔攻": 1, "超物防": 400000, "超魔防": 300000}
    inp, warnings = from_report(src_stub(), battle(), {}, enemy_panel_overrides={"5": panel})
    assert inp["units"][1]["panel"] == panel and inp["units"][0]["panel"] is None


def test_lineup_round_trip_and_engine_runs(tmp_path):
    inp, _ = from_report(src_stub(), battle(), {}, enemy_panel_overrides={})
    lineup = lineup_from_input(inp)
    assert [u["uid"] for u in lineup["units"]] == ["1:5"] and lineup["hero"] is None
    path = tmp_path / "enemy.json"
    save_lineup(str(path), lineup)
    assert load_lineup(str(path)) == json.loads(path.read_text(encoding="utf-8"))
    result = Engine(dict(inp, scene=dict(inp["scene"], max_rounds=1)), {}).run()
    assert result["reason"] == "回合上限" and result["unsupported"]


def test_load_lineup_rejects_wrong_team(tmp_path):
    path = tmp_path / "bad.json"
    path.write_text(json.dumps({"version": 1, "units": [{"team": 0}]}), encoding="utf-8")
    with pytest.raises(ValueError, match="只能包含队伍 1"):
        load_lineup(str(path))
    path.write_text("[]", encoding="utf-8")
    with pytest.raises(ValueError, match="格式不对"):
        load_lineup(str(path))
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_inputs.py`
Expected: FAIL，`ModuleNotFoundError: No module named 'aoqi_sim.inputs'`

- [ ] **Step 3: 实现 `aoqi_sim/inputs.py`（本任务部分）**

```python
"""输入来源 → BattleInput：战报、阵型代码 + 背包导出、保存的敌方阵容。"""
import copy
import json

from .damage import skill_multiplier
from .model import DEFAULT_SCENE, PANEL_KEYS, uid_of
from .sources import _skill_desc, apply_swaps, enemy_panels, hero_bonus, panel_from_raw, team_heroes


def slot_from_xy(x, y):
    """战报坐标 → 格子编号。用灵初路因加德第三阵核对：布阵 ps 第 n 项的单位坐标满足 n = y*3 + x。"""
    return int(y) * 3 + int(x)


def _first_int(value):
    try:
        return int(str(value).split(",")[0])
    except (TypeError, ValueError):
        return None


def skill_entry(src, sid):
    """技能 ID（可能是逗号分隔的列表，取第一个）→ {"id", "multiplier"}；倍率读不出时为 None。"""
    sid = None if sid in (None, "", 0, "0") else _first_int(sid)
    if sid is None:
        return {"id": None, "multiplier": None}
    return {"id": sid, "multiplier": skill_multiplier(_skill_desc(src, sid))}


def hero_entry(src, sid):
    if not sid:
        return None
    bonus = hero_bonus(_skill_desc(src, sid))
    if bonus is None:
        return {"skill_id": int(sid), "stats": 0, "hp": 0, "damage_up": None, "damage_taken_down": None,
                "parsed": False}
    return {"skill_id": int(sid), "stats": bonus["stats"], "hp": bonus["hp"], "damage_up": bonus["damage_up"],
            "damage_taken_down": bonus["damage_taken_down"], "parsed": True}


def _panel_keys(panel):
    return {k: panel[k] for k in PANEL_KEYS if k in panel}


def _scene(scene):
    sc = copy.deepcopy(DEFAULT_SCENE)
    sc.update(scene or {})
    return sc


def from_report(src, battle, raws, swaps=(), formation_id=None, enemy_panel_overrides=None, scene=None):
    """战报 → BattleInput。开战值（生命、气势、灵盾）直接取自战报；面板：我方按背包编码重算（可替换星神），
    敌方取布阵模板（formation_id）或用户提供的面板，都没有时为 None。战报不含契约/召唤关系。"""
    warnings = []
    enemies = {}
    if formation_id:
        enemies, _, w = enemy_panels(src, formation_id)
        warnings += w
    overrides = enemy_panel_overrides or {}
    units = []
    for f in battle.get("fighters") or []:
        team, fid = f["team_id"], f["fighter_id"]
        raw = f.get("raw") or {}
        panel = None
        if team == 0 and fid in raws:
            p, w = panel_from_raw(src, apply_swaps(raws[fid], swaps))
            warnings += ["我方 %s：%s" % (fid, x) for x in w]
            panel = _panel_keys(p)
        elif team == 1 and fid in enemies:
            panel = _panel_keys(enemies[fid]["panel"])
        elif team == 1 and str(fid) in overrides:
            panel = dict(overrides[str(fid)])
        if panel is None:
            warnings.append("队 %d 单位 %s（%s）没有面板，涉及它的伤害将标记为不支持" % (team, fid, f.get("name")))
        units.append({
            "uid": uid_of(team, fid), "team": team, "fighter_id": fid, "race_id": f.get("race_id"),
            "name": f.get("name") or "", "slot": slot_from_xy(f["position"]["x"], f["position"]["y"]),
            "panel": panel,
            "skills": {"normal": skill_entry(src, raw.get("nskill")), "ultimate": skill_entry(src, raw.get("uskills"))},
            "relation": None, "plugins": [], "tags": [],
            "initial": {"max_hp": f.get("max_hp"), "hp": f.get("hp"), "vigour": f.get("vigour"),
                        "shield": raw.get("shp") or 0},
        })
    heroes = {"0": None, "1": None}
    for team, sid in team_heroes(battle).items():
        heroes[str(team)] = hero_entry(src, sid)
    return {"version": 1, "units": units, "heroes": heroes, "scene": _scene(scene),
            "sources": {"kind": "report", "battle_id": battle.get("battle_id"), "formation_id": formation_id,
                        "note": "战报不含契约/召唤关系，relation 留空"}}, warnings


def lineup_from_input(inp):
    """从战斗输入中取出敌方阵容（队伍 1），用于同一关反复推演。"""
    return {"version": 1, "units": [copy.deepcopy(u) for u in inp["units"] if u["team"] == 1],
            "hero": copy.deepcopy(inp["heroes"].get("1")), "sources": copy.deepcopy(inp.get("sources", {}))}


def save_lineup(path, lineup):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(lineup, stream, ensure_ascii=False, indent=2)


def load_lineup(path):
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("units"), list):
        raise ValueError("敌方阵容文件格式不对：%s" % path)
    if any(not isinstance(u, dict) or u.get("team") != 1 for u in data["units"]):
        raise ValueError("敌方阵容只能包含队伍 1 的单位：%s" % path)
    return data
```

注意：`team_heroes` 遇到 `hs: 0` 时不会记录（现有实现只收非零值），所以 `heroes["1"]` 为 None。

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_inputs.py`
Expected: PASS（6 项）

- [ ] **Step 5: 提交（先征得用户同意）**

```bash
git add aoqi_sim/inputs.py tests/sim/test_inputs.py
git commit -m "feat: 从战报生成模拟输入与敌方阵容存取"
```

---

### Task 6: 从阵型代码 + 背包导出生成输入

**Files:**
- Modify: `aoqi_sim/inputs.py`（追加 `from_formation` 与 `_roster_unit`）
- Test: `tests/sim/test_inputs.py`（追加）

**Interfaces:**
- Consumes: Task 5 `skill_entry`、`hero_entry`、`_scene`；`aoqi_client.formation_code` 的 `decode(code)`、`build_slots(decoded, by_base, info)`、`pets_by_base(pets, info)`、`race_info(dict_pets)`；`aoqi_client.panel.progression_props`；Task 1 `RELATIONS`
- Produces: `from_formation(src, code, roster, lineup, instance_choice=None, scene=None) -> (input, warnings)`；`instance_choice` 为 `{本体raceId: 实例ID}`；`src` 需有 `dictionary`（`{raceId字符串: 图鉴记录}`）、`skills`、`cfg`

- [ ] **Step 1: 追加失败测试**

在 `tests/sim/test_inputs.py` 末尾追加：

```python
import base64

from aoqi_sim.inputs import from_formation


def formation_code(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


CODE = formation_code("{v0sc{h{i306260}p{i806250}}ps[{p0r7505}{ar2p1r7580a{p1r7573}}"
                      "{ar1p5r7532a{p8r7397}}{p4r6248}]a6i17}")
DICTIONARY = {str(r): {"raceId": r, "orgName": "精灵%d" % r, "groupRaceId": 0, "quality": ""}
              for r in (7505, 7580, 7573, 7532, 7397, 6248)}


def roster_pet(iid, race, power=10, sgs="66:8:66"):
    return {"instance_id": iid, "race_id": race, "name": "背包%d" % iid, "power": power, "hp": 3000000,
            "speed": 1500, "super_phy_atk": 900000, "super_mag_atk": 200000, "super_phy_def": 400000,
            "super_mag_def": 350000, "crit": 1.0, "anti_crit": 0.38, "hit": 2.0, "evade": 0.4, "strike": 1.0,
            "block": 0.38, "strengthen_power": 100, "resist_power": 84,
            "raw": {"sgs": sgs, "badge": "", "astrolabe": "", "ns": 100000 + race, "us": "%d" % (200000 + race)}}


ROSTER = {"pets": [roster_pet(1, 7505, power=10), roster_pet(2, 7505, power=20), roster_pet(3, 7580),
                   roster_pet(4, 7573), roster_pet(5, 7532), roster_pet(6, 7397)]}
LINEUP = {"version": 1, "units": [{
    "uid": "1:5", "team": 1, "fighter_id": 5, "race_id": 155482, "name": "极渊恶灵", "slot": 7, "panel": None,
    "skills": {"normal": {"id": 115482, "multiplier": None}, "ultimate": {"id": 215482, "multiplier": None}},
    "relation": None, "plugins": [], "tags": ["精英"],
    "initial": {"max_hp": 12050000, "hp": 12050000, "vigour": 50, "shield": 0}}],
    "hero": None, "sources": {"kind": "report"}}


def formation_src():
    return {"dictionary": DICTIONARY, "skills": SKILLS, "cfg": CFG}


def test_from_formation_builds_units_relations_and_warnings():
    inp, warnings = from_formation(formation_src(), CODE, ROSTER, LINEUP)
    out, _ = normalize_input(inp)
    mine = {u["uid"]: u for u in out["units"] if u["team"] == 0}
    assert sorted(mine) == ["0:2", "0:3", "0:4", "0:5", "0:6"]          # 7505 取战斗力高的 2 号
    assert mine["0:4"]["slot"] == 1 and mine["0:4"]["relation"] == {"kind": "神使", "owner": "0:3"}
    assert mine["0:6"]["slot"] == 8 and mine["0:6"]["relation"] == {"kind": "召唤", "owner": "0:5"}
    assert mine["0:2"]["panel"]["生命"] == 3000000 and mine["0:2"]["panel"]["起始气势"] == 80
    assert mine["0:2"]["skills"]["normal"] == {"id": 107505, "multiplier": None}
    assert out["heroes"]["0"]["hp"] == 50000 and out["heroes"]["1"] is None
    assert out["sources"]["formation_index"] == 17 and out["sources"]["extra"] == {"i": 806250}
    assert any("4 号格的 精灵6248 未拥有" in w for w in warnings)
    assert any("另有候选" in w for w in warnings)        # 7505 有两只，默认取战斗力高的并提示
    assert [u["uid"] for u in out["units"] if u["team"] == 1] == ["1:5"]


def test_from_formation_instance_choice():
    inp, _ = from_formation(formation_src(), CODE, ROSTER, LINEUP, instance_choice={7505: 1})
    assert "0:1" in [u["uid"] for u in inp["units"]]
    with pytest.raises(ValueError, match="背包里没有实例 99"):
        from_formation(formation_src(), CODE, ROSTER, LINEUP, instance_choice={7505: 99})
```

（`build_slots` 只把多候选写进格子的 notes，不进 warnings；`from_formation` 需要把 notes 中的「另有候选」追加进 warnings。）

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_inputs.py -k formation`
Expected: FAIL，`ImportError: cannot import name 'from_formation'`

- [ ] **Step 3: 实现**

在 `aoqi_sim/inputs.py` 顶部导入区追加：

```python
from aoqi_client.formation_code import build_slots, decode, pets_by_base, race_info
from aoqi_client.panel import progression_props

from .model import RELATIONS
```

在文件末尾追加：

```python
PANEL_FROM_ROSTER = {"生命": "hp", "速度": "speed", "超物攻": "super_phy_atk", "超魔攻": "super_mag_atk",
                     "超物防": "super_phy_def", "超魔防": "super_mag_def", "暴击率": "crit", "防暴率": "anti_crit",
                     "命中率": "hit", "闪避率": "evade", "破击率": "strike", "格挡率": "block",
                     "强化之力": "strengthen_power", "抵抗之力": "resist_power"}


def _roster_unit(src, pet, slot):
    """背包导出的一只精灵 → 我方单位。面板直接用服务器最终面板（已含养成），起始气势从养成编码重算。"""
    raw = pet.get("raw") or {}
    props, _ = progression_props(raw.get("sgs"), raw.get("badge"), raw.get("astrolabe"), src["cfg"])
    panel = {k: pet.get(v) for k, v in PANEL_FROM_ROSTER.items()}
    panel["起始气势"] = props.get("起始气势", 0.0)
    return {"uid": uid_of(0, pet["instance_id"]), "team": 0, "fighter_id": pet["instance_id"],
            "race_id": pet["race_id"], "name": pet.get("name") or "", "slot": slot, "panel": panel,
            "skills": {"normal": skill_entry(src, raw.get("ns")), "ultimate": skill_entry(src, raw.get("us"))},
            "relation": None, "plugins": [], "tags": [], "initial": None}


def from_formation(src, code, roster, lineup, instance_choice=None, scene=None):
    """阵型代码 + 背包导出 + 敌方阵容 → BattleInput。

    站位、关联关系、英雄技来自阵型代码；面板来自背包。同一本体有多只时默认取战斗力最高者，
    instance_choice={本体raceId: 实例ID} 可指定。阵型代码中 sc.p（含义未确认）原样记入 sources.extra。
    """
    decoded = decode(code)
    info = race_info(src["dictionary"])
    pets = list(roster.get("pets") or [])
    by_base = pets_by_base(pets, info)
    for base, iid in (instance_choice or {}).items():
        chosen = [p for p in pets if p["instance_id"] == iid]
        if not chosen:
            raise ValueError("背包里没有实例 %s" % iid)
        by_base[int(base)] = chosen
    slots, warnings = build_slots(decoded, by_base, info)
    units, placed = [], {}
    for s in slots:
        for note in s["notes"]:
            if note.startswith("另有候选"):
                warnings.append("%d 号格 %s：%s" % (s["slot"], s["base_name"], note))
        if s["base_race_id"] is None:
            continue
        if s["pet"] is None:
            warnings.append("%d 号格的 %s 未拥有，已跳过" % (s["slot"], s["base_name"]))
            continue
        if s["pet"]["instance_id"] in placed:
            continue
        unit = _roster_unit(src, s["pet"], s["slot"])
        units.append(unit)
        placed[s["pet"]["instance_id"]] = unit
    for s in slots:
        if not s["link_type"] or s["link_pet"] is None or s["pet"] is None:
            continue
        if s["link_type"] not in RELATIONS:
            warnings.append("%d 号格的关联类型 %s 未知，未建立关联" % (s["slot"], s["link_type"]))
            continue
        owner = placed[s["pet"]["instance_id"]]
        linked = placed.get(s["link_pet"]["instance_id"])
        if linked is None:                    # 与主体同格的关联精灵（神使）
            linked = _roster_unit(src, s["link_pet"], s["slot"])
            units.append(linked)
            placed[s["link_pet"]["instance_id"]] = linked
        linked["relation"] = {"kind": s["link_type"], "owner": owner["uid"]}
    sc_part = decoded.get("sc") or {}
    hero_sid = (sc_part.get("h") or {}).get("i")
    enemy = [copy.deepcopy(u) for u in lineup["units"]]
    return {"version": 1, "units": units + enemy,
            "heroes": {"0": hero_entry(src, hero_sid), "1": copy.deepcopy(lineup.get("hero"))},
            "scene": _scene(scene),
            "sources": {"kind": "formation_code", "formation_index": decoded.get("i"), "extra": sc_part.get("p"),
                        "enemy": copy.deepcopy(lineup.get("sources", {}))}}, warnings
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_inputs.py`
Expected: PASS（8 项）

- [ ] **Step 5: 提交（先征得用户同意）**

```bash
git add aoqi_sim/inputs.py tests/sim/test_inputs.py
git commit -m "feat: 从阵型代码与背包导出生成模拟输入"
```

---

### Task 7: 战报对照

**Files:**
- Create: `aoqi_sim/compare.py`
- Test: `tests/sim/test_compare.py`

**Interfaces:**
- Consumes: Task 1 `uid_of`；Task 4 的日志格式（`出手`、`伤害`、`不支持` 条目，技能伤害 `source == "技能 %s" % skill_id`）
- Produces:
  - `report_actions(battle) -> list[{"index", "actor", "skill_id", "round", "small_round", "hits": [{"target", "value", "critical", "block"}]}]`
  - `injected_judgements(battle) -> {(攻方uid, 守方uid, n): {"critical", "block"}}`
  - `regular_sequence(battle) -> list[(大回合, 小回合, 队伍, uid)]`（每个大回合、小回合里各方第一个出手者）
  - `compare(result, battle) -> {"status": "equal_observations"/"diverged", "first_difference": dict或None, "simulated_actions", "reported_actions", "first_unsupported"}`；`first_difference` 含 `action`（从 1 计）、`category`（不支持 / 规则偏差 / 数值偏差）、`detail`、`simulated`、`reported`

- [ ] **Step 1: 写失败测试**

`tests/sim/test_compare.py`：

```python
from aoqi_sim.compare import compare, injected_judgements, regular_sequence, report_actions
from aoqi_sim.engine import Engine
from aoqi_sim.rules.judge import Judge
from tests.sim.simbuild import make_input, make_unit


def act(index, actor, skill, target, value, rn=1, prn=1, critical=False, block=False):
    return {"index": index, "kind": "skill", "skill_id": skill, "reported_round_number": rn,
            "reported_player_round_number": prn,
            "source": {"team_id": actor[0], "fighter_id": actor[1]},
            "targets": [{"team_id": target[0], "fighter_id": target[1], "critical": critical, "block": block,
                         "raw": {"tn": {"att_hps": str(-value), "att_shps": "0"}}},
                        {"team_id": 9, "fighter_id": 9, "raw": {"tn": {"ahp": 1}}}]}


def duel_report(last_value=1000, critical=False):
    return {"actions": [
        {"index": 0, "kind": "representer_event", "source": None, "targets": []},
        act(1, (0, 1), 101, (1, 2), 500, prn=1),
        act(2, (1, 2), 102, (0, 1), 500, prn=1),
        act(3, (0, 1), 201, (1, 2), last_value, rn=2, prn=1, critical=critical)]}


def run(report):
    data = make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    return Engine(data, {}, judge=Judge(injected=injected_judgements(report))).run()


def test_report_actions_and_injection():
    acts = report_actions(duel_report())
    assert [(a["actor"], a["skill_id"], a["hits"][0]["value"]) for a in acts] == [
        ("0:1", 101, 500), ("1:2", 102, 500), ("0:1", 201, 1000)]
    assert len(acts[0]["hits"]) == 1                       # 没有伤害字段的目标记录不算命中
    inj = injected_judgements(duel_report(critical=True))
    assert inj[("0:1", "1:2", 2)] == {"critical": True, "block": False}


def test_compare_equal():
    report = duel_report()
    out = compare(run(report), report)
    assert out["status"] == "equal_observations" and out["first_difference"] is None
    assert out["simulated_actions"] == out["reported_actions"] == 3


def test_compare_numeric_difference():
    report = duel_report(last_value=999)
    out = compare(run(report), report)
    d = out["first_difference"]
    assert out["status"] == "diverged" and d["action"] == 3 and d["category"] == "数值偏差"
    assert d["simulated"]["hits"][0]["value"] == 1000 and d["reported"]["hits"][0]["value"] == 999


def test_compare_rule_difference_and_count():
    report = duel_report()
    report["actions"][2]["source"]["fighter_id"] = 1
    report["actions"][2]["source"]["team_id"] = 0
    out = compare(run(duel_report()), report)
    assert out["first_difference"]["category"] == "规则偏差" and out["first_difference"]["detail"] == "出手者不同"
    short = {"actions": duel_report()["actions"][:3]}
    out = compare(run(duel_report()), short)
    assert out["first_difference"]["detail"].startswith("出手次数不同")


def test_compare_marks_unsupported_before_difference():
    data = make_input([make_unit(0, 1, 0, normal=None), make_unit(1, 2, 0)])
    result = Engine(data, {}).run()
    out = compare(result, duel_report())
    assert out["first_difference"]["category"] == "不支持"
    assert out["first_unsupported"]["message"] == "技能 101 的伤害倍率未知"


def test_regular_sequence_takes_first_actor_per_side():
    report = {"actions": [act(1, (0, 1), 101, (1, 2), 1, prn=1), act(2, (0, 3), 103, (1, 2), 1, prn=1),
                          act(3, (1, 2), 102, (0, 1), 1, prn=1), act(4, (0, 3), 103, (1, 2), 1, prn=2)]}
    assert regular_sequence(report) == [(1, 1, 0, "0:1"), (1, 1, 1, "1:2"), (1, 2, 0, "0:3")]
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_compare.py`
Expected: FAIL，`ModuleNotFoundError: No module named 'aoqi_sim.compare'`

- [ ] **Step 3: 实现 `aoqi_sim/compare.py`**

```python
"""对照模式：把战报判定注入引擎，再逐条比较模拟与战报，找出第一处差异。"""
from .model import uid_of


def report_actions(battle):
    """战报中的精灵出手（不含虚拟代表事件）及其直接伤害（att_hps + att_shps）。"""
    out = []
    for a in battle.get("actions") or []:
        src = a.get("source")
        if a.get("kind") != "skill" or not src:
            continue
        hits = []
        for t in a.get("targets") or []:
            tn = (t.get("raw") or {}).get("tn") or {}
            if "att_hps" not in tn and "att_shps" not in tn:
                continue
            value = -(float(tn.get("att_hps") or 0) + float(tn.get("att_shps") or 0))
            hits.append({"target": uid_of(t["team_id"], t["fighter_id"]), "value": int(round(value)),
                         "critical": bool(t.get("critical")), "block": bool(t.get("block"))})
        out.append({"index": a.get("index"), "actor": uid_of(src["team_id"], src["fighter_id"]),
                    "skill_id": a.get("skill_id"), "round": a.get("reported_round_number"),
                    "small_round": a.get("reported_player_round_number"), "hits": hits})
    return out


def injected_judgements(battle):
    out, counts = {}, {}
    for act in report_actions(battle):
        for h in act["hits"]:
            key = (act["actor"], h["target"])
            counts[key] = counts.get(key, 0) + 1
            out[key + (counts[key],)] = {"critical": h["critical"], "block": h["block"]}
    return out


def regular_sequence(battle):
    """每个 (大回合, 小回合) 中各方第一个出手者，用于研究常规出手顺序（不含同一小回合内的额外出手）。"""
    seen, out = set(), []
    for act in report_actions(battle):
        team = int(act["actor"].split(":")[0])
        key = (act["round"], act["small_round"], team)
        if key in seen:
            continue
        seen.add(key)
        out.append((act["round"], act["small_round"], team, act["actor"]))
    return out


def _sim_actions(log):
    """模拟日志 → 出手列表。end 为这次出手的最后一条日志序号（下一次出手之前），用于判断差异前是否已有「不支持」。"""
    out, cur = [], None
    for e in log:
        if e["type"] == "出手":
            if cur is not None:
                cur["end"] = e["seq"] - 1
            cur = {"seq": e["seq"], "end": e["seq"], "actor": e["actor"], "skill_id": e["skill_id"], "hits": []}
            out.append(cur)
        elif (e["type"] == "伤害" and cur is not None and e["actor"] == cur["actor"]
              and e["source"] == "技能 %s" % cur["skill_id"]):
            cur["hits"].append({"target": e["target"], "value": e["value"], "seq": e["seq"]})
    if cur is not None and log:
        cur["end"] = log[-1]["seq"]
    return out


def compare(result, battle):
    sim, real = _sim_actions(result["log"]), report_actions(battle)
    unsupported = [e for e in result["log"] if e["type"] == "不支持"]
    first = None
    for i in range(min(len(sim), len(real))):
        s, r = sim[i], real[i]
        diff = None
        if s["actor"] != r["actor"]:
            diff = ("规则偏差", "出手者不同")
        elif s["skill_id"] != r["skill_id"]:
            diff = ("规则偏差", "技能不同")
        elif [h["target"] for h in s["hits"][:1]] != [h["target"] for h in r["hits"][:1]]:
            diff = ("规则偏差", "目标不同")
        elif s["hits"] and r["hits"] and s["hits"][0]["value"] != r["hits"][0]["value"]:
            diff = ("数值偏差", "伤害不同")
        if diff:
            first = {"action": i + 1, "category": diff[0], "detail": diff[1], "simulated": s, "reported": r}
            break
    if first is None and len(sim) != len(real):
        i = min(len(sim), len(real))
        first = {"action": i + 1, "category": "规则偏差",
                 "detail": "出手次数不同（模拟 %d，战报 %d）" % (len(sim), len(real)),
                 "simulated": sim[i] if i < len(sim) else None, "reported": real[i] if i < len(real) else None}
    if first is not None:
        limit = first["simulated"]["end"] if first["simulated"] else float("inf")
        before = [u for u in unsupported if u["seq"] <= limit]
        if before:
            first["detail"] = "%s；此前已有未实现的机制：%s" % (first["detail"], before[0]["message"])
            first["category"] = "不支持"
    return {"status": "equal_observations" if first is None else "diverged", "first_difference": first,
            "simulated_actions": len(sim), "reported_actions": len(real),
            "first_unsupported": unsupported[0] if unsupported else None}
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_compare.py`
Expected: PASS（6 项）

- [ ] **Step 5: 提交（先征得用户同意）**

```bash
git add aoqi_sim/compare.py tests/sim/test_compare.py
git commit -m "feat: 模拟结果与战报逐条对照"
```

---

### Task 8: 命令行入口与文档

**Files:**
- Create: `battle_sim_main.py`
- Modify: `CLAUDE.md`（项目概述、常用命令、架构要点各补一段）
- Modify: `docs/battle-report-usage.md`（新增「通用对战模拟」一节）
- Test: `tests/sim/test_sim_main.py`

**Interfaces:**
- Consumes: Task 3 `load_dir`、`PluginError`；Task 4 `Engine`、`SimulationError`；Task 5/6 `from_report`、`from_formation`、`lineup_from_input`、`save_lineup`、`load_lineup`；Task 7 `compare`、`injected_judgements`；Task 1 `InputError`；现有 `aoqi_sim.sources.load_sources/load_battle/KEYS/pets_from_messages`、`damage_check_main.parse_swap/pcap_pets`
- Produces: `main(argv=None) -> int`，子命令 `from-report`、`from-code`、`run`、`compare`；退出码 0 完成、1 失败

- [ ] **Step 1: 写失败测试**

`tests/sim/test_sim_main.py`：

```python
import json

import battle_sim_main as app
from tests.sim.simbuild import make_input, make_unit


def write(path, data):
    path.write_text(json.dumps(data, ensure_ascii=False), encoding="utf-8")
    return str(path)


def test_run_writes_result_and_log(tmp_path):
    inp = write(tmp_path / "in.json", make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]))
    plugins = tmp_path / "plugins"
    plugins.mkdir()
    code = app.main(["run", "--input", inp, "--plugins", str(plugins), "--out", str(tmp_path / "out")])
    assert code == 0
    result = json.loads((tmp_path / "out" / "sim-result.json").read_text(encoding="utf-8"))
    assert result["winner"] == 0
    text = (tmp_path / "out" / "sim-log.txt").read_text(encoding="utf-8")
    assert "胜方：0" in text and "单位1" in text


def test_run_rejects_bad_input_without_traceback(tmp_path, capsys):
    bad = make_input([make_unit(0, 1, 0)])
    code = app.main(["run", "--input", write(tmp_path / "in.json", bad), "--plugins", str(tmp_path),
                     "--out", str(tmp_path / "out")])
    assert code == 1 and "阵营 1 没有单位" in capsys.readouterr().out
    assert not (tmp_path / "out").exists()


def test_compare_writes_report(tmp_path):
    inp = write(tmp_path / "in.json", make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]))
    inspection = {"status": "found", "capture_complete": True, "battles": [{"actions": [
        {"index": 1, "kind": "skill", "skill_id": 101, "reported_round_number": 1,
         "reported_player_round_number": 1, "source": {"team_id": 0, "fighter_id": 1},
         "targets": [{"team_id": 1, "fighter_id": 2, "critical": False, "block": False,
                      "raw": {"tn": {"att_hps": "-499"}}}]}]}]}
    code = app.main(["compare", "--input", inp, "--inspection", write(tmp_path / "insp.json", inspection),
                     "--plugins", str(tmp_path), "--out", str(tmp_path / "cmp")])
    assert code == 0
    report = json.loads((tmp_path / "cmp" / "sim-compare.json").read_text(encoding="utf-8"))
    assert report["first_difference"]["category"] == "数值偏差"
    assert "第一处差异" in (tmp_path / "cmp" / "sim-compare.txt").read_text(encoding="utf-8")
```

- [ ] **Step 2: 运行测试确认失败**

Run: `python -m pytest -q tests/sim/test_sim_main.py`
Expected: FAIL，`ModuleNotFoundError: No module named 'battle_sim_main'`

- [ ] **Step 3: 实现 `battle_sim_main.py`**

```python
"""通用对战模拟（骨架）：生成输入、运行、与战报对照。

子命令：
  from-report  从战报检查结果生成战斗输入（可同时保存敌方阵容）
  from-code    从阵型代码 + 背包导出 + 敌方阵容生成战斗输入
  run          运行一场模拟
  compare      对照模式：注入战报判定后运行，并找出与战报的第一处差异
退出码：0 完成，1 读取、校验或运行失败。
"""
import argparse
import json
import os
from pathlib import Path
import sys
import tempfile

from aoqi_client.formation_code import FormationCodeError
from aoqi_client.gamemsg import MessageError
from aoqi_client.panel import PanelError
from aoqi_client.pcap import PcapError
from aoqi_client.progconfig import ConfigError
from aoqi_client.resources import Downloader, FetchError, ResourceError, fetch_all
from aoqi_sim.compare import compare, injected_judgements
from aoqi_sim.effects import PluginError
from aoqi_sim.engine import Engine, SimulationError
from aoqi_sim.inputs import from_formation, from_report, lineup_from_input, load_lineup, save_lineup
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_dir
from aoqi_sim.rules.judge import Judge
from aoqi_sim.sources import KEYS, load_battle, load_sources
from damage_check_main import parse_swap, pcap_pets

HERE = Path(__file__).resolve().parent
ERRORS = (OSError, ValueError, KeyError, TypeError, InputError, PluginError, SimulationError, PanelError,
          ConfigError, FetchError, ResourceError, PcapError, MessageError, FormationCodeError)


def _write(target, contents):
    target.mkdir(parents=True, exist_ok=True)
    for name, content in contents.items():
        temporary = None
        try:
            with tempfile.NamedTemporaryFile(mode="w", encoding="utf-8", dir=target, prefix=".sim-",
                                             suffix=".tmp", delete=False) as stream:
                temporary = Path(stream.name)
                stream.write(content)
            os.replace(temporary, target / name)
        finally:
            if temporary is not None and temporary.exists():
                temporary.unlink()


def _dump(data):
    return json.dumps(data, ensure_ascii=False, indent=2, default=str)


def _read_json(path):
    with open(path, encoding="utf-8-sig") as stream:
        return json.load(stream)


def _names(inp):
    return {u["uid"]: u["name"] for u in inp["units"]}


def log_text(result, inp):
    names = _names(inp)
    n = lambda uid: "%s(%s)" % (names.get(uid, uid), uid)
    lines = ["奥奇传说对战模拟（骨架，多数规则待研究）",
             "胜方：%s；原因：%s；大回合：%s" % (result["winner"], result["reason"], result["rounds"]),
             "不支持的机制：%d 处" % len(result["unsupported"])]
    for e in result["log"]:
        head = "#%d 回合%s-%s %s" % (e["seq"], e["round"], e["small_round"], e["type"])
        if e["type"] == "出手":
            lines.append("%s %s 技能 %s（%s，气势 %s）" % (head, n(e["actor"]), e["skill_id"], e["kind"], e["vigour"]))
        elif e["type"] == "伤害":
            lines.append("%s %s → %s %s%s%s，剩余生命 %s %s" % (
                head, n(e["actor"]), n(e["target"]), e["value"], " 暴击" if e["critical"] else "",
                " 格挡" if e["block"] else "", e["hp_after"], "；".join(e["notes"])))
        elif e["type"] == "死亡":
            lines.append("%s %s 被 %s 击倒" % (head, n(e["unit"]), n(e["by"])))
        elif e["type"] == "不支持":
            lines.append("%s %s（%s）" % (head, e["message"], e["source"]))
        elif e["type"] in ("效果", "气势", "阵营资源"):
            lines.append("%s %s" % (head, {k: v for k, v in e.items() if k not in ("seq", "round", "small_round", "type")}))
        else:
            lines.append(head)
    for w in result["warnings"]:
        lines.append("警告：%s" % w)
    return "\n".join(lines) + "\n"


def compare_text(report, inp):
    names = _names(inp)
    lines = ["奥奇传说模拟与战报对照（对照模式：已注入战报的暴击/格挡判定）",
             "状态：%s；模拟出手 %d 次，战报出手 %d 次" % (report["status"], report["simulated_actions"],
                                                 report["reported_actions"])]
    d = report["first_difference"]
    if d:
        lines.append("第一处差异：第 %d 次出手，%s：%s" % (d["action"], d["category"], d["detail"]))
        for label, act in (("模拟", d["simulated"]), ("战报", d["reported"])):
            if act:
                hit = act["hits"][0] if act["hits"] else None
                lines.append("  %s：%s 技能 %s → %s" % (label, names.get(act["actor"], act["actor"]), act["skill_id"],
                                                    "%s %s" % (names.get(hit["target"], hit["target"]), hit["value"]) if hit else "无伤害"))
    else:
        lines.append("受检字段全部一致（不代表规则已验证）")
    if report["first_unsupported"]:
        lines.append("第一个未实现的机制：%s" % report["first_unsupported"]["message"])
    return "\n".join(lines) + "\n"


def cmd_from_report(a, downloader):
    battle = load_battle(a.inspection, a.battle)
    roster = _read_json(a.roster) if a.roster and os.path.exists(a.roster) else {"pets": []}
    raws = {int(p["instance_id"]): p.get("raw") or {} for p in roster.get("pets") or []}
    if a.pcap:
        for iid, rec in pcap_pets(a.pcap).items():
            raws.setdefault(iid, rec)
    src = load_sources(fetch_all(downloader, keys=KEYS).files)
    overrides = _read_json(a.enemy_panels) if a.enemy_panels else None
    inp, warnings = from_report(src, battle, raws, a.swap or [], a.formation, overrides)
    contents = {os.path.basename(a.out): _dump(inp)}
    _write(Path(a.out).resolve().parent, contents)
    if a.save_enemy:
        save_lineup(a.save_enemy, lineup_from_input(inp))
    for w in warnings:
        print("警告：%s" % w)
    print("已生成战斗输入：%s" % a.out)
    return 0


def cmd_from_code(a, downloader):
    roster = _read_json(a.roster)
    lineup = load_lineup(a.enemy)
    choice = {}
    for item in a.pick or []:
        base, iid = item.split("=")
        choice[int(base)] = int(iid)
    src = load_sources(fetch_all(downloader, keys=KEYS).files)
    inp, warnings = from_formation(src, a.code, roster, lineup, choice)
    _write(Path(a.out).resolve().parent, {os.path.basename(a.out): _dump(inp)})
    for w in warnings:
        print("警告：%s" % w)
    print("已生成战斗输入：%s" % a.out)
    return 0


def cmd_run(a):
    inp = _read_json(a.input)
    if a.seed is not None:
        inp.setdefault("scene", {})["seed"] = a.seed
    result = Engine(inp, load_dir(a.plugins)).run()
    _write(Path(a.out), {"sim-result.json": _dump(result), "sim-log.txt": log_text(result, inp)})
    print("模拟完成：胜方 %s（%s），不支持的机制 %d 处，结果在 %s" % (
        result["winner"], result["reason"], len(result["unsupported"]), a.out))
    return 0


def cmd_compare(a):
    inp = _read_json(a.input)
    battle = load_battle(a.inspection, a.battle)
    result = Engine(inp, load_dir(a.plugins), judge=Judge(injected=injected_judgements(battle))).run()
    report = compare(result, battle)
    _write(Path(a.out), {"sim-result.json": _dump(result), "sim-compare.json": _dump(report),
                         "sim-compare.txt": compare_text(report, inp)})
    d = report["first_difference"]
    print("对照完成：%s%s，结果在 %s" % (report["status"],
                                     "；第一处差异在第 %d 次出手（%s）" % (d["action"], d["category"]) if d else "", a.out))
    return 0


def main(argv=None):
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(errors="replace")
    p = argparse.ArgumentParser(description="通用对战模拟（骨架）")
    sub = p.add_subparsers(dest="command")
    r = sub.add_parser("from-report", help="从战报生成战斗输入")
    r.add_argument("--inspection", required=True)
    r.add_argument("--battle", type=int, default=1)
    r.add_argument("--roster", default=str(HERE / "output" / "roster.json"))
    r.add_argument("--pcap", help="同场战斗抓包，补齐背包缺少的精灵")
    r.add_argument("--formation", help="敌方关卡阵型 ID（有布阵模板时可得到敌方面板）")
    r.add_argument("--enemy-panels", help="手填的敌方面板 JSON：{\"单位ID\": 面板}")
    r.add_argument("--swap", action="append", type=parse_swap, help="替换星神后重算面板：实例ID:原片段=新片段")
    r.add_argument("--save-enemy", help="同时把敌方阵容保存到该文件")
    r.add_argument("--out", required=True, help="输出的战斗输入 JSON")
    r.add_argument("--cache", default=str(HERE / "cache"))
    c = sub.add_parser("from-code", help="从阵型代码 + 背包 + 敌方阵容生成战斗输入")
    c.add_argument("--code", required=True)
    c.add_argument("--enemy", required=True, help="敌方阵容 JSON（from-report --save-enemy 生成）")
    c.add_argument("--roster", default=str(HERE / "output" / "roster.json"))
    c.add_argument("--pick", action="append", help="指定实例：本体raceId=实例ID")
    c.add_argument("--out", required=True)
    c.add_argument("--cache", default=str(HERE / "cache"))
    for name, helptext in (("run", "运行一场模拟"), ("compare", "与战报对照")):
        s = sub.add_parser(name, help=helptext)
        s.add_argument("--input", required=True)
        s.add_argument("--plugins", default=str(HERE / "plugins"))
        s.add_argument("--out", required=True)
        if name == "run":
            s.add_argument("--seed", type=int)
        else:
            s.add_argument("--inspection", required=True)
            s.add_argument("--battle", type=int, default=1)
    a = p.parse_args(argv)
    if a.command is None:
        p.print_help()
        return 1
    try:
        if a.command == "from-report":
            return cmd_from_report(a, Downloader(a.cache))
        if a.command == "from-code":
            return cmd_from_code(a, Downloader(a.cache))
        if a.command == "run":
            return cmd_run(a)
        return cmd_compare(a)
    except ERRORS as e:
        print("失败：%s" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
```

- [ ] **Step 4: 运行测试确认通过**

Run: `python -m pytest -q tests/sim/test_sim_main.py`
Expected: PASS（3 项）

- [ ] **Step 5: 更新文档**

`CLAUDE.md` 项目概述的入口列表末尾追加一行：

```markdown
- `battle_sim_main.py`：通用对战模拟（骨架）。`from-report`/`from-code` 生成战斗输入，`run` 运行，`compare` 注入战报判定后逐条对照、给出第一处差异。规则多数待研究，结果不能当作可靠预测。
```

常用命令代码块末尾追加：

```bash
python battle_sim_main.py from-report --inspection output/battle/sample-1/battle-inspection.json --pcap capture/roster-日期-时间.pcapng --save-enemy output/sim/enemy.json --out output/sim/input.json
python battle_sim_main.py from-code --code "AQ…LEGEND" --enemy output/sim/enemy.json --out output/sim/mine.json
python battle_sim_main.py run --input output/sim/mine.json --out output/sim/run-1
python battle_sim_main.py compare --input output/sim/input.json --inspection output/battle/sample-1/battle-inspection.json --out output/sim/cmp-1
```

架构要点「面板与开战初始化（模拟器）」小节末尾追加：

```markdown
- 通用引擎（设计见 `docs/superpowers/specs/2026-10-02-battle-engine-design.md`）：`model.py` 校验输入 → `engine.py` 固定主循环（大回合 → 小回合双方交替出手）→ 时机钩子触发 `plugins.py` 中的触发器 → `effects.py` 积木。规则在 `aoqi_sim/rules/`，每项带验证状态（`RULE_STATUS`）。精灵技能、星神、词条、关卡规则、PVP 加成都用同一套插件（`plugins/` 下的 JSON），未知积木/字段/选择器/时机拒绝加载；未实现的积木（`PLANNED`）运行时记「不支持」。战报坐标换算格子 `slot = y*3 + x`。回合上限判挑战方负。
```

`docs/battle-report-usage.md` 在「下一批完整战斗怎么采」之前插入：

~~~markdown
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
~~~

- [ ] **Step 6: 运行全套测试**

Run: `python -m pytest -q`
Expected: PASS（原有 293 项 + 新增）

- [ ] **Step 7: 提交（先征得用户同意）**

```bash
git add battle_sim_main.py tests/sim/test_sim_main.py CLAUDE.md docs/battle-report-usage.md
git commit -m "feat: 通用对战模拟命令行入口"
```

---

### Task 9: 出手顺序研究（真实战报，决策门）

目标（设计文档 5.2）：神运死令 10 场中，第 1 大回合的常规出手顺序（不含额外出手）由排序模块复现。这是研究任务：先用真实数据检验候选规则，只有检验通过才改默认规则。

**Files:**
- Create（不提交）：`output/sim/order_probe.py`
- Modify（视结论）：`aoqi_sim/rules/__init__.py`、`aoqi_sim/rules/order.py`、`tests/sim/test_rules.py`
- Modify：`docs/research/2026-10-02-shenyunsiling-controlled-notes.md`（追加「出手顺序」一节）

**Interfaces:**
- Consumes: Task 5 `from_report`；Task 7 `regular_sequence`；Task 2 `side_order`、`first_side`
- Produces: 研究结论；若候选规则通过，`DEFAULT_RULES["order"]`/`["first"]` 更新并在 `RULE_STATUS` 标为「实战验证（神运死令 10 场第 1 大回合）」

- [ ] **Step 1: 为 10 场生成战斗输入**

```bash
python battle_sim_main.py from-report --inspection output/battle/roster-20261002-120523/battle-inspection.json --pcap capture/roster-20261002-120523.pcapng --swap 1120:70:6:80=89:6:80 --swap 1354:88:6:79=85:6:79 --swap 1069:88:6:79=91:6:79 --swap 1989:88:1:79=79:1:79 --out output/sim/120523-input.json
```

其余 9 场的替换参数（与 `docs/research/2026-10-02-shenyunsiling-controlled-notes.md` 一致）：

| 场次 | `--swap` 参数 |
|---|---|
| 120551、120609、120629 | 同 120523 |
| 120725 | `--swap 1069:88:6:79=91:6:79 --swap 1989:88:1:79=79:1:79` |
| 121112 | 无 |
| 124809、124836 | `--swap 1120:78:6:78=63:6:63` |
| 125213、125230 | `--swap 1120:78:6:78=63:6:63 --swap 1356:88:6:79=87:6:79` |

Expected：每场都输出「已生成战斗输入」，警告只包含敌方单位没有面板。

- [ ] **Step 2: 写检验脚本**

`output/sim/order_probe.py`（`output/` 已被忽略，不提交）：

```python
"""检验候选出手顺序规则：与 10 场战报第 1 大回合的常规出手者逐一比较。"""
import json
import sys

sys.path.insert(0, ".")
from aoqi_sim.compare import regular_sequence
from aoqi_sim.engine import UnitState
from aoqi_sim.model import normalize_input
from aoqi_sim.rules.order import first_side, side_order
from aoqi_sim.sources import load_battle

RUNS = ["120523", "120551", "120609", "120629", "120725", "121112", "124809", "124836", "125213", "125230"]
CANDIDATES = [("slot", "team_speed"), ("speed", "team_speed"), ("slot", "challenger"), ("speed", "challenger")]


def expected_first_round(battle):
    seq = [x for x in regular_sequence(battle) if x[0] == 1]
    return [(team, uid) for _, _, team, uid in seq]


def predicted_first_round(inp, order, first):
    units = [UnitState(spec, inp["heroes"].get(str(spec["team"]))) for spec in inp["units"]]
    orders = {t: side_order([u for u in units if u.team == t], order) for t in (0, 1)}
    speed = {t: sum(u.speed or 0 for u in units if u.team == t and u.spec["relation"] is None) for t in (0, 1)}
    f = first_side(speed, first, inp["scene"]["challenger"])
    out = []
    for k in range(max(len(orders[0]), len(orders[1]))):
        for team in (f, 1 - f):
            if k < len(orders[team]):
                out.append((team, orders[team][k]))
    return out


for order, first in CANDIDATES:
    ok = 0
    for run in RUNS:
        inp, _ = normalize_input(json.load(open("output/sim/%s-input.json" % run, encoding="utf-8")))
        battle = load_battle("output/battle/roster-20261002-%s/battle-inspection.json" % run)
        exp, pred = expected_first_round(battle), predicted_first_round(inp, order, first)
        n = len(exp)
        same = exp == pred[:n]
        ok += same
        if not same and run == RUNS[0]:
            print("  %s/%s 在 %s 的首个不同：" % (order, first, run),
                  next(((i, exp[i], pred[i] if i < len(pred) else None) for i in range(n) if i >= len(pred) or exp[i] != pred[i]), None))
    print("候选 order=%s first=%s：%d/10 场第 1 大回合一致" % (order, first, ok))
for run in RUNS[:1]:
    battle = load_battle("output/battle/roster-20261002-%s/battle-inspection.json" % run)
    print("战报 %s 第 1 大回合常规出手：%s" % (run, expected_first_round(battle)))
```

注意：敌方单位没有面板时 `speed` 为 None，按 0 计；`speed` 候选对敌方不可靠，脚本输出会反映这一点。

- [ ] **Step 3: 运行脚本**

Run: `python output/sim/order_probe.py`
Expected：每个候选一行「x/10 场第 1 大回合一致」，以及战报的实际顺序。

- [ ] **Step 4: 按结果二选一**

- 若某个候选 10/10 一致：把 `aoqi_sim/rules/__init__.py` 中对应的 `DEFAULT_RULES` 改为该候选，`RULE_STATUS["出手顺序"]`、`RULE_STATUS["先手方"]` 改为 `"实战验证（神运死令 10 场第 1 大回合）"`；在 `tests/sim/test_rules.py` 追加断言默认值与状态的测试；运行 `python -m pytest -q tests/sim` 确认通过。
- 若没有候选全部一致：不改默认规则。在研究笔记中记录每个候选的一致场数、第 120523 场的实际常规顺序（只写 raceId 和格子，不写账号信息）与首个不同处，并列出下一步要检验的假设（例如按战报行动队列字段 `RoundQueue` 直接解析、按格子纵深优先、按单位速度并区分阵营）。

- [ ] **Step 5: 更新研究笔记**

在 `docs/research/2026-10-02-shenyunsiling-controlled-notes.md` 末尾追加「出手顺序（第 1 大回合）」一节，内容为 Step 4 的结论与数据。

- [ ] **Step 6: 提交（先征得用户同意）**

```bash
git add docs/research/2026-10-02-shenyunsiling-controlled-notes.md aoqi_sim/rules tests/sim/test_rules.py
git commit -m "docs: 出手顺序研究结论"
```

---

### Task 10: 14 场战报回归与验收记录

**Files:**
- Modify：`docs/superpowers/plans/2026-10-01-battle-simulator-roadmap.md`（第 13 节追加进展）
- Modify：`docs/research/2026-10-02-shenyunsiling-controlled-notes.md`（追加「引擎对照」一节）

**Interfaces:**
- Consumes: Task 8 命令行；Task 9 生成的 10 份输入
- Produces: 14 场对照结果与验收结论记录

- [ ] **Step 1: 为灵初路因加德 4 场生成输入（敌方面板来自布阵模板）**

```bash
python battle_sim_main.py from-report --inspection output/battle/roster-20261002-104320/battle-inspection.json --formation 33981 --out output/sim/104320-input.json
```

对 104417、104445 以及 `output/battle/sample-20261002-000551/battle-inspection.json` 做同样操作。注意：这 4 场我方单位不在当前背包导出中时，面板为 None，开战值仍来自战报。

- [ ] **Step 2: 14 场逐一对照**

```bash
python battle_sim_main.py compare --input output/sim/104320-input.json --inspection output/battle/roster-20261002-104320/battle-inspection.json --out output/sim/104320-compare
```

对其余 13 场同样执行。神运死令 10 场在输入里加上场景插件后再跑一次：把 `scene.plugins` 改为 `{"0": [], "1": ["scene.shenyunsiling-4"]}`，并给极渊恶灵（单位 5）加 `"tags": ["精英"]`。

Expected：14 场全部输出「对照完成」，不出现「失败：」；每场 `sim-compare.txt` 给出第一处差异与类别。

- [ ] **Step 3: 自由模式冒烟**

```bash
python battle_sim_main.py run --input output/sim/121112-input.json --out output/sim/121112-run --seed 1
```

Expected：输出「模拟完成」，`sim-log.txt` 从「开战」到「结束」完整。

- [ ] **Step 4: 阵型代码冒烟**

用用户提供的阵型代码与上一步保存的敌方阵容：

```bash
python battle_sim_main.py from-report --inspection output/battle/roster-20261002-121112/battle-inspection.json --pcap capture/roster-20261002-121112.pcapng --save-enemy output/sim/shenyunsiling-4-enemy.json --out output/sim/121112-input.json
python battle_sim_main.py from-code --code "AQe3Ywc2N7dHN7c1tdfWh7aTMwNjM2Mn1we2k4MDYyNTB9fXBzW3twMHI3NTA1fXthcjJwMXI3NTgwYXtwMXI3NTczfX17cDJyNzU0Nn17cDRyNjI0OH17YXIxcDVyNzUzMmF7cDhyNzM5N319e3A2cjYzNjJ9XWE2aTE3fQ==LEGEND" --enemy output/sim/shenyunsiling-4-enemy.json --out output/sim/code-input.json
python battle_sim_main.py run --input output/sim/code-input.json --out output/sim/code-run
```

Expected：生成输入时列出未拥有或多候选的警告（如有），运行输出「模拟完成」。

- [ ] **Step 5: 记录验收结论**

在研究笔记追加「引擎对照」一节：14 场每场的第一处差异位置与类别（表格），出现最多的类别，以及据此排出的下一步（例如先实现连击/连携的额外出手、先解析行动队列）。在路线文档第 13 节追加一段进展，说明首版验收标准的达成情况：

- 阵型代码 + 背包 + 敌方阵容 → 自由模式完整运行：达成 / 未达成；
- 14 场对照不崩溃并给出第一处差异：达成 / 未达成；
- 第 1 大回合常规出手顺序复现：Task 9 的结论；
- 首版积木与单元测试：达成。

- [ ] **Step 6: 运行全套测试并提交（先征得用户同意）**

Run: `python -m pytest -q`
Expected: PASS

```bash
git add docs/superpowers/plans/2026-10-01-battle-simulator-roadmap.md docs/research/2026-10-02-shenyunsiling-controlled-notes.md
git commit -m "docs: 通用引擎首版对照与验收记录"
```
