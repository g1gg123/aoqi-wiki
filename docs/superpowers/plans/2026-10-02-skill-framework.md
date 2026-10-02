# 技能框架（技能建模子项目 1）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 给对战引擎补上状态、计数器、灵盾/回血/复生/毁灭伤害、连击/连携、额外完整回合等通用能力，加上技能描述解析、词条插件库、按 raceId 注册的专属处理器、自动装配和两项新重放检查，并用雷（race7433）、极（race7396）两只试点验证。

**Architecture:** 纯函数模块（`status.py`、`skills.py`、`TurnQueue` 扩展）先行，可以并行派给 Codex；引擎集成、积木、处理器、装配、重放由 Claude 完成。处理器只通过 `HandlerAPI` 调用引擎能力，不直接改 `UnitState`。

**Tech Stack:** Python 3.8、pytest。

**Spec:** `docs/superpowers/specs/2026-10-02-skill-framework-design.md`

## Global Constraints

- 兼容 Python 3.8：不用 `list[int]` 这类运行时泛型注解，不用 `match`，不用 `str.removeprefix`。
- 代码注释、日志、报错信息一律简体中文。
- 测试只用合成数据；不读取、不提交 `capture/`、`output/`、`cache/`。
- 社区或推测得来的规则一律登记为「待验证」，不写成事实。
- 每个任务结束时 `python -m pytest -q` 全部通过（开始时 484 项）。

## Review Focus

1. 同名状态重复添加（叠层、次数相加、持续时间取长）时不能出现两份同名状态。→ Task 1 `test_add_same_name_merges`。
2. 处理器或插件在「出手后」再次授予连击时，连击中的出手不能再生成连击（否则无限循环到 MAX_EVENTS）。→ Task 5 `test_combo_does_not_chain`。
3. 单位插件写成 `{"id", "params"}` 但缺少必填参数时，应在装载时报清楚的 `InputError`，而不是运行到积木时报 `KeyError`。→ Task 6 `test_missing_required_param`。
4. 死亡复生触发时单位不能离开队列，也不能触发「击杀」「首次死亡」。→ Task 4 `test_revive_keeps_queue_and_skips_kill_hooks`。
5. 重放中额外出手预测与战报不一致后，待执行的额外出手要清空，不能把错误带到后面的记录。→ Task 9 `test_extra_action_mismatch_clears_pending`。

## 文件结构

| 文件 | 任务 | 职责 |
|---|---|---|
| `aoqi_sim/status.py`（新） | 1 | `Status`、`StatusBook`：层数、次数、持续时间、标签、免疫 |
| `aoqi_sim/skills.py`（新） | 2 | `parse_skill`、`split_clauses`、`entry_refs`、`parse_param` |
| `aoqi_sim/rules/order.py` | 3 | `TurnQueue.append/push_front/grant_now`、`extra` 标记 |
| `aoqi_sim/engine.py` | 4、5、7 | 状态/计数器/灵盾/回血/复生/毁灭/固伤；额外出手与额外回合；处理器分发 |
| `aoqi_sim/rules/__init__.py` | 5 | 新规则项 `combo_trigger`，`RULE_STATUS` 新条目 |
| `aoqi_sim/effects.py`、`aoqi_sim/plugins.py`、`aoqi_sim/model.py` | 6 | 新积木、插件参数、单位 `plugins` 带参写法、`handlers` 字段 |
| `plugins/entries/*.json`（新） | 6 | 第一批词条插件 |
| `aoqi_sim/handlers/`（新） | 7 | 注册表、`HandlerAPI`、雷与极两个试点 |
| `aoqi_sim/inputs.py`、`battle_sim_main.py` | 8 | 自动装配、`sources.unmodeled`、`coverage` 命令 |
| `aoqi_sim/replay.py` | 9 | 重放触发「完整回合结束」；新检查 `extra_action`、`shield` |
| `docs/research/…`、`CLAUDE.md` | 10 | 14 场前后对比、文档 |

**执行者**：Task 1、2、3 互不依赖，派给 Codex 并行做（各自一个工作树）；其余由 Claude 做。

---

### Task 1: 状态系统 `aoqi_sim/status.py`（执行者：Codex）

**Files:**
- Create: `aoqi_sim/status.py`
- Test: `tests/sim/test_status.py`

**Interfaces:**
- Produces:
  - `DURATION_UNITS = ("大回合", "出手", "完整回合", "受击")`，`TAGS = ("正面", "负面", "初级", "高级", "控制", "灵初")`
  - `class StatusError(ValueError)`
  - `Status(name, source, stacks=1, max_stacks=None, charges=None, duration=None, tags=(), params=None)`，属性同名；`duration` 为 `None` 或 `{"unit": DURATION_UNITS 之一, "left": 正整数}`；`tags` 存为 `frozenset`；`params` 存为 dict（默认 `{}`）；`to_dict()` 返回可 JSON 序列化的 dict（tags 排序成列表）。
  - `StatusBook()`：`add(uid, status) -> (outcome, name)`，outcome 为 `"immune"`（name 为命中的免疫状态名）、`"added"`、`"stacked"`；`has(uid, name) -> bool`；`get(uid, name) -> Status 或 None`；`stacks(uid, name) -> int`（无则 0）；`consume(uid, name, n=1) -> bool`（是否因次数用完而移除）；`remove(uid, name) -> Status 或 None`；`tick(uid, unit) -> [到期移除的状态名]`；`names(uid) -> [状态名]`（按添加顺序）；`clear(uid)`。

规则（来自规格 3.2）：
- 免疫：持有者任一状态的 `params["immune_tags"]` 是标签组列表（如 `[["初级", "负面"], ["控制"]]`）；新状态的 `tags` 包含某一组的全部标签时不添加，返回 `("immune", 免疫状态名)`。
- 同名合并：`stacks = old + new`，有上限（新的 `max_stacks`，否则旧的）时截断；`charges`：两者都不是 None 时相加，任一为 None 时结果为 None；`duration`：任一为 None（永久）则 None；同计法取 `left` 较大者；计法不同时取新的；`params`：旧的更新为新的（`dict.update`）。返回 `("stacked", name)`。
- `consume`：`charges` 为 None 时不变并返回 False；否则减 n，≤0 时移除并返回 True。
- `tick(uid, unit)`：该单位所有 `duration["unit"] == unit` 的状态 `left -= 1`，到 0 的移除，返回移除的名字列表（按添加顺序）。
- 构造校验失败抛 `StatusError`：name 非空字符串；stacks、max_stacks、charges 为正整数（后两者可为 None，bool 不算整数）；duration 结构与计法；tags 只能取自 `TAGS`；params 为 dict 或 None。

- [ ] **Step 1: 写失败测试** `tests/sim/test_status.py`

```python
import pytest

from aoqi_sim.status import Status, StatusBook, StatusError


def test_add_and_query():
    book = StatusBook()
    assert book.add("0:1", Status("受伤降低", "词条", params={"value": 0.3})) == ("added", "受伤降低")
    assert book.has("0:1", "受伤降低") and not book.has("0:2", "受伤降低")
    assert book.get("0:1", "受伤降低").params == {"value": 0.3}
    assert book.stacks("0:1", "受伤降低") == 1 and book.stacks("0:1", "无") == 0
    assert book.names("0:1") == ["受伤降低"]


def test_add_same_name_merges():
    book = StatusBook()
    book.add("u", Status("无极灵力", "a", stacks=2, max_stacks=6, charges=1, duration={"unit": "出手", "left": 1}))
    out = book.add("u", Status("无极灵力", "b", stacks=5, charges=2, duration={"unit": "出手", "left": 3},
                               params={"x": 1}))
    assert out == ("stacked", "无极灵力")
    s = book.get("u", "无极灵力")
    assert (s.stacks, s.charges, s.duration, s.params) == (6, 3, {"unit": "出手", "left": 3}, {"x": 1})
    assert book.names("u") == ["无极灵力"]


def test_merge_with_unlimited_and_permanent():
    book = StatusBook()
    book.add("u", Status("x", "a", charges=None, duration=None))
    book.add("u", Status("x", "b", charges=2, duration={"unit": "大回合", "left": 1}))
    s = book.get("u", "x")
    assert s.charges is None and s.duration is None


def test_immunity_by_tag_group():
    book = StatusBook()
    book.add("u", Status("灵初被动", "词条", params={"immune_tags": [["初级", "负面"], ["控制"]]}))
    assert book.add("u", Status("中毒", "a", tags=("初级", "负面"))) == ("immune", "灵初被动")
    assert book.add("u", Status("灵力枷锁", "a", tags=("灵初", "负面", "控制"))) == ("immune", "灵初被动")
    assert book.add("u", Status("诅咒", "a", tags=("高级", "负面"))) == ("added", "诅咒")
    assert not book.has("u", "中毒")


def test_consume_charges():
    book = StatusBook()
    book.add("u", Status("死亡复生", "a", charges=2))
    assert book.consume("u", "死亡复生") is False and book.get("u", "死亡复生").charges == 1
    assert book.consume("u", "死亡复生") is True and not book.has("u", "死亡复生")
    book.add("u", Status("永久", "a"))
    assert book.consume("u", "永久") is False and book.has("u", "永久")
    assert book.consume("u", "不存在") is False


def test_tick_by_unit():
    book = StatusBook()
    book.add("u", Status("a", "s", duration={"unit": "完整回合", "left": 2}))
    book.add("u", Status("b", "s", duration={"unit": "大回合", "left": 1}))
    book.add("u", Status("c", "s", duration={"unit": "完整回合", "left": 1}))
    assert book.tick("u", "完整回合") == ["c"]
    assert book.get("u", "a").duration["left"] == 1 and book.has("u", "b")
    assert book.tick("u", "完整回合") == ["a"]
    assert book.tick("u", "大回合") == ["b"] and book.names("u") == []
    assert book.tick("没有的单位", "出手") == []


def test_remove_and_clear():
    book = StatusBook()
    book.add("u", Status("a", "s"))
    book.add("u", Status("b", "s"))
    assert book.remove("u", "a").name == "a" and book.remove("u", "a") is None
    book.clear("u")
    assert book.names("u") == []


def test_to_dict():
    s = Status("x", "src", tags=("负面", "初级"), duration={"unit": "受击", "left": 1})
    assert s.to_dict() == {"name": "x", "source": "src", "stacks": 1, "max_stacks": None, "charges": None,
                           "duration": {"unit": "受击", "left": 1}, "tags": ["初级", "负面"], "params": {}}


@pytest.mark.parametrize("kwargs", [
    {"name": ""}, {"stacks": 0}, {"stacks": True}, {"max_stacks": 0}, {"charges": 0},
    {"duration": {"unit": "秒", "left": 1}}, {"duration": {"unit": "出手", "left": 0}},
    {"duration": {"unit": "出手"}}, {"tags": ("未知",)}, {"params": []},
])
def test_invalid_status(kwargs):
    args = dict({"name": "x", "source": "s"}, **kwargs)
    with pytest.raises(StatusError):
        Status(**args)
```

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim/test_status.py`，预期 `ModuleNotFoundError: aoqi_sim.status`。

- [ ] **Step 3: 实现** `aoqi_sim/status.py`

```python
"""战斗中的状态：层数、可触发次数、持续时间、分类标签与免疫（叠加规则待验证）。"""
import copy

DURATION_UNITS = ("大回合", "出手", "完整回合", "受击")
TAGS = ("正面", "负面", "初级", "高级", "控制", "灵初")


class StatusError(ValueError):
    pass


def _pos_int(v):
    return isinstance(v, int) and not isinstance(v, bool) and v >= 1


class Status(object):
    def __init__(self, name, source, stacks=1, max_stacks=None, charges=None, duration=None, tags=(),
                 params=None):
        if not (isinstance(name, str) and name):
            raise StatusError("状态名应为非空字符串")
        if not _pos_int(stacks):
            raise StatusError("状态 %s：层数应为正整数" % name)
        for key, v in (("层数上限", max_stacks), ("可触发次数", charges)):
            if v is not None and not _pos_int(v):
                raise StatusError("状态 %s：%s应为正整数或 None" % (name, key))
        if duration is not None:
            ok = (isinstance(duration, dict) and duration.get("unit") in DURATION_UNITS
                  and _pos_int(duration.get("left")))
            if not ok:
                raise StatusError("状态 %s：持续时间应为 {unit: %s, left: 正整数}" % (name, "/".join(DURATION_UNITS)))
            duration = {"unit": duration["unit"], "left": duration["left"]}
        tags = frozenset(tags or ())
        unknown = sorted(tags - set(TAGS))
        if unknown:
            raise StatusError("状态 %s：未知标签 %s" % (name, "、".join(unknown)))
        if params is not None and not isinstance(params, dict):
            raise StatusError("状态 %s：params 应为对象" % name)
        self.name, self.source = name, source
        self.stacks = stacks if max_stacks is None else min(stacks, max_stacks)
        self.max_stacks, self.charges, self.duration = max_stacks, charges, duration
        self.tags, self.params = tags, copy.deepcopy(params or {})

    def to_dict(self):
        return {"name": self.name, "source": self.source, "stacks": self.stacks, "max_stacks": self.max_stacks,
                "charges": self.charges, "duration": copy.deepcopy(self.duration), "tags": sorted(self.tags),
                "params": copy.deepcopy(self.params)}


class StatusBook(object):
    """全部单位的状态表：{uid: [Status]}，同名状态每个单位只有一份。"""

    def __init__(self):
        self._by_unit = {}

    def _list(self, uid):
        return self._by_unit.setdefault(uid, [])

    def get(self, uid, name):
        for s in self._by_unit.get(uid, ()):
            if s.name == name:
                return s
        return None

    def has(self, uid, name):
        return self.get(uid, name) is not None

    def stacks(self, uid, name):
        s = self.get(uid, name)
        return s.stacks if s else 0

    def names(self, uid):
        return [s.name for s in self._by_unit.get(uid, ())]

    def _immune_by(self, uid, status):
        for s in self._by_unit.get(uid, ()):
            for group in s.params.get("immune_tags") or ():
                if group and set(group) <= status.tags:
                    return s.name
        return None

    def add(self, uid, status):
        rule = self._immune_by(uid, status)
        if rule is not None:
            return "immune", rule
        old = self.get(uid, status.name)
        if old is None:
            self._list(uid).append(copy.deepcopy(status))
            return "added", status.name
        cap = status.max_stacks if status.max_stacks is not None else old.max_stacks
        old.max_stacks = cap
        old.stacks = old.stacks + status.stacks if cap is None else min(cap, old.stacks + status.stacks)
        old.charges = None if old.charges is None or status.charges is None else old.charges + status.charges
        if old.duration is None or status.duration is None:
            old.duration = None
        elif old.duration["unit"] == status.duration["unit"]:
            old.duration["left"] = max(old.duration["left"], status.duration["left"])
        else:
            old.duration = dict(status.duration)
        old.params.update(copy.deepcopy(status.params))
        return "stacked", status.name

    def consume(self, uid, name, n=1):
        s = self.get(uid, name)
        if s is None or s.charges is None:
            return False
        s.charges -= n
        if s.charges <= 0:
            self.remove(uid, name)
            return True
        return False

    def remove(self, uid, name):
        s = self.get(uid, name)
        if s is not None:
            self._by_unit[uid].remove(s)
        return s

    def tick(self, uid, unit):
        expired = []
        for s in list(self._by_unit.get(uid, ())):
            if s.duration is None or s.duration["unit"] != unit:
                continue
            s.duration["left"] -= 1
            if s.duration["left"] <= 0:
                self._by_unit[uid].remove(s)
                expired.append(s.name)
        return expired

    def clear(self, uid):
        self._by_unit.pop(uid, None)
```

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q tests/sim/test_status.py`，然后 `python -m pytest -q`。
- [ ] **Step 5: 提交**（Codex 不提交，由 Claude 审查后提交）：`git add aoqi_sim/status.py tests/sim/test_status.py && git commit -m "feat: 状态系统（层数、次数、持续时间、标签免疫）"`

---

### Task 2: 技能描述解析 `aoqi_sim/skills.py`（执行者：Codex）

**Files:**
- Create: `aoqi_sim/skills.py`
- Test: `tests/sim/test_skills.py`

**Interfaces:**
- Produces:
  - `split_clauses(text) -> [str]`：按全角「；」和半角「;」切分；每段去首尾空白，再去掉段首编号 `^\d+\.(?!\d)`（如「2.拥有…」→「拥有…」），再去首尾空白；空段丢弃。
  - `parse_skill(desc) -> {"attack": dict 或 None, "clauses": [str]}`：对 `split_clauses` 的每段，在还没找到攻击骨架时用正则 `攻击(\d+)位精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害` 搜索；命中时 `attack = {"count": int, "phrase": "攻击N位精灵", "multiplier": 倍率/100 的 float（整段说明含「合计」时为 None）, "damage_word": "攻击伤害" 或 "伤害"}`，该段去掉命中部分后，再去掉首尾的空白和「，」「,」，非空则作为子句保留；其余段原样进入 `clauses`。`desc` 为 None 或空串时返回 `{"attack": None, "clauses": []}`。
  - `entry_refs(text) -> [(名称, 参数字符串或 None)]`：正则 `\[([^\]·]+)(?:·([^\]]+))?\]`，按出现顺序，去重（同名同参数只保留第一次）。
  - `parse_param(s) -> float 或 None`：`^(\d+(?:\.\d+)?)(%?)$`；带 % 的除以 100；None 或不匹配返回 None。

- [ ] **Step 1: 写失败测试** `tests/sim/test_skills.py`

```python
from aoqi_sim.skills import entry_refs, parse_param, parse_skill, split_clauses

LEI_ULT = ("出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果： 第1次：获得3点[战意]； "
           "第2次：获得1次[暴击蓄力·100%]； 第3次及以后：获得1次[连击]； 攻击1位精灵，造成666%攻击伤害； "
           "出手后，获得50点气势")
JI_LEGEND = ("1.拥有[灵初被动]； 2.拥有免疫气势降低效果，[受伤降低·30%]； 3.前3个大回合开始时，获得以下效果：己阵完整回合"
             "结束后，存活的灵初元素极获得1层[无极灵力]与自身25%基础生命值上限的灵盾值（持续3个己阵完整回合）")


def test_simple_attack():
    out = parse_skill("攻击1位精灵，造成200%攻击伤害")
    assert out == {"attack": {"count": 1, "phrase": "攻击1位精灵", "multiplier": 2.0, "damage_word": "攻击伤害"},
                   "clauses": []}


def test_attack_without_attack_word_and_trailing_clause():
    out = parse_skill("攻击1位精灵，造成333%伤害； 出手后，令自身获得50点气势")
    assert out["attack"]["multiplier"] == 3.33 and out["attack"]["damage_word"] == "伤害"
    assert out["clauses"] == ["出手后，令自身获得50点气势"]


def test_attack_in_middle_keeps_other_clauses():
    out = parse_skill(LEI_ULT)
    assert out["attack"]["multiplier"] == 6.66
    assert out["clauses"] == ["出手前，若自身有[龙尊权能]，则根据当前大回合释放超杀的次数获得额外效果： 第1次：获得3点[战意]",
                              "第2次：获得1次[暴击蓄力·100%]", "第3次及以后：获得1次[连击]", "出手后，获得50点气势"]


def test_total_damage_has_no_multiplier():
    out = parse_skill("攻击3位精灵，造成合计300%攻击伤害")
    assert out["attack"] is None or out["attack"]["multiplier"] is None
    out = parse_skill("攻击3位精灵，造成300%攻击伤害，伤害合计不超过上限")
    assert out["attack"]["count"] == 3 and out["attack"]["multiplier"] is None


def test_attack_with_suffix_in_same_segment():
    out = parse_skill("攻击1位精灵，造成200%攻击伤害，并令目标获得[灵力枷锁]")
    assert out["clauses"] == ["并令目标获得[灵力枷锁]"]


def test_passive_numbered_clauses():
    out = parse_skill(JI_LEGEND)
    assert out["attack"] is None
    assert out["clauses"][0] == "拥有[灵初被动]"
    assert out["clauses"][1] == "拥有免疫气势降低效果，[受伤降低·30%]"
    assert out["clauses"][2].startswith("前3个大回合开始时")


def test_empty_and_none():
    assert parse_skill(None) == {"attack": None, "clauses": []}
    assert parse_skill("") == {"attack": None, "clauses": []}
    assert split_clauses(" ；；; ") == []


def test_split_keeps_decimal_prefix():
    assert split_clauses("1.5倍伤害") == ["1.5倍伤害"]


def test_entry_refs():
    assert entry_refs(JI_LEGEND) == [("灵初被动", None), ("受伤降低", "30%"), ("无极灵力", None)]
    assert entry_refs("[连击][连击][死亡复生·50%][死亡复生·30%]") == [
        ("连击", None), ("死亡复生", "50%"), ("死亡复生", "30%")]
    assert entry_refs(None) == []


def test_parse_param():
    assert parse_param("30%") == 0.3
    assert parse_param("3000") == 3000.0
    assert parse_param("12.5%") == 0.125
    assert parse_param("x") is None and parse_param(None) is None and parse_param("30％") is None
```

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim/test_skills.py`，预期 `ModuleNotFoundError`。

- [ ] **Step 3: 实现** `aoqi_sim/skills.py`

```python
"""官方技能描述 → 攻击骨架 + 未建模子句（只用于装配与统计，不参与执行）。"""
import re

_ATTACK = re.compile(r"攻击(\d+)位精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害")
_NUMBER = re.compile(r"^\d+\.(?!\d)")
_SPLIT = re.compile(r"[；;]")
_ENTRY = re.compile(r"\[([^\]·]+)(?:·([^\]]+))?\]")
_PARAM = re.compile(r"^(\d+(?:\.\d+)?)(%?)$")


def split_clauses(text):
    out = []
    for seg in _SPLIT.split(text or ""):
        seg = _NUMBER.sub("", seg.strip()).strip()
        if seg:
            out.append(seg)
    return out


def parse_skill(desc):
    text = desc or ""
    attack, clauses = None, []
    for seg in split_clauses(text):
        m = _ATTACK.search(seg) if attack is None else None
        if m is None:
            clauses.append(seg)
            continue
        attack = {"count": int(m.group(1)), "phrase": "攻击%s位精灵" % m.group(1),
                  "multiplier": None if "合计" in text else float(m.group(2)) / 100,
                  "damage_word": "攻击伤害" if m.group(3) else "伤害"}
        rest = (seg[:m.start()] + seg[m.end():]).strip().strip("，,").strip()
        if rest:
            clauses.append(rest)
    return {"attack": attack, "clauses": clauses}


def entry_refs(text):
    out = []
    for m in _ENTRY.finditer(text or ""):
        item = (m.group(1), m.group(2))
        if item not in out:
            out.append(item)
    return out


def parse_param(s):
    m = _PARAM.match(s) if isinstance(s, str) else None
    if m is None:
        return None
    value = float(m.group(1))
    return value / 100 if m.group(2) else value
```

注意：`test_attack_in_middle_keeps_other_clauses` 中 6.66 的浮点值是 `666/100`，与 `6.66` 相等（Python 中 `666/100 == 6.66` 为 True）；3.33 同理。

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q tests/sim/test_skills.py`，然后 `python -m pytest -q`。
- [ ] **Step 5: 提交**（由 Claude 审查后）：`git commit -m "feat: 技能描述解析（攻击骨架、子句、词条引用）"`

---

### Task 3: 队列扩展 `TurnQueue`（执行者：Codex）

**Files:**
- Modify: `aoqi_sim/rules/order.py`（`TurnQueue` 类）
- Test: `tests/sim/test_rules.py`（追加）

**Interfaces:**
- Consumes: 现有 `TurnQueue`（`queues`、`turns`、`last_side`、`first`、`start_round`、`next_side`、`take_turn`、`remove`、`snapshot`、`restore`）。
- Produces:
  - `append(side, uid)`：追加到该方常规队列队尾（大回合末的额外完整回合）。
  - `push_front(side, uid)`：插到该方队首（大回合初的额外完整回合）。
  - `grant_now(side, uid)`：登记一个「立即开始」的额外完整回合（通灵、敕令），存在 `self.immediate`（`[(side, uid)]`，先进先出）。
  - `next_side()`：`immediate` 非空时返回 `immediate[0][0]`；否则同原逻辑。
  - `take_turn()`：`immediate` 非空时弹出第一项，该方 `turns` 加 1、`last_side` 设为该方、`self.extra = True`，返回 `(side, uid)`；否则同原逻辑并设 `self.extra = False`；没有回合时 `extra = False` 并返回 `(None, None)`。
  - `start_round` 清空 `immediate`；`remove(uid)` 同时移除 `immediate` 中该单位的项；`restore` 不动 `immediate`。
  - `__init__` 增加 `self.immediate = []`、`self.extra = False`。

- [ ] **Step 1: 写失败测试**（追加到 `tests/sim/test_rules.py` 末尾）

```python
class _QU(object):
    def __init__(self, uid, team, slot):
        self.uid, self.team, self.slot, self.speed = uid, team, slot, 0


def _queue_with(a, b, first=0):
    from aoqi_sim.rules.order import TurnQueue
    q = TurnQueue()
    units = [_QU(u, 0, i) for i, u in enumerate(a)] + [_QU(u, 1, i) for i, u in enumerate(b)]
    q.start_round(units, "slot", first)
    return q


def test_queue_append_and_push_front():
    q = _queue_with(["a1", "a2"], ["b1"])
    q.append(1, "b1")
    q.push_front(0, "a2")
    assert q.snapshot() == {0: ["a2", "a1", "a2"], 1: ["b1", "b1"]}


def test_queue_grant_now_takes_priority_and_marks_extra():
    q = _queue_with(["a1", "a2"], ["b1", "b2"])
    assert q.take_turn() == (0, "a1") and q.extra is False
    q.grant_now(0, "a1")
    assert q.next_side() == 0
    assert q.take_turn() == (0, "a1") and q.extra is True and q.turns[0] == 2
    assert q.take_turn() == (1, "b1") and q.extra is False


def test_queue_immediate_cleared_by_start_round_and_remove():
    q = _queue_with(["a1"], ["b1"])
    q.grant_now(1, "b1")
    q.remove("b1")
    assert q.immediate == []
    q.grant_now(0, "a1")
    q.start_round([_QU("a1", 0, 0), _QU("b1", 1, 0)], "slot", 0)
    assert q.immediate == []


def test_queue_restore_keeps_immediate():
    q = _queue_with(["a1"], ["b1"])
    q.grant_now(0, "a1")
    q.restore({0: [], 1: ["b1"]}, 1)
    assert q.immediate == [(0, "a1")]


def test_queue_empty_take_turn_resets_extra():
    q = _queue_with([], [])
    q.extra = True
    assert q.take_turn() == (None, None) and q.extra is False
```

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim/test_rules.py -k queue_`，预期 `AttributeError`。

- [ ] **Step 3: 实现**（替换 `TurnQueue` 类中对应部分）

```python
    def __init__(self):
        self.queues = {0: [], 1: []}
        self.turns = {0: 0, 1: 0}
        self.last_side = None
        self.first = 0
        self.immediate = []      # 立即开始的额外完整回合 [(阵营, uid)]，先进先出
        self.extra = False       # 最近一次 take_turn 是否为额外完整回合

    def start_round(self, units, rule, first):
        """大回合开始：每方按 rule 建队；first 为先手方。"""
        self.queues = {t: side_order([u for u in units if u.team == t], rule) for t in (0, 1)}
        self.first, self.last_side = first, None
        self.immediate = []

    def append(self, side, uid):
        """大回合末的额外完整回合：追加到该方队尾。"""
        self.queues[side].append(uid)

    def push_front(self, side, uid):
        """大回合初的额外完整回合：插到该方队首。"""
        self.queues[side].insert(0, uid)

    def grant_now(self, side, uid):
        """立即开始的额外完整回合（通灵、敕令）：优先于常规队列。"""
        self.immediate.append((side, uid))

    def next_side(self):
        """下一个回合属于哪一方：有立即回合时先给它；否则先手方开始轮流，一方队列空时另一方继续；都空返回 None。"""
        if self.immediate:
            return self.immediate[0][0]
        if self.last_side is None:
            order = (self.first, 1 - self.first)
        else:
            order = (1 - self.last_side, self.last_side)
        for side in order:
            if self.queues[side]:
                return side
        return None

    def take_turn(self):
        """开始下一个回合：该方回合序号加 1。返回 (阵营, uid)，没有回合时返回 (None, None)。"""
        if self.immediate:
            side, uid = self.immediate.pop(0)
            self.turns[side] += 1
            self.last_side, self.extra = side, True
            return side, uid
        self.extra = False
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
        self.immediate = [x for x in self.immediate if x[1] != uid]
```

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q tests/sim/test_rules.py`，然后 `python -m pytest -q`。
- [ ] **Step 5: 提交**（由 Claude 审查后）：`git commit -m "feat: 行动队列支持队尾/队首插入与立即额外回合"`

---

### Task 4: 引擎状态能力（执行者：Claude）

**Files:**
- Modify: `aoqi_sim/engine.py`、`aoqi_sim/plugins.py`（`TIMINGS` 加「受击后」）
- Test: `tests/sim/test_engine.py`（追加）

**Interfaces:**
- Consumes: Task 1 `Status`、`StatusBook`。
- Produces（`Engine` 方法）：
  - `self.statuses: StatusBook`；`add_status(uid, status, source) -> outcome`（发「状态」事件 `{unit, name, outcome, source}`）；`consume_status(uid, name, source, n=1)`；`remove_status(uid, name, source)`
  - `counter(uid, name) -> int`；`add_counter(uid, name, delta, source, cap=None)`（发「计数」事件）
  - `add_shield(uid, value, source)`、`heal(uid, value, source)`、`destroy(actor_uid, target_uid, value, source)`
  - `base_hp(uid)`：面板生命，没有面板时用 `max_hp`
  - `end_turn(side)`：触发「完整回合结束」(`event_team=side`)，再对该方单位 `tick("完整回合")`，再把 `self.combo_used[side]` 清零（Task 5 用）
  - `self.current_kind`：当前出手的技能类别（`normal`/`ultimate`/`other`），出手结束后保持为最后一次的值
  - `begin_round` 顺序改为：建队 → 灵初被动回满气势（第 1 大回合除外）→ 触发「大回合开始」；内置计数「本大回合超杀次数」在建队前清零
  - 状态到期：`execute` 末尾对出手者 `tick("出手")`；`strike` 扣血后对目标 `tick("受击")`；`end_round` 触发钩子后对全体 `tick("大回合")`
  - 「免疫」状态：直接伤害预测值为 0；「免疫气势降低」状态：`change_vigour` 的负值被忽略并发「免疫」事件
  - 「固伤提升」状态：`params["value"]`；`strike` 的预测值加 `倍率 × value`
  - 「死亡复生」状态：`params["hp_rate"]`、可选 `params["base_hp"]`（来源精灵基础生命）；死亡结算时消耗 1 次，生命设为 `floor(base × rate)`（不超过上限），不出队、不触发「击杀」「首次死亡」，发「复生」事件

- [ ] **Step 1: 写失败测试**（追加到 `tests/sim/test_engine.py`）

```python
from aoqi_sim.status import Status


def _eng(units, **scene):
    return Engine(make_input(units, **scene), {})


def test_status_events_and_immunity():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_status("0:1", Status("灵初被动", "t", params={"immune_tags": [["控制"]]}), "测试")
    assert eng.add_status("0:1", Status("灵力枷锁", "t", tags=("控制",)), "测试") == "immune"
    ev = [e for e in eng.log if e["type"] == "状态"]
    assert [(e["name"], e["outcome"]) for e in ev] == [("灵初被动", "added"), ("灵力枷锁", "immune")]


def test_counter_with_cap():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_counter("0:1", "战意", 4, "t", cap=6)
    eng.add_counter("0:1", "战意", 4, "t", cap=6)
    assert eng.counter("0:1", "战意") == 6 and eng.counter("0:2", "战意") == 0


def test_shield_heal_destroy():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_shield("1:2", 300, "t")
    eng.destroy("0:1", "1:2", 500, "t")
    t = eng.units["1:2"]
    assert (t.shield, t.hp) == (0, 800)
    eng.heal("1:2", 1000, "t")
    assert t.hp == 1000
    hit = [e for e in eng.log if e["type"] == "伤害"][-1]
    assert hit["damage_type"] == "毁灭" and hit["predicted"] == 500


def test_revive_keeps_queue_and_skips_kill_hooks():
    killed = load_plugin({"id": "k", "name": "k", "status": "待验证", "triggers": [
        {"when": "击杀", "target": "行动者", "do": [{"effect": "改气势", "value": 7}]}]})
    me, foe = make_unit(0, 1, 0, plugins=["k"]), make_unit(1, 2, 0, hp=100)
    eng = Engine(make_input([me, foe]), {"k": killed})
    eng.begin()
    eng.begin_round(1)
    eng.add_status("1:2", Status("死亡复生", "t", charges=1, params={"hp_rate": 0.5}), "t")
    eng.strike("0:1", "1:2", 1.0, "t")
    t = eng.units["1:2"]
    assert t.alive and t.hp == 50 and "1:2" in eng.queue.queues[1]
    assert eng.units["0:1"].vigour == 50          # 击杀钩子没有触发
    assert not eng.statuses.has("1:2", "死亡复生")
    assert [e["unit"] for e in eng.log if e["type"] == "复生"] == ["1:2"]


def test_immune_and_fixed_damage():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=10 ** 6)])
    eng.add_status("0:1", Status("固伤提升", "t", params={"value": 100}), "t")
    assert eng.strike("0:1", "1:2", 2.0, "t") == 1000 + 200
    eng.add_status("1:2", Status("免疫", "t", duration={"unit": "受击", "left": 1}), "t")
    assert eng.strike("0:1", "1:2", 2.0, "t") == 0
    assert not eng.statuses.has("1:2", "免疫")          # 受击一次后到期


def test_vigour_down_immunity():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_status("0:1", Status("免疫气势降低", "t"), "t")
    eng.change_vigour("0:1", -30, "t")
    eng.change_vigour("0:1", 20, "t")
    assert eng.units["0:1"].vigour == 70


def test_status_ticks_by_action_turn_round():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0, hp=100000)], max_rounds=1)
    for unit in ("出手", "完整回合", "大回合"):
        eng.add_status("0:1", Status("持续" + unit, "t", duration={"unit": unit, "left": 1}), "t")
    eng.begin()
    eng.begin_round(1)
    u = eng.units["0:1"]
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    assert eng.statuses.names("0:1") == ["持续完整回合", "持续大回合"]
    eng.end_turn(0)
    assert eng.statuses.names("0:1") == ["持续大回合"]
    eng.end_round()
    assert eng.statuses.names("0:1") == []


def test_lingchu_passive_refills_vigour_from_round_two():
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    eng.add_status("0:1", Status("灵初被动", "t"), "t")
    eng.begin()
    eng.begin_round(1)
    assert eng.units["0:1"].vigour == 50
    eng.begin_round(2)
    assert eng.units["0:1"].vigour == 100


def test_round_start_hook_sees_built_queue():
    seen = []
    eng = _eng([make_unit(0, 1, 0), make_unit(1, 2, 0)])
    orig = eng.fire

    def spy(timing, **kw):
        if timing == "大回合开始":
            seen.append(eng.queue.snapshot())
        return orig(timing, **kw)
    eng.fire = spy
    eng.begin_round(1)
    assert seen == [{0: ["0:1"], 1: ["1:2"]}]
```

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim/test_engine.py`，预期新增测试 `AttributeError`。

- [ ] **Step 3: 实现**。`engine.py` 顶部加 `from .status import Status, StatusBook`；`plugins.py` 的 `TIMINGS` 在「受击」后加「受击后」。`Engine.__init__` 末尾加：

```python
        self.statuses = StatusBook()
        self.unit_counters = defaultdict(int)     # (uid, 名称) → 计数：战意、龙魂等
        self.current_kind = None
        self.combo_used = {0: 0, 1: 0}            # 本完整回合已用连携次数（Task 5）
```

`begin_round` 改为：

```python
    def begin_round(self, n):
        """大回合开始：按存活单位建队，灵初被动回满气势，再触发钩子（钩子可以改队列）。返回先手方。"""
        self.round = n
        self._emit({"type": "大回合开始"})
        for u in self.units.values():
            self.unit_counters[(u.uid, "本大回合超杀次数")] = 0
        speed = {t: sum(u.speed or 0 for u in self.units.values()
                        if u.team == t and u.alive and u.spec["relation"] is None) for t in (0, 1)}
        first = first_side(speed, self.rules["first"], self.input["scene"]["challenger"])
        self.queue.start_round(queue_members(self.units.values()), self.rules["order"], first)
        if n > 1:
            for u in sorted(self.units.values(), key=lambda x: (x.team, x.slot, x.uid)):
                if u.alive and self.statuses.has(u.uid, "灵初被动") and u.vigour < self.rules["ult_threshold"]:
                    self.change_vigour(u.uid, self.rules["ult_threshold"] - u.vigour, "灵初被动")
        self.fire("大回合开始")
        return first

    def end_round(self):
        self._emit({"type": "大回合结束"})
        self.fire("大回合结束")
        for uid in sorted(self.units):
            self._tick(uid, "大回合")

    def end_turn(self, side):
        """一方的一个完整回合结束：钩子 → 该方状态按「完整回合」递减 → 连携计数清零。"""
        self.fire("完整回合结束", event_team=side)
        for u in sorted(self.units.values(), key=lambda x: (x.slot, x.uid)):
            if u.team == side:
                self._tick(u.uid, "完整回合")
        self.combo_used[side] = 0

    def _tick(self, uid, unit):
        for name in self.statuses.tick(uid, unit):
            self._emit({"type": "状态结束", "unit": uid, "name": name})
```

`_play_round` 中 `self.fire("完整回合结束", event_team=side)` 改为 `self.end_turn(side)`。`execute` 在发「出手」事件前设 `self.current_kind = kind`，若 `kind == "ultimate"` 则 `self.unit_counters[(u.uid, "本大回合超杀次数")] += 1`；在 `return predicted` 的三个出口中，只有执行到末尾（气势结算后，以及 `kind` 非 normal/ultimate 的出口）时调用 `self._tick(u.uid, "出手")`——写成：

```python
        target = self.units[targets[0]] if targets else None
        self.fire("出手后", actor=u, target=target)
        if u.alive and kind in ("normal", "ultimate"):
            before = u.vigour
            u.vigour = vigour_after(u.vigour, kind, self.rules)
            self._emit({"type": "气势", "unit": u.uid, "before": before, "after": u.vigour, "source": "出手"})
        if u.alive:
            self._tick(u.uid, "出手")
        return predicted
```

`strike` 拆出 `_apply_damage`：

```python
    def strike(self, actor_uid, target_uid, multiplier, source, judgment=None, applied_value=None):
        """一段直接伤害，返回引擎算出的伤害（算不出时为 None）。applied_value 不为 None 时按它扣血（重放用）。"""
        a, t = self.units[actor_uid], self.units[target_uid]
        if not t.alive:
            return None
        if multiplier is None:
            value, notes, kind, j = None, [], None, None
        else:
            value, notes, kind, j = self._predict(a, t, multiplier, source, judgment)
            if value is not None:
                fixed = self.statuses.get(actor_uid, "固伤提升")
                if fixed is not None:
                    value += multiplier * fixed.params.get("value", 0)
                    notes = list(notes) + ["固伤提升 %s" % (multiplier * fixed.params.get("value", 0))]
                if self.statuses.has(target_uid, "免疫"):
                    value, notes = 0, list(notes) + ["免疫攻击伤害"]
        if value is None and applied_value is None:
            return None
        if j is None:
            j = dict(judgment or {"critical": False, "block": False}, injected=judgment is not None)
        self.fire("受击", actor=a, target=t)
        if not t.alive:
            return value
        dealt = value if applied_value is None else applied_value
        self._apply_damage(a, t, dealt, source, {"predicted": value, "critical": j["critical"], "block": j["block"],
                                                 "injected": j["injected"], "kind": kind, "notes": notes,
                                                 "damage_type": "直接"})
        self._tick(target_uid, "受击")
        self.fire("受击后", actor=a, target=t)
        self._check_end()
        return value

    def destroy(self, actor_uid, target_uid, value, source):
        """毁灭伤害：不经过伤害公式与增减伤，先扣灵盾再扣生命（待验证）。"""
        a, t = self.units[actor_uid], self.units[target_uid]
        if not t.alive:
            return
        self._apply_damage(a, t, value, source, {"predicted": value, "critical": False, "block": False,
                                                 "injected": False, "kind": None, "notes": [],
                                                 "damage_type": "毁灭"})
        self._check_end()

    def _apply_damage(self, a, t, dealt, source, info):
        absorbed = min(t.shield, dealt)
        t.shield -= absorbed
        t.hp = max(0, t.hp - (dealt - absorbed))
        self._emit(dict(info, type="伤害", actor=a.uid, target=t.uid, source=source, value=dealt,
                        shield_damage=absorbed, hp_damage=dealt - absorbed, hp_after=t.hp))
        if t.hp > 0 or not t.alive:
            return
        revive = self.statuses.get(t.uid, "死亡复生")
        if revive is not None:
            base = revive.params.get("base_hp") or self.base_hp(t.uid)
            t.hp = min(t.max_hp, math.floor(base * revive.params.get("hp_rate", 0)))
            self.statuses.consume(t.uid, "死亡复生")
            if t.hp > 0:
                self._emit({"type": "复生", "unit": t.uid, "hp": t.hp, "source": revive.source})
                return
        t.alive = False
        self.queue.remove(t.uid)
        self._emit({"type": "死亡", "unit": t.uid, "by": a.uid})
        self.fire("击杀", actor=a, target=t)
        if not t.died_once:
            t.died_once = True
            self.fire("首次死亡", actor=a, target=t)
```

注意：原测试断言「伤害」事件字段，新增的 `damage_type` 不影响已有断言（它们按字段取值）。若某个已有测试用 `==` 比较整条伤害事件，补上 `damage_type="直接"`。

其余新方法：

```python
    def base_hp(self, uid):
        u = self.units[uid]
        return u.panel.get("生命") or u.max_hp

    def add_status(self, uid, status, source):
        outcome, name = self.statuses.add(uid, status)
        self._emit({"type": "状态", "unit": uid, "name": status.name, "outcome": outcome, "by": name,
                    "source": source})
        return outcome

    def consume_status(self, uid, name, source, n=1):
        if self.statuses.consume(uid, name, n):
            self._emit({"type": "状态结束", "unit": uid, "name": name, "source": source})

    def remove_status(self, uid, name, source):
        if self.statuses.remove(uid, name) is not None:
            self._emit({"type": "状态结束", "unit": uid, "name": name, "source": source})

    def counter(self, uid, name):
        return self.unit_counters[(uid, name)]

    def add_counter(self, uid, name, delta, source, cap=None):
        before = self.unit_counters[(uid, name)]
        value = max(0, before + delta)
        if cap is not None:
            value = min(value, cap)
        self.unit_counters[(uid, name)] = value
        self._emit({"type": "计数", "unit": uid, "name": name, "before": before, "after": value, "source": source})

    def add_shield(self, uid, value, source):
        u = self.units[uid]
        if not u.alive or value <= 0:
            return
        u.shield += value
        self._emit({"type": "灵盾", "unit": uid, "value": value, "after": u.shield, "source": source})

    def heal(self, uid, value, source):
        u = self.units[uid]
        if not u.alive or value <= 0:
            return
        before = u.hp
        u.hp = min(u.max_hp, u.hp + value)
        self._emit({"type": "回血", "unit": uid, "before": before, "after": u.hp, "source": source})
```

`change_vigour` 开头加：

```python
        if delta < 0 and self.statuses.has(uid, "免疫气势降低"):
            self._emit({"type": "免疫", "unit": uid, "what": "气势降低", "source": source})
            return
```

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q`（全部）。
- [ ] **Step 5: 提交**：`git add aoqi_sim/engine.py aoqi_sim/plugins.py tests/sim/test_engine.py && git commit -m "feat: 引擎状态、计数器、灵盾、回血、复生、毁灭伤害与固伤"`

---

### Task 5: 额外出手与额外完整回合（执行者：Claude）

**Files:**
- Modify: `aoqi_sim/engine.py`、`aoqi_sim/rules/__init__.py`
- Test: `tests/sim/test_engine.py`、`tests/sim/test_rules.py`（追加）

**Interfaces:**
- Consumes: Task 3 `TurnQueue.append/push_front/grant_now/extra`；Task 4 状态与 `end_turn`。
- Produces:
  - `grant_extra_action(uid, kind, source)`，kind ∈ `连击`、`二段连击`、`连携`
  - `peek_extra() -> (uid, kind) 或 (None, None)`；`take_extra()` 同上并弹出；`clear_extra()`
  - `grant_extra_turn(team, uid, when, source)`，when ∈ `大回合初`、`完整回合后`、`大回合末`
  - `execute(..., extra=None)`：「出手」事件新增 `extra` 字段
  - 规则项 `combo_trigger`：`self`（默认，持有者自己出手后触发，社区说明）/ `ally`（任一己方精灵出手后触发，官方词条字面）
  - `RULE_STATUS` 新增：`连携上限`、`连携触发`、`额外回合时机`、`状态叠加`、`毁灭伤害`、`死亡复生`

规则：
- 连击：当前出手本身是连击类额外出手（`self.acting_extra in ("连击", "二段连击")`）时忽略，发「效果」事件 `note="连续出手时连击无法叠加"`；该单位已有待执行的连击时也忽略；否则追加 1 次（二段连击追加 2 次）到 `pending_extra` 前部（排在已有连携之前）。
- 连携：给单位加「连携储备」状态（`charges=1`，可叠加）。每次出手结束（`execute` 末尾）后检查触发者：`combo_trigger == "self"` 时只检查出手者自己；`ally` 时检查出手者所在方全部存活单位（按格子编号）。持有储备且该方 `combo_used < 4` 的单位消耗 1 次储备，`combo_used += 1`，追加 `(uid, "连携")` 到 `pending_extra` 末尾。连携出手本身也算出手，`self` 模式下它出手后可以再次触发自己的储备。
- `_play_round` 中每次 `_act` 后排空 `pending_extra`：依次取出，单位存活时 `_act(u, extra=kind)`。`from_queue` 取 `not self.queue.extra`。
- `grant_extra_turn`：`大回合初` → `queue.push_front`；`完整回合后` → `queue.grant_now`；`大回合末` → `queue.append`。

- [ ] **Step 1: 写失败测试**（追加到 `tests/sim/test_engine.py`）

```python
def _granting(kind, when="出手后"):
    return load_plugin({"id": "g", "name": "g", "status": "待验证", "triggers": [
        {"when": when, "if": {"actor.is_owner": True}, "target": "自身", "do": [{"effect": "额外出手", "kind": kind}],
         "limit": {"per_battle": 1}}]})


def test_combo_extra_action_runs_after_actor():
    me = make_unit(0, 1, 0, plugins=["g"])
    eng = Engine(make_input([me, make_unit(1, 2, 0, hp=100000)], max_rounds=1), {"g": _granting("连击")})
    acts = [e for e in eng.run()["log"] if e["type"] == "出手"]
    assert [(a["actor"], a["extra"], a["from_queue"]) for a in acts] == [
        ("0:1", None, True), ("0:1", "连击", False), ("1:2", None, True)]


def test_combo_does_not_chain():
    always = load_plugin({"id": "g", "name": "g", "status": "待验证", "triggers": [
        {"when": "出手后", "if": {"actor.is_owner": True}, "target": "自身",
         "do": [{"effect": "额外出手", "kind": "二段连击"}]}]})
    me = make_unit(0, 1, 0, plugins=["g"])
    eng = Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 7)], max_rounds=1), {"g": always})
    acts = [e for e in eng.run()["log"] if e["type"] == "出手" and e["actor"] == "0:1"]
    assert [a["extra"] for a in acts] == [None, "二段连击", "二段连击"]


def test_combo_link_cap_four_per_turn():
    eng = _eng([make_unit(0, i, i) for i in range(1, 7)] + [make_unit(1, 9, 0, hp=10 ** 7)],
               rules={"combo_trigger": "ally"})
    eng.begin()
    eng.begin_round(1)
    for i in range(1, 7):
        eng.grant_extra_action("0:%d" % i, "连携", "t")
    u = eng.units["0:1"]
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    order = []
    while eng.peek_extra()[0] is not None:
        order.append(eng.take_extra())
    assert order == [("0:1", "连携"), ("0:2", "连携"), ("0:3", "连携"), ("0:4", "连携")]
    eng.end_turn(0)
    assert eng.combo_used[0] == 0


def test_combo_link_self_trigger_waits_for_owner():
    eng = _eng([make_unit(0, 1, 0), make_unit(0, 2, 1), make_unit(1, 9, 0, hp=10 ** 7)])
    eng.begin()
    eng.begin_round(1)
    eng.grant_extra_action("0:2", "连携", "t")
    u = eng.units["0:1"]
    eng.execute(u, "normal", u.spec["skills"]["normal"])
    assert eng.peek_extra() == (None, None)
    v = eng.units["0:2"]
    eng.execute(v, "normal", v.spec["skills"]["normal"])
    assert eng.peek_extra() == ("0:2", "连携")


def test_extra_turn_timings():
    eng = _eng([make_unit(0, 1, 0), make_unit(0, 2, 1), make_unit(1, 9, 0)])
    eng.begin()
    eng.begin_round(1)
    eng.grant_extra_turn(1, "1:9", "大回合末", "t")
    eng.grant_extra_turn(0, "0:2", "大回合初", "t")
    assert eng.queue.snapshot() == {0: ["0:2", "0:1", "0:2"], 1: ["1:9", "1:9"]}
    eng.grant_extra_turn(1, "1:9", "完整回合后", "t")
    assert eng.queue.take_turn() == (1, "1:9") and eng.queue.extra is True


def test_extra_turn_from_queue_flag_in_run():
    g = load_plugin({"id": "g", "name": "g", "status": "待验证", "triggers": [
        {"when": "大回合开始", "target": "自身", "do": [{"effect": "额外回合", "when": "大回合末"}]}]})
    me = make_unit(0, 1, 0, plugins=["g"])
    acts = [e for e in Engine(make_input([me, make_unit(1, 2, 0, hp=10 ** 7)], max_rounds=1), {"g": g}).run()["log"]
            if e["type"] == "出手"]
    assert [a["actor"] for a in acts] == ["0:1", "1:2", "0:1"]
```

追加到 `tests/sim/test_rules.py`：

```python
def test_combo_trigger_rule_choices():
    from aoqi_sim.rules import merge_rules
    assert merge_rules({})["combo_trigger"] == "self"
    assert merge_rules({"combo_trigger": "ally"})["combo_trigger"] == "ally"
    with pytest.raises(InputError):
        merge_rules({"combo_trigger": "x"})
```

（若 `test_rules.py` 尚未导入 `pytest`、`InputError`，在文件头补 `import pytest` 与 `from aoqi_sim.model import InputError`。）

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim/test_engine.py tests/sim/test_rules.py`。

- [ ] **Step 3: 实现**。`rules/__init__.py`：`DEFAULT_RULES` 加 `"combo_trigger": "self",  # 连携储备的触发：self 持有者自己出手后 / ally 己方任一精灵出手后（待验证）`；`_CHOICES` 加 `"combo_trigger": ("self", "ally")`；`RULE_STATUS` 加：

```python
    "连携上限": "社区说明（每个完整回合全阵最多 4 次，与官方词条一致），待验证",
    "连携触发": "待验证（社区：持有者自己出手后；官方词条字面：己阵精灵出手后），由 combo_trigger 选择",
    "额外回合时机": "部分验证（雷的大回合末额外回合追加在队尾；大回合初、完整回合后待验证）",
    "状态叠加": "待验证（同名合并：叠层、次数相加、持续时间取长）",
    "毁灭伤害": "待验证（不受增减伤，先扣灵盾）",
    "死亡复生": "待验证（不出队、不触发击杀）",
```

`engine.py`：`__init__` 加 `self.pending_extra = []`、`self.acting_extra = None`。新方法：

```python
    def grant_extra_action(self, uid, kind, source):
        if kind in ("连击", "二段连击"):
            pending = [k for x, k in self.pending_extra if x == uid and k in ("连击", "二段连击")]
            if self.acting_extra in ("连击", "二段连击") or pending:
                self._emit({"type": "效果", "effect": "额外出手", "unit": uid, "kind": kind,
                            "note": "连续出手时连击无法叠加", "source": source})
                return
            n = 2 if kind == "二段连击" else 1
            head = [(uid, kind)] * n
            self.pending_extra = head + self.pending_extra
            self._emit({"type": "效果", "effect": "额外出手", "unit": uid, "kind": kind, "source": source})
        elif kind == "连携":
            self.add_status(uid, Status("连携储备", source, charges=1), source)
        else:
            self.unsupported("未知的额外出手类型 %s" % kind, source)

    def _trigger_links(self, actor):
        if self.rules["combo_trigger"] == "self":
            holders = [actor]
        else:
            holders = sorted((u for u in self.units.values() if u.team == actor.team), key=lambda u: (u.slot, u.uid))
        for u in holders:
            if not u.alive or not self.statuses.has(u.uid, "连携储备"):
                continue
            if self.combo_used[u.team] >= 4:
                self._emit({"type": "效果", "effect": "额外出手", "unit": u.uid, "kind": "连携",
                            "note": "本完整回合连携已达 4 次", "source": "连携储备"})
                break
            self.consume_status(u.uid, "连携储备", "连携")
            self.combo_used[u.team] += 1
            self.pending_extra.append((u.uid, "连携"))

    def peek_extra(self):
        return self.pending_extra[0] if self.pending_extra else (None, None)

    def take_extra(self):
        return self.pending_extra.pop(0) if self.pending_extra else (None, None)

    def clear_extra(self):
        self.pending_extra = []

    def grant_extra_turn(self, team, uid, when, source):
        if when == "大回合初":
            self.queue.push_front(team, uid)
        elif when == "完整回合后":
            self.queue.grant_now(team, uid)
        elif when == "大回合末":
            self.queue.append(team, uid)
        else:
            self.unsupported("未知的额外回合时机 %s" % when, source)
            return
        self._emit({"type": "效果", "effect": "额外回合", "unit": uid, "team": team, "when": when, "source": source})
```

`execute` 签名加 `extra=None`；「出手」事件加 `"extra": extra`；进入时 `prev, self.acting_extra = self.acting_extra, extra`，函数用 `try/finally` 在退出时恢复 `self.acting_extra = prev`；在末尾 `self._tick(u.uid, "出手")` 之后、`return` 之前加 `if u.alive: self._trigger_links(u)`。`_act(self, u, from_queue=False, extra=None)` 透传 `extra`。`_play_round` 改为：

```python
    def _play_round(self, n):
        self.begin_round(n)
        while True:
            side, uid = self.queue.take_turn()
            if side is None:
                break
            self.turn = self.queue.turns[side]
            u = self.units[uid]
            if u.alive:
                self._act(u, from_queue=not self.queue.extra)
                self._drain_extra()
            self.end_turn(side)
        self.end_round()
        self._check_end()

    def _drain_extra(self):
        while self.pending_extra:
            uid, kind = self.take_extra()
            u = self.units[uid]
            if u.alive:
                self._act(u, extra=kind)
```

`effects.py` 的「额外出手」「额外回合」在 Task 6 实现；本任务的两个插件测试依赖 Task 6，先标 `@pytest.mark.skip(reason="依赖 Task 6 积木")`，Task 6 结束时去掉。

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q`。
- [ ] **Step 5: 提交**：`git commit -am "feat: 连击、连携与三种时机的额外完整回合"`

---

### Task 6: 积木、插件参数与词条库（执行者：Claude）

**Files:**
- Modify: `aoqi_sim/effects.py`、`aoqi_sim/plugins.py`、`aoqi_sim/model.py`、`aoqi_sim/engine.py`（`_bind`、`fire`）
- Create: `plugins/entries/灵初被动.json`、`受伤降低.json`、`伤害提升.json`、`免疫.json`、`免疫气势降低.json`
- Test: `tests/sim/test_plugins.py`（追加，若无则新建）、`tests/sim/test_entries.py`（新）、`tests/sim/test_model.py`（追加）

**Interfaces:**
- Produces:
  - 新积木：`加状态 {name, stacks?, max_stacks?, charges?, duration?, tags?, params?}`、`移除状态 {name}`、`加灵盾 {value? | base_hp_rate?}`、`回血 {value? | base_hp_rate?}`、`额外出手 {kind}`、`额外回合 {when}`、`改计数 {name, value, cap?}`；前六个需要 target（`额外回合` 对每个目标以其阵营和 uid 调用）。`PLANNED` 剩 `毁灭伤害`、`固定伤害`、`变身`。
  - 数值字段可写 `"$参数名"`；`加状态` 的 `duration.left`、`params` 内的值也可以引用参数（递归替换）。
  - 插件可选字段 `params: {名称: 默认值}`（默认值为 null 表示必填）。
  - 单位 `plugins` 每项为字符串或 `{"id": str, "params": dict}`；单位新字段 `handlers: [str]`，每项形如 `handler:7433`。
  - `Engine._bind` 返回 `(plugin, team, owner_uid, params)`；`fire` 的 ctx 带 `params`。
  - 词条插件 ID：`词条:<名称>`。

- [ ] **Step 1: 写失败测试**

`tests/sim/test_entries.py`：

```python
import os

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.model import InputError
from aoqi_sim.plugins import load_dir
from tests.sim.simbuild import make_input, make_unit

ENTRIES = os.path.join(os.path.dirname(__file__), "..", "..", "plugins", "entries")


def test_entry_library_loads_with_prefixed_ids():
    lib = load_dir(ENTRIES)
    assert set(lib) >= {"词条:灵初被动", "词条:受伤降低", "词条:伤害提升", "词条:免疫", "词条:免疫气势降低"}
    assert all(p["status"] == "文档确认" for p in lib.values())


def test_damage_taken_down_param():
    lib = load_dir(ENTRIES)
    foe = make_unit(1, 2, 0, plugins=[{"id": "词条:受伤降低", "params": {"value": 0.3}}])
    eng = Engine(make_input([make_unit(0, 1, 0), foe]), lib)
    eng.begin()
    assert eng.strike("0:1", "1:2", 1.0, "t") == pytest.approx(0.7 * 500)


def test_missing_required_param():
    lib = load_dir(ENTRIES)
    foe = make_unit(1, 2, 0, plugins=["词条:受伤降低"])
    with pytest.raises(InputError, match="缺少参数 value"):
        Engine(make_input([make_unit(0, 1, 0), foe]), lib)


def test_lingchu_passive_status():
    lib = load_dir(ENTRIES)
    me = make_unit(0, 1, 0, plugins=["词条:灵初被动", "词条:免疫气势降低"])
    eng = Engine(make_input([me, make_unit(1, 2, 0)]), lib)
    eng.begin()
    assert eng.statuses.has("0:1", "灵初被动") and eng.statuses.has("0:1", "免疫气势降低")


def test_immune_entry_with_hits():
    lib = load_dir(ENTRIES)
    foe = make_unit(1, 2, 0, plugins=[{"id": "词条:免疫", "params": {"hits": 1}}])
    eng = Engine(make_input([make_unit(0, 1, 0), foe]), lib)
    eng.begin()
    assert eng.strike("0:1", "1:2", 1.0, "t") == 0
    assert eng.strike("0:1", "1:2", 1.0, "t") == 500
```

追加到插件测试（`tests/sim/test_plugins.py`）：

```python
def test_effect_param_reference_and_new_effects():
    p = load_plugin({"id": "x", "name": "x", "status": "待验证", "params": {"v": 0.1, "n": None}, "triggers": [
        {"when": "开战", "target": "自身", "do": [
            {"effect": "受伤减少", "value": "$v"},
            {"effect": "加状态", "name": "s", "duration": {"unit": "出手", "left": "$n"}},
            {"effect": "加灵盾", "base_hp_rate": 0.5},
            {"effect": "改计数", "name": "战意", "value": 2, "cap": 6}]}]})
    assert p["params"] == {"v": 0.1, "n": None}


def test_bad_param_reference_rejected():
    with pytest.raises(PluginError, match="未声明的参数 w"):
        load_plugin({"id": "x", "name": "x", "status": "待验证", "params": {"v": 1}, "triggers": [
            {"when": "开战", "target": "自身", "do": [{"effect": "受伤减少", "value": "$w"}]}]})


def test_shield_effect_needs_one_amount():
    with pytest.raises(PluginError, match="value 与 base_hp_rate 只能写一个"):
        load_plugin({"id": "x", "name": "x", "status": "待验证", "triggers": [
            {"when": "开战", "target": "自身", "do": [{"effect": "加灵盾"}]}]})
```

追加到 `tests/sim/test_model.py`：

```python
def test_unit_plugins_with_params_and_handlers():
    u = make_unit(0, 1, 0, plugins=["a", {"id": "b", "params": {"value": 0.3}}], handlers=["handler:7433"])
    out, _ = normalize_input(make_input([u, make_unit(1, 2, 0)]))
    assert out["units"][0]["handlers"] == ["handler:7433"]


@pytest.mark.parametrize("plugins,handlers", [([{"id": ""}], []), ([{"id": "a", "params": 1}], []),
                                              ([], ["7433"]), ([], [7433])])
def test_unit_plugins_handlers_invalid(plugins, handlers):
    u = make_unit(0, 1, 0, plugins=plugins, handlers=handlers)
    with pytest.raises(InputError):
        normalize_input(make_input([u, make_unit(1, 2, 0)]))
```

（按需在文件头导入 `pytest`、`load_plugin`、`PluginError`、`normalize_input`、`InputError`、`make_input`、`make_unit`。）

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim`。

- [ ] **Step 3: 实现**

`model.py` `_check_unit`：`setdefault` 列表加 `("handlers", [])`；把原 `for key in ("plugins", "tags")` 校验改为：

```python
    if not isinstance(u["tags"], list) or not all(isinstance(x, str) for x in u["tags"]):
        raise InputError("%s.tags 应为字符串列表" % where)
    if not isinstance(u["plugins"], list):
        raise InputError("%s.plugins 应为列表" % where)
    for n, p in enumerate(u["plugins"]):
        ok = (isinstance(p, str) and p) or (
            isinstance(p, dict) and set(p) <= {"id", "params"} and isinstance(p.get("id"), str) and p["id"]
            and isinstance(p.get("params", {}), dict))
        if not ok:
            raise InputError("%s.plugins[%d] 应为插件 ID 或 {id, params}" % (where, n))
    if not isinstance(u["handlers"], list) or not all(
            isinstance(h, str) and re.match(r"^handler:\d+$", h) for h in u["handlers"]):
        raise InputError("%s.handlers 应为形如 handler:<raceId> 的字符串列表" % where)
```

`plugins.py`：`_PLUGIN_KEYS` 加 `"params"`；`load_plugin` 中校验 `params`（dict，键为非空字符串，值为数值或 None），把声明的参数名集合传给 `_check_trigger(t, where, declared)` → `validate_effect(e, where, declared)`；返回值加 `"params": dict(data.get("params") or {})`。

`effects.py`：

```python
IMPLEMENTED = {
    "属性加成": {"stat": "stat", "value": "number", "mode?": "mode"},
    "伤害提升": {"value": "number"},
    "受伤减少": {"value": "number"},
    "改气势": {"value": "number"},
    "改阵营资源": {"resource": "str", "value": "number", "side": "side"},
    "百分比伤害": {"multiplier": "number"},
    "加状态": {"name": "str", "stacks?": "number", "max_stacks?": "number", "charges?": "number",
              "duration?": "duration", "tags?": "tags", "params?": "dict"},
    "移除状态": {"name": "str"},
    "加灵盾": {"value?": "number", "base_hp_rate?": "number"},
    "回血": {"value?": "number", "base_hp_rate?": "number"},
    "额外出手": {"kind": "extra_kind"},
    "额外回合": {"when": "turn_when"},
    "改计数": {"name": "str", "value": "number", "cap?": "number"},
}
NEEDS_TARGET = {"属性加成", "伤害提升", "受伤减少", "改气势", "百分比伤害", "加状态", "移除状态", "加灵盾", "回血",
                "额外出手", "额外回合", "改计数"}
PLANNED = ("毁灭伤害", "固定伤害", "变身")
```

`validate_effect(d, where, declared=())`：值为字符串且以 `$` 开头时，参数名必须在 `declared` 中，否则 `PluginError("%s：引用了未声明的参数 %s")`，并跳过类型检查；`加状态` 的 `duration` 检查为 `{"unit": DURATION_UNITS 之一, "left": 正整数或 "$参数"}`，`tags` 为 `TAGS` 子集的列表，`params` 为 dict；`extra_kind` ∈ `连击/二段连击/连携`；`turn_when` ∈ `大回合初/完整回合后/大回合末`；`加灵盾`、`回血` 必须且只能有 `value`、`base_hp_rate` 之一，否则 `PluginError("%s：value 与 base_hp_rate 只能写一个")`。

`apply_effect` 先把积木中的 `$参数` 递归替换为 `ctx["params"]` 中的值（`_resolve`），再分派：

```python
def _resolve(v, params):
    if isinstance(v, str) and v.startswith("$"):
        return params[v[1:]]
    if isinstance(v, dict):
        return {k: _resolve(x, params) for k, x in v.items()}
    if isinstance(v, list):
        return [_resolve(x, params) for x in v]
    return v
```

新分支：

```python
    elif name == "加状态":
        for uid in targets:
            engine.add_status(uid, Status(effect["name"], source, stacks=int(effect.get("stacks", 1)),
                                          max_stacks=effect.get("max_stacks"), charges=effect.get("charges"),
                                          duration=effect.get("duration"), tags=effect.get("tags") or (),
                                          params=effect.get("params")), source)
    elif name == "移除状态":
        for uid in targets:
            engine.remove_status(uid, effect["name"], source)
    elif name in ("加灵盾", "回血"):
        for uid in targets:
            amount = effect["value"] if "value" in effect else math.floor(engine.base_hp(uid) * effect["base_hp_rate"])
            (engine.add_shield if name == "加灵盾" else engine.heal)(uid, amount, source)
    elif name == "额外出手":
        for uid in targets:
            engine.grant_extra_action(uid, effect["kind"], source)
    elif name == "额外回合":
        for uid in targets:
            engine.grant_extra_turn(engine.units[uid].team, uid, effect["when"], source)
    elif name == "改计数":
        for uid in targets:
            engine.add_counter(uid, effect["name"], effect["value"], source, cap=effect.get("cap"))
```

`engine.py` `_bind`：

```python
    def _bind(self, plugins):
        out = []
        for spec in self.input["units"]:
            for item in spec["plugins"]:
                pid, given = (item, {}) if isinstance(item, str) else (item["id"], item.get("params") or {})
                if pid not in plugins:
                    raise InputError("单位 %s 引用了不存在的插件 %s" % (spec["uid"], pid))
                out.append((plugins[pid], spec["team"], spec["uid"], self._params(plugins[pid], given, spec["uid"])))
        for team in (0, 1):
            for pid in self.input["scene"]["plugins"][str(team)]:
                if pid not in plugins:
                    raise InputError("阵营 %d 的场景插件 %s 不存在" % (team, pid))
                out.append((plugins[pid], team, None, self._params(plugins[pid], {}, "阵营 %d" % team)))
        return out

    @staticmethod
    def _params(plugin, given, who):
        declared = plugin.get("params") or {}
        unknown = sorted(set(given) - set(declared))
        if unknown:
            raise InputError("%s 的插件 %s 没有参数 %s" % (who, plugin["id"], "、".join(unknown)))
        out = dict(declared)
        out.update(given)
        for k, v in out.items():
            if v is None:
                raise InputError("%s 的插件 %s 缺少参数 %s" % (who, plugin["id"], k))
        return out
```

`fire` 中 `for bi, (plugin, team, owner_uid, params) in enumerate(self.bindings)`，ctx 加 `"params": params`。

词条插件（每个文件的 `source` 都是 `{"kind": "官方词条", "name": "<词条名>", "where": "battleconfig EntryConfigXML"}`，`status` 都是「文档确认」，`note` 摘录官方说明的要点）：

`plugins/entries/灵初被动.json`：
```json
{"id": "词条:灵初被动", "name": "灵初被动", "status": "文档确认",
 "source": {"kind": "官方词条", "name": "灵初被动", "where": "battleconfig EntryConfigXML"},
 "note": "免疫初级负面效果与控制技；非直接伤害降为 0、攻击不加气势尚未建模；大回合开始回满气势由引擎读取本状态处理",
 "triggers": [{"when": "开战", "target": "自身", "do": [
   {"effect": "加状态", "name": "灵初被动", "tags": ["灵初", "正面"],
    "params": {"immune_tags": [["初级", "负面"], ["控制"]]}}]}]}
```

`plugins/entries/受伤降低.json`：
```json
{"id": "词条:受伤降低", "name": "受伤降低", "status": "文档确认", "params": {"value": null},
 "source": {"kind": "官方词条", "name": "受伤降低", "where": "battleconfig EntryConfigXML"},
 "note": "灵初正面，受到的攻击伤害降低 ARG，上限 60%（上限尚未建模）",
 "triggers": [{"when": "开战", "target": "自身", "do": [{"effect": "受伤减少", "value": "$value"}]}]}
```

`plugins/entries/伤害提升.json`：同上，`id` `词条:伤害提升`，积木 `伤害提升`，note「灵初正面，造成的攻击伤害提升 ARG，上限 150%（上限尚未建模）」。

`plugins/entries/免疫.json`：
```json
{"id": "词条:免疫", "name": "免疫", "status": "文档确认", "params": {"hits": null},
 "source": {"kind": "官方词条", "name": "免疫", "where": "battleconfig EntryConfigXML"},
 "note": "免疫攻击伤害；技能写明持续受击次数时作为参数 hits",
 "triggers": [{"when": "开战", "target": "自身", "do": [
   {"effect": "加状态", "name": "免疫", "tags": ["正面"], "duration": {"unit": "受击", "left": "$hits"}}]}]}
```

`plugins/entries/免疫气势降低.json`：
```json
{"id": "词条:免疫气势降低", "name": "免疫气势降低", "status": "文档确认",
 "source": {"kind": "官方词条", "name": "免疫气势降低", "where": "技能描述「拥有免疫气势降低效果」"},
 "triggers": [{"when": "开战", "target": "自身", "do": [{"effect": "加状态", "name": "免疫气势降低", "tags": ["正面"]}]}]}
```

最后去掉 Task 5 中两个 `skip` 标记。

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q`。
- [ ] **Step 5: 提交**：`git add -A aoqi_sim plugins/entries tests && git commit -m "feat: 新积木、插件参数与第一批词条库"`

---

### Task 7: 专属处理器与雷、极试点（执行者：Claude）

**Files:**
- Create: `aoqi_sim/handlers/__init__.py`、`aoqi_sim/handlers/race_7433.py`、`aoqi_sim/handlers/race_7396.py`
- Modify: `aoqi_sim/engine.py`（`__init__` 接收 `handlers`、`fire` 分发）
- Test: `tests/sim/test_handlers.py`

**Interfaces:**
- Consumes: Task 4–6 的引擎方法。
- Produces:
  - `load_handlers() -> {race_id: module}`；模块须有 `RACE_IDS`（tuple of int）与 `register(api)`；重复 raceId 抛 `ValueError("处理器 raceId %d 重复")`。
  - `HandlerAPI(engine, owner_uid)`：`on(timing, fn)`（timing 必须在 `TIMINGS` 中，否则 `ValueError`）；只读属性 `round`、`current_kind`；`unit(uid)`；`base_hp(uid)`；透传 `add_status`、`has_status(uid, name)`、`status(uid, name)`、`consume_status`、`counter`、`add_counter`、`add_shield`、`heal`、`strike`、`destroy`、`change_vigour`、`change_resource`、`grant_extra_action`、`grant_extra_turn`、`unsupported`。
  - `Engine(battle_input, plugins, judge=None, max_events=MAX_EVENTS, handlers=None)`：`handlers` 为 None 时用 `load_handlers()`；单位 `handlers` 中的 raceId 不在注册表时抛 `InputError("单位 %s 的处理器 %s 不存在")`。
  - `fire` 在插件之后按 `(slot, uid)` 顺序调用处理器回调 `fn(api, ctx)`，跳过已死亡的持有者（与插件相同的例外：持有者就是本事件目标时不跳过）。

试点规则（写进处理器文件头注释）：
- 雷 race7433，天命技 926984：「战神领域」「战神不息」。实现：开战时假定已有[龙尊权能]（龙尊觉醒按极限战力选人，引擎无此数据，待验证）；前 3 个大回合开始时[战神不息]计数 +1；每个大回合开始（队列已建好）时，按[战神不息]点数 x 调用 x 次 `grant_extra_turn(己方, 自身, "大回合末")`。未实现：[决战之敌]与固伤 3000、[战意]与[涤世诏令]、超杀出手前按次数的额外效果，在开战时各记一次 `unsupported`。
- 极 race7396，超杀 207396、天命技 927396。实现：超杀出手后获得 `floor(基础生命 × 0.5)` 灵盾（计数「超杀灵盾」，最多 3 次）；前 3 个大回合开始时获得状态「无极护盾」（持续 3 个完整回合）；己方完整回合结束时，若有「无极护盾」，获得 `floor(基础生命 × 0.25)` 灵盾，并加 1 层[无极灵力]（大回合开始时清空）。未实现：灵力枷锁、[无极灵力]第 3/6 层效果、变身技，开战时记 `unsupported`。

- [ ] **Step 1: 写失败测试** `tests/sim/test_handlers.py`

```python
import types

import pytest

from aoqi_sim.engine import Engine
from aoqi_sim.handlers import HandlerAPI, load_handlers
from aoqi_sim.model import InputError
from tests.sim.simbuild import make_input, make_unit


def test_registry_has_pilots():
    reg = load_handlers()
    assert 7433 in reg and 7396 in reg


def test_unknown_handler_rejected():
    u = make_unit(0, 1, 0, handlers=["handler:1"])
    with pytest.raises(InputError, match="处理器 handler:1 不存在"):
        Engine(make_input([u, make_unit(1, 2, 0)]), {}, handlers={})


def test_api_rejects_unknown_timing():
    eng = Engine(make_input([make_unit(0, 1, 0), make_unit(1, 2, 0)]), {}, handlers={})
    with pytest.raises(ValueError):
        HandlerAPI(eng, "0:1").on("不存在", lambda api, ctx: None)


def test_handler_called_after_plugins_in_slot_order():
    calls = []

    def make(tag):
        mod = types.ModuleType(tag)
        mod.RACE_IDS = ()
        mod.register = lambda api: api.on("开战", lambda a, ctx: calls.append((tag, ctx["owner"].uid)))
        return mod
    a, b = make_unit(0, 1, 5, handlers=["handler:11"]), make_unit(0, 2, 1, handlers=["handler:12"])
    eng = Engine(make_input([a, b, make_unit(1, 3, 0)]), {}, handlers={11: make("a"), 12: make("b")})
    eng.begin()
    assert calls == [("b", "0:2"), ("a", "0:1")]


def test_lei_appends_round_end_turns():
    lei = make_unit(1, 9, 6, race_id=7433, handlers=["handler:7433"], hp=10 ** 7)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), lei]), {})
    eng.begin()
    tails = []
    for n in (1, 2, 3, 4):
        eng.begin_round(n)
        tails.append(eng.queue.snapshot()[1])
        eng.end_round()
    assert tails == [["1:9", "1:9"], ["1:9"] * 3, ["1:9"] * 4, ["1:9"] * 4]
    assert any("战意" in x["message"] for x in eng.unsupported_list)


def test_ji_shields():
    ji = make_unit(1, 9, 0, race_id=7396, handlers=["handler:7396"], hp=1000)
    eng = Engine(make_input([make_unit(0, 1, 0, hp=10 ** 7), ji]), {})
    eng.begin()
    eng.begin_round(1)
    u = eng.units["1:9"]
    eng.execute(u, "ultimate", u.spec["skills"]["ultimate"])
    assert u.shield == 500
    eng.end_turn(1)
    assert u.shield == 750 and eng.statuses.stacks("1:9", "无极灵力") == 1
    eng.end_turn(0)
    assert u.shield == 750                       # 敌方完整回合不触发
    for _ in range(3):
        eng.execute(u, "ultimate", u.spec["skills"]["ultimate"])
    assert u.shield == 750 + 500 * 2             # 超杀灵盾最多 3 次
    eng.end_turn(1)
    eng.end_turn(1)
    shield = u.shield
    eng.end_turn(1)                              # 「无极护盾」持续 3 个己方完整回合，已到期
    assert u.shield == shield
    eng.begin_round(2)
    assert eng.statuses.stacks("1:9", "无极灵力") == 0
```

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim/test_handlers.py`。

- [ ] **Step 3: 实现**

`aoqi_sim/handlers/__init__.py`：

```python
"""专属处理器：每只精灵一个模块，按 raceId 注册，只通过 HandlerAPI 调用引擎的通用能力。

模块约定：RACE_IDS = (raceId, ...)；register(api) 中用 api.on(时机, 回调) 登记，回调签名 fn(api, ctx)。
"""
import importlib
import pkgutil

from ..plugins import TIMINGS


def load_handlers():
    reg = {}
    for info in sorted(pkgutil.iter_modules(__path__), key=lambda m: m.name):
        if not info.name.startswith("race_"):
            continue
        mod = importlib.import_module("%s.%s" % (__name__, info.name))
        for rid in mod.RACE_IDS:
            if rid in reg:
                raise ValueError("处理器 raceId %d 重复" % rid)
            reg[rid] = mod
    return reg


class HandlerAPI(object):
    """引擎的受限外观：处理器只能通过这里读写战斗状态。"""

    _PASS = ("add_status", "consume_status", "remove_status", "counter", "add_counter", "add_shield", "heal", "strike", "destroy",
             "change_vigour", "change_resource", "grant_extra_action", "grant_extra_turn", "unsupported", "base_hp")

    def __init__(self, engine, owner_uid):
        self._engine, self.owner_uid = engine, owner_uid
        self.callbacks = {}
        for name in self._PASS:
            setattr(self, name, getattr(engine, name))

    def on(self, timing, fn):
        if timing not in TIMINGS:
            raise ValueError("未知时机 %s" % timing)
        self.callbacks.setdefault(timing, []).append(fn)

    @property
    def round(self):
        return self._engine.round

    @property
    def current_kind(self):
        return self._engine.current_kind

    def unit(self, uid):
        return self._engine.units[uid]

    def has_status(self, uid, name):
        return self._engine.statuses.has(uid, name)

    def status(self, uid, name):
        return self._engine.statuses.get(uid, name)
```

`aoqi_sim/handlers/race_7433.py`：

```python
"""[炫彩]夕辉映影·雷（race7433）。天命技 926984：拥有[灵初被动]和[龙尊觉醒]；有[龙尊权能]时获得[战神领域]，
并在前 3 个大回合开始时获得 1 点[战神不息]（大回合结束时额外获得 x 个基础完整回合，x=点数）。

已实现：[战神不息]累积与大回合末额外完整回合（按战报表现，开局建队时追加在己方队尾）。
未实现：[决战之敌]与固伤提升 3000、[战神领域]的[战意]与[涤世诏令]、超杀出手前按释放次数的额外效果。
假定：持有[龙尊权能]（龙尊觉醒按极限战力选人，引擎没有极限战力数据，待验证）。
"""
SOURCE = "处理器 雷 race7433"
RACE_IDS = (7433,)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)


def on_start(api, ctx):
    for item in ("[决战之敌]与固伤提升", "[战神领域]的[战意]与[涤世诏令]", "超杀出手前按释放次数的额外效果"):
        api.unsupported("雷：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    if api.round <= 3:
        api.add_counter(me.uid, "战神不息", 1, SOURCE)
    for _ in range(api.counter(me.uid, "战神不息")):
        api.grant_extra_turn(me.team, me.uid, "大回合末", SOURCE)
```

`aoqi_sim/handlers/race_7396.py`：

```python
"""[灵初]至元御寰·极（race7396）。超杀 207396：出手后获得自身 50% 基础生命值上限的灵盾（可触发 3 次），
并令敌阵下 1 位出手的精灵获得[灵力枷锁]。天命技 927396：前 3 个大回合开始时获得效果——己阵完整回合结束后，
获得 1 层[无极灵力]与自身 25% 基础生命值上限的灵盾（持续 3 个己阵完整回合）。

已实现：两种灵盾（取整方式待验证，暂取向下取整）、[无极灵力]层数与大回合开始清空。
未实现：[灵力枷锁]、[无极灵力]第 3 层[瞬杀]与第 6 层[灵力枷锁]、变身技 507396。
[灵初被动]、[受伤降低·30%]、免疫气势降低由词条库插件负责。
"""
import math

SOURCE = "处理器 极 race7396"
RACE_IDS = (7396,)


def register(api):
    api.on("开战", on_start)
    api.on("大回合开始", on_round_start)
    api.on("出手后", on_after_action)
    api.on("完整回合结束", on_turn_end)


def on_start(api, ctx):
    for item in ("[灵力枷锁]", "[无极灵力]第 3/6 层效果", "变身技"):
        api.unsupported("极：%s 未实现" % item, SOURCE)


def on_round_start(api, ctx):
    me = ctx["owner"]
    api.remove_status(me.uid, "无极灵力", SOURCE)          # 每个大回合开始时层数清空
    if api.round <= 3:
        api.add_status(me.uid, _status("无极护盾", duration={"unit": "完整回合", "left": 3}), SOURCE)


def on_after_action(api, ctx):
    me, actor = ctx["owner"], ctx["actor"]
    if actor is None or actor.uid != me.uid or api.current_kind != "ultimate":
        return
    if api.counter(me.uid, "超杀灵盾") >= 3:
        return
    api.add_counter(me.uid, "超杀灵盾", 1, SOURCE)
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * 0.5), SOURCE)


def on_turn_end(api, ctx):
    me = ctx["owner"]
    if ctx["event_team"] != me.team or not api.has_status(me.uid, "无极护盾"):
        return
    api.add_shield(me.uid, math.floor(api.base_hp(me.uid) * 0.25), SOURCE)
    api.add_status(me.uid, _status("无极灵力"), SOURCE)    # 同名叠加：stacks 加 1


def _status(name, **kw):
    return Status(name, SOURCE, **kw)
```

模块头部导入改为 `import math` 与 `from ..status import Status`。`HandlerAPI._PASS` 含 `remove_status`（见上方 `__init__.py`，已列入 `_PASS`）。

`engine.py`：`__init__` 签名加 `handlers=None`；在 `self.bindings = self._bind(plugins)` 之后：

```python
        from .handlers import HandlerAPI, load_handlers
        registry = load_handlers() if handlers is None else handlers
        self.handler_bindings = []
        for spec in sorted(self.input["units"], key=lambda s: (s["slot"], s["uid"])):
            for h in spec["handlers"]:
                mod = registry.get(int(h.split(":")[1]))
                if mod is None:
                    raise InputError("单位 %s 的处理器 %s 不存在" % (spec["uid"], h))
                api = HandlerAPI(self, spec["uid"])
                mod.register(api)
                self.handler_bindings.append(api)
```

`statuses`、`unit_counters` 等的初始化要移到这段之前（`register` 可能读取它们）。`fire` 中插件循环之后（仍在 `try` 内）：

```python
            for api in self.handler_bindings:
                owner = self.units[api.owner_uid]
                if not owner.alive and target is not owner:
                    continue
                ctx = {"actor": actor, "target": target, "owner": owner, "team": owner.team,
                       "event_team": event_team, "params": {}}
                for fn in list(api.callbacks.get(timing, ())):
                    fn(api, ctx)
```

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q`。
- [ ] **Step 5: 提交**：`git add aoqi_sim tests && git commit -m "feat: 专属处理器注册与雷、极试点"`

---

### Task 8: 自动装配与 `coverage` 命令（执行者：Claude）

**Files:**
- Create: `aoqi_sim/assemble.py`
- Modify: `aoqi_sim/inputs.py`（`skill_entry`、`from_report`、`from_formation`）、`aoqi_sim/model.py`（技能可选 `count`、`clauses`）、`battle_sim_main.py`
- Test: `tests/sim/test_assemble.py`（新）、`tests/sim/test_sim_main.py`（追加）

**Interfaces:**
- Consumes: Task 2 `parse_skill`、`entry_refs`、`parse_param`；Task 6 词条 ID 约定；Task 7 `load_handlers`。
- Produces:
  - `skill_entry(src, sid)` 返回 `{"id", "multiplier", "count", "clauses"}`；`multiplier` 仍由 `damage.skill_multiplier` 计算（行为不变），`count` 取攻击骨架（没有时为 1），`clauses` 取 `parse_skill` 的子句。
  - `assemble_unit(unit, legend_desc, entry_ids, handler_races) -> {"clauses": [...], "entries": [...]}`（就地修改 unit 的 `plugins`、`handlers`）：
    - raceId 在 `handler_races` 中：`unit["handlers"] = ["handler:<raceId>"]`，天命技子句视为由处理器负责；
    - 天命技子句中以「拥有」开头的，提取词条引用：`词条:<名>` 在 `entry_ids` 中的挂上（有参数时 `{"id", "params": {"value": parse_param(参数)}}`；免疫类按 `hits` 解析见下），否则进入 `entries`；子句含「拥有免疫气势降低效果」且 `词条:免疫气势降低` 在库中时同样挂上；
    - 其余天命技子句（未被处理器负责时）进入 `clauses`，普攻、超杀的 `clauses` 全部进入 `clauses`（前缀「普攻：」「超杀：」，天命技前缀「天命：」）；
    - 「拥有[免疫]（持续N次受击）」：参数 `{"hits": N}`；读不到 N 时进入 `entries`。
  - `from_report(..., entry_ids=(), handler_races=())`、`from_formation(..., entry_ids=(), handler_races=())`：对每个单位调用 `assemble_unit`，结果写入 `sources.unmodeled[uid] = {"race_id", "name", "clauses", "entries"}`。
  - CLI：`from-report`、`from-code` 加 `--plugins`（默认 `plugins`），用 `load_dir` 得到词条 ID 集合（以 `词条:` 开头的），`load_handlers()` 得到 raceId 集合。新子命令 `coverage --input X [--input Y ...] --out DIR` 输出 `coverage.json`（`{race_id: {"name", "units": n, "clauses": [...], "entries": [...]}}`，去重保序）与 `coverage.txt`。

- [ ] **Step 1: 写失败测试** `tests/sim/test_assemble.py`

```python
from aoqi_sim.assemble import assemble_unit
from tests.sim.simbuild import make_unit

JI = ("1.拥有[灵初被动]； 2.拥有免疫气势降低效果，[受伤降低·30%]； 3.前3个大回合开始时，获得以下效果：己阵完整回合结束后，"
      "存活的灵初元素极获得1层[无极灵力]与自身25%基础生命值上限的灵盾值（持续3个己阵完整回合）")
LIB = {"词条:灵初被动", "词条:受伤降低", "词条:免疫气势降低", "词条:免疫"}


def _unit(race, normal_clauses=(), ult_clauses=()):
    u = make_unit(1, 9, 0, race_id=race)
    u["skills"]["normal"]["clauses"] = list(normal_clauses)
    u["skills"]["ultimate"]["clauses"] = list(ult_clauses)
    return u


def test_owned_entries_attached_and_rest_listed():
    u = _unit(1, ult_clauses=["出手后，获得50点气势"])
    out = assemble_unit(u, JI, LIB, ())
    assert u["plugins"] == ["词条:灵初被动", "词条:免疫气势降低", {"id": "词条:受伤降低", "params": {"value": 0.3}}]
    assert out["entries"] == []
    assert out["clauses"] == ["超杀：出手后，获得50点气势", "天命：" + JI.split("； 3.")[1]]


def test_handler_takes_legend_clauses():
    u = _unit(7396)
    out = assemble_unit(u, JI, LIB, (7396,))
    assert u["handlers"] == ["handler:7396"]
    assert out["clauses"] == []
    assert "词条:灵初被动" in u["plugins"]


def test_unknown_owned_entry_listed():
    u = _unit(1)
    out = assemble_unit(u, "1.拥有[灵初被动]和[龙尊觉醒]", LIB, ())
    assert u["plugins"] == ["词条:灵初被动"] and out["entries"] == ["龙尊觉醒"]


def test_immune_hits_param():
    u = _unit(1)
    assemble_unit(u, "2.拥有[免疫]（持续1次受击）", LIB, ())
    assert u["plugins"] == [{"id": "词条:免疫", "params": {"hits": 1}}]
    u = _unit(1)
    out = assemble_unit(u, "2.拥有[免疫]", LIB, ())
    assert u["plugins"] == [] and out["entries"] == ["免疫"]
```

追加到 `tests/sim/test_sim_main.py`（沿用该文件已有的命令调用写法，用 `tmp_path` 写两个最小输入，`sources.unmodeled` 各含同一 raceId）：

```python
def test_coverage_command(tmp_path):
    import json
    from battle_sim_main import main
    for n in (1, 2):
        inp = {"version": 1, "units": [], "sources": {"unmodeled": {"1:%d" % n: {
            "race_id": 7433, "name": "雷", "clauses": ["超杀：出手后，获得50点气势"], "entries": ["战意"]}}}}
        (tmp_path / ("in%d.json" % n)).write_text(json.dumps(inp, ensure_ascii=False), encoding="utf-8")
    out = tmp_path / "cov"
    assert main(["coverage", "--input", str(tmp_path / "in1.json"), "--input", str(tmp_path / "in2.json"),
                 "--out", str(out)]) == 0
    data = json.loads((out / "coverage.json").read_text(encoding="utf-8"))
    assert data == {"7433": {"name": "雷", "units": 2, "clauses": ["超杀：出手后，获得50点气势"], "entries": ["战意"]}}
    assert "雷" in (out / "coverage.txt").read_text(encoding="utf-8")
```

（`main` 的实际入口名以 `battle_sim_main.py` 现有测试为准；若现有测试用 `subprocess` 或别的函数名，照抄其写法。）

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim/test_assemble.py tests/sim/test_sim_main.py`。

- [ ] **Step 3: 实现** `aoqi_sim/assemble.py`

```python
"""自动装配：按技能描述与 raceId 给单位挂上词条插件和专属处理器，并列出未建模的子句与词条。"""
import re

from .skills import entry_refs, parse_param, split_clauses

_HITS = re.compile(r"\[免疫\]（持续(\d+)次受击）")


def _attach(unit, item):
    if item not in unit["plugins"]:
        unit["plugins"].append(item)


def assemble_unit(unit, legend_desc, entry_ids, handler_races):
    unit.setdefault("plugins", [])
    unit.setdefault("handlers", [])
    clauses, entries = [], []
    for kind, label in (("normal", "普攻"), ("ultimate", "超杀")):
        clauses += ["%s：%s" % (label, c) for c in unit["skills"][kind].get("clauses") or []]
    handled = unit.get("race_id") in handler_races
    if handled:
        unit["handlers"] = ["handler:%d" % unit["race_id"]]
    for clause in split_clauses(legend_desc):
        if not clause.startswith("拥有"):
            if not handled:
                clauses.append("天命：" + clause)
            continue
        if "免疫气势降低" in clause and "词条:免疫气势降低" in entry_ids:
            _attach(unit, "词条:免疫气势降低")
        for name, arg in entry_refs(clause):
            pid = "词条:" + name
            if pid not in entry_ids:
                entries.append(name)
                continue
            if name == "免疫":
                m = _HITS.search(clause)
                if m is None:
                    entries.append(name)
                    continue
                _attach(unit, {"id": pid, "params": {"hits": int(m.group(1))}})
            elif arg is not None:
                value = parse_param(arg)
                if value is None:
                    entries.append("%s·%s" % (name, arg))
                    continue
                _attach(unit, {"id": pid, "params": {"value": value}})
            else:
                _attach(unit, pid)
    return {"clauses": clauses, "entries": entries}
```

注意测试 `test_owned_entries_attached_and_rest_listed` 的挂载顺序：第 2 条子句先挂「免疫气势降低」再挂「受伤降低」，与上面代码一致。

`inputs.py`：

```python
from .skills import parse_skill


def skill_entry(src, sid):
    """技能 ID（可能是逗号分隔的列表，取第一个）→ {"id", "multiplier", "count", "clauses"}。"""
    sid = None if sid in (None, "", 0, "0") else _first_int(sid)
    if sid is None:
        return {"id": None, "multiplier": None, "count": 1, "clauses": []}
    desc = _skill_desc(src, sid)
    parsed = parse_skill(desc)
    return {"id": sid, "multiplier": skill_multiplier(desc),
            "count": (parsed["attack"] or {}).get("count", 1), "clauses": parsed["clauses"]}


def _assemble(src, units, entry_ids, handler_races):
    out = {}
    for u in units:
        sid, _ = _legend(src, u["race_id"])
        r = assemble_unit(u, _skill_desc(src, sid), entry_ids, handler_races)
        out[u["uid"]] = {"race_id": u["race_id"], "name": u["name"], "clauses": r["clauses"], "entries": r["entries"]}
    return out
```

`from_report`、`from_formation` 加参数 `entry_ids=(), handler_races=()`，在 `return` 前 `unmodeled = _assemble(src, units, entry_ids, handler_races)`（`from_formation` 用 `units + enemy`，敌方单位已装配过的会重复挂载，`_attach` 去重保证幂等），写进 `sources["unmodeled"]`。从 `.sources` 导入 `_legend`，从 `.assemble` 导入 `assemble_unit`。

`model.py` 技能校验处补：`count` 缺省为 1，须为正整数；`clauses` 缺省为 `[]`，须为字符串列表。

`battle_sim_main.py`：`from-report`、`from-code` 加 `--plugins`（默认 `HERE / "plugins"`），调用处传 `entry_ids={k for k in load_dir(a.plugins) if k.startswith("词条:")}`、`handler_races=set(load_handlers())`。新增：

```python
def cmd_coverage(a):
    merged = {}
    for path in a.input:
        with open(path, encoding="utf-8-sig") as stream:
            inp = json.load(stream)
        for item in ((inp.get("sources") or {}).get("unmodeled") or {}).values():
            key = str(item["race_id"])
            m = merged.setdefault(key, {"name": item["name"], "units": 0, "clauses": [], "entries": []})
            m["units"] += 1
            for field in ("clauses", "entries"):
                for x in item[field]:
                    if x not in m[field]:
                        m[field].append(x)
    os.makedirs(a.out, exist_ok=True)
    with open(os.path.join(a.out, "coverage.json"), "w", encoding="utf-8") as stream:
        json.dump(merged, stream, ensure_ascii=False, indent=2)
    lines = []
    for key, m in sorted(merged.items(), key=lambda kv: int(kv[0])):
        lines.append("race%s %s（%d 个单位）" % (key, m["name"], m["units"]))
        lines += ["  子句：" + x for x in m["clauses"]] + ["  词条：" + x for x in m["entries"]]
    with open(os.path.join(a.out, "coverage.txt"), "w", encoding="utf-8") as stream:
        stream.write("\n".join(lines) + "\n")
    print("未建模清单：%d 个 raceId，已写入 %s" % (len(merged), a.out))
    return 0
```

并注册子命令：`cv = sub.add_parser("coverage", help="汇总战斗输入中的未建模子句与词条")`，`--input`（`action="append"`, required）、`--out`（required）。文件写入遵循现有命令的写法（若已有原子写入辅助函数，改用它）。

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q`。
- [ ] **Step 5: 提交**：`git commit -am "feat: 技能自动装配、未建模清单与 coverage 命令"`（新文件先 `git add`）

---

### Task 9: 重放新检查（执行者：Claude）

**Files:**
- Modify: `aoqi_sim/replay.py`
- Test: `tests/sim/test_replay.py`（追加）

**Interfaces:**
- Consumes: Task 4 `end_turn`；Task 5 `peek_extra/take_extra/clear_extra`。
- Produces:
  - `CHECKS` 末尾加 `("extra_action", "额外出手")`、`("shield", "灵盾获得")`。
  - 重放在每次识别到新的完整回合（大回合开始或回合序号变化）之前，对上一个完整回合所属方调用 `eng.end_turn(prev_side)`；大回合切换时顺序为 `end_turn(prev)` → `end_round()` → `begin_round()`。
  - 两项检查只统计挂了专属处理器的单位，即 `handlers` 非空；词条插件目前不产生额外出手和灵盾，其余单位记跳过「未建模」。
  - 「额外出手」：每条精灵出手记录处理前，`pred = eng.peek_extra()[0]`；期望值 = 本条非常规出手时为出手者，常规出手时为 None。没有预测的常规出手记跳过「无预测的常规出手」；没有预测且出手者无处理器的非常规出手记跳过「未建模」。有预测或有处理器的非常规出手计入比较；本条非常规且预测等于出手者时 `eng.take_extra()`，否则 `eng.clear_extra()`。执行非常规出手时按额外出手处理，其中不再叠加连击。
  - 「灵盾获得」：预测取引擎从本条记录执行开始到下一条记录开始前（含其间触发的完整回合结束）产生的「灵盾」事件数值；对照取本条记录 `cn`/`tn` 的 `ab_shps` 正数项，按单位比较排序后的数值列表。`ab_shps` 为逗号分隔的「-1_数值_序号」，负数消耗不计入获得；仅在战报或预测有获得时检查该单位。不比较 `ashp`：极获得灵盾的那条记录中它仍为 0，完整回合结束时的获得也记在该完整回合最后一条记录里。

- [ ] **Step 1: 写失败测试**（追加到 `tests/sim/test_replay.py`，沿用该文件已有的合成战报辅助函数；实际测试如下）

| 测试名 | 断言 |
|---|---|
| `test_extra_action_check_counts_predictions_and_modeled_extras` | 有处理器的单位常规出手后预测一次连击，下一条非常规出手吻合，`checked == matched == 1`；两条无预测的常规出手跳过。 |
| `test_extra_action_mismatch_clears_pending` | 预测连击后战报直接常规出手，只有第 2 条产生差异（期望 None、预测为原出手者）；待执行额外出手清空，第 3 条不再计入。 |
| `test_shield_check_compares_gains_including_turn_end` | 出手后获得 100、完整回合结束获得 30，与同条 `ab_shps` 的正数项排序比较；改为 90 时报告 `[30.0, 90.0]` 与 `[30.0, 100.0]` 的差异，负数消耗不算获得。 |
| `test_shield_gains_of_unhandled_units_are_skipped` | 无处理器单位的灵盾获得不计入检查，记跳过「未建模」。 |
| `test_turn_end_fired_between_turns` | 战报从 0 方回合 1 → 1 方回合 1 → 0 方回合 2，完整回合结束回调依次收到 `[0, 1]`。 |

为便于测试，`replay(battle_input, battle, plugins, handlers=None)` 把 `handlers` 透传给 `Engine`；测试用 `_handler` 注入处理器，用 `rec`、`battle`、`good_records` 构造合成战报。

- [ ] **Step 2: 运行确认失败**：`python -m pytest -q tests/sim/test_replay.py`。

- [ ] **Step 3: 实现**（`replay` 主循环的改动）

处理器判断、战报获得提取与事件窗口比较：

```python
def _handled(eng, uid):
    """单位挂了专属处理器：额外出手与灵盾检查只统计这些单位（词条插件目前不产生这两类效果）。"""
    u = eng.units.get(uid)
    return bool(u and u.spec["handlers"])


def _shield_gains(rec):
    """本条记录中各单位获得的灵盾：cn/tn 的 ab_shps「-1_数值_序号」中数值为正的项，{uid: [数值]}。"""
    out = {}
    items = [(rec.get("source"), (rec.get("raw") or {}).get("cn") or {})]
    items += [(t, (t.get("raw") or {}).get("tn") or {}) for t in rec.get("targets") or []
              if t.get("kind", "fighter") == "fighter"]
    for who, numbers in items:
        if not who:
            continue
        for part in str(numbers.get("ab_shps") or "").split(","):
            fields = part.split("_")
            value = _num(fields[1]) if len(fields) >= 2 else None
            if value is not None and value > 0:
                out.setdefault(_uid(who["team_id"], who["fighter_id"]), []).append(value)
    return out


def _close_shield_window(eng, window, check):
    """对照一条记录的灵盾获得：战报记在该条（含其后完整回合结束的获得），引擎取从执行到下一条记录开始前的事件。"""
    if window is None:
        return
    ctx, actual, start = window
    predicted = {}
    for e in eng.log[start:]:
        if e["type"] == "灵盾":
            predicted.setdefault(e["unit"], []).append(float(e["value"]))
    for uid in sorted(set(actual) | set(predicted)):
        if not _handled(eng, uid):
            check.skip("未建模")
            continue
        exp, got = sorted(actual.get(uid, [])), sorted(predicted.get(uid, []))
        check.check(exp == got, dict(ctx, unit=uid), exp, got)
```

主循环初始化 `prev_side = None`、`window = None`。在 `round_start` 分支开头，`if prev_side is not None: eng.end_turn(prev_side)` 再 `eng.end_round()`；在 `elif turn != turns.get(team)` 分支开头，同样先调用 `eng.end_turn(prev_side)`；两个分支末尾 `prev_side = team`。

在上述完整回合/大回合切换之后、处理本条出手之前，关闭上一条记录的灵盾窗口：

```python
        _close_shield_window(eng, window, checks["shield"])
        window = None
```

在「常规出手者」检查之前加：

```python
        pred_extra = eng.peek_extra()[0]
        if pred_extra is None and (regular or not _handled(eng, actor)):
            checks["extra_action"].skip("无预测的常规出手" if regular else "未建模")
        else:
            expected_extra = None if regular else actor
            checks["extra_action"].check(pred_extra == expected_extra, ctx, expected_extra, pred_extra)
        extra_kind = None if regular else "未知"   # 非常规出手按额外出手执行（其中不再叠加连击）
        if not regular and pred_extra == actor:
            extra_kind = eng.take_extra()[1]
        else:
            eng.clear_extra()                    # 与战报不符：清空，不把错误带到后面的记录
```

本条执行前记录 `log_start = len(eng.log)`；执行时透传 `extra=extra_kind`，保证非常规出手不再叠加连击。执行后、同步前保存本条灵盾窗口：

```python
        window = (dict(ctx), _shield_gains(rec), log_start)
```

下一条记录开始前先触发上一方的 `end_turn`，再关闭窗口，因而完整回合结束产生的灵盾仍与上一条记录对照；循环结束时再调用 `_close_shield_window(eng, window, checks["shield"])` 关闭最后一个窗口。

- [ ] **Step 4: 运行确认通过**：`python -m pytest -q`。
- [ ] **Step 5: 提交**：`git commit -am "feat: 重放触发完整回合结束，新增额外出手与灵盾获得检查"`

---

### Task 10: 14 场手动验证与文档（执行者：Claude）

**Files:**
- Modify: `docs/research/2026-10-02-shenyunsiling-controlled-notes.md`（新增「技能框架试点」一节）、`CLAUDE.md`（架构要点补技能框架）、`docs/superpowers/plans/2026-10-01-battle-simulator-roadmap.md`（第 13 节追加记录）

- [ ] **Step 1**：在改动前的 `output/sim/replay-lingchu`、`output/sim/replay-shenyun` 保留为基线（已存在，不覆盖）。
- [ ] **Step 2**：用新代码重新生成 14 场输入（命令同前一轮，`from-report` 会自动装配），输出到 `output/sim/skill-*`；跑 `replay` 输出到 `output/sim/replay-skill-lingchu`、`output/sim/replay-skill-shenyun`；跑 `coverage` 输出到 `output/sim/coverage`。
- [ ] **Step 3**：逐项对照验收（规格第 13 节）：敌方雷相关的队列初始化差异为 0；极的灵盾检查一致；其余模块一致率不低于基线。未达标时用 superpowers:systematic-debugging 查原因，修正后补测试。
- [ ] **Step 4**：研究笔记只写 raceId、格子、场次和一致率，不写账号与实例信息；`CLAUDE.md` 补「技能框架」要点（状态、处理器、词条库、装配、coverage、新检查）。
- [ ] **Step 5**：`python -m pytest -q` 全部通过后提交：`git commit -am "docs: 技能框架试点的 14 场重放结果"`
