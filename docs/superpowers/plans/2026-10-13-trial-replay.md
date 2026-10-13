# 精灵试用回放研究 实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** 在本地查看器里增加「试用回放」：导入精灵试用战报，套用布阵器存档的双方阵容，跑现有引擎重放，展示多场汇总、单场逐条对照和伤害样本表。

**Architecture:** 新模块 `aoqi_sim/trial_replay.py` 负责读战报、单位对号、构建输入、开战初值检查、保存研究与样本导出（纯函数，副作用注入）；伴生单位定义的生成从引擎抽到 `aoqi_sim/companion.py`，引擎与新模块共用。`webserver.py` 加 6 个接口；前端新目录 `web/js/trial-replay/` 复用现有总览、对比与 `mountReplay`。

**Tech Stack:** Python 3.8（标准库 + 现有项目模块）、pytest；原生 ES 模块前端，Node 跑纯函数自检。

**Spec:** `docs/superpowers/specs/2026-10-13-trial-replay-design.md`

**执行方式（用户 2026-10-13 指定）：** 分批派给 Antigravity。每批一个独立工作树 `.worktree/trial-replay`（分支 `codex/trial-replay`，项目约定），批次之间由 Claude 验收后提交，下一批在同一工作树继续。

| 批次 | 任务 | 执行者 |
|---|---|---|
| 1 | Task 1 伴生定义抽取；Task 2 读战报与对号；Task 3 构建输入与开战初值 | Antigravity |
| 2 | Task 4 研究保存、重跑与样本导出；Task 5 网页接口 | Antigravity |
| 3 | Task 6 前端 | Antigravity |
| 4 | Task 7 真实数据交叉核对与浏览器验收 | Claude |

## Global Constraints

- 代码兼容 **Python 3.8**：不用 `list[int]` 这类运行时泛型注解、不用 `match`、不用 `str.removeprefix`。
- 代码注释、日志、报错信息一律**简体中文**。
- **不修改** `aoqi_sim/replay.py` 的检查逻辑、伤害公式、概率、伴生继承与变身规则；Task 1 的抽取必须行为不变。
- 测试只用合成数据；**禁止读取** `capture/`、`output/`、`cache/`、`roster.json`（含账号数据）。
- 写入只落在 `<root>/sim/web/trial-replays/` 内；未知值保持 `None` + 原因，不补 0。
- 前端 DOM 子节点一律用 `util.fill`/`util.el`，不直接把可能为 null 的值传给 `append`/`replaceChildren`；不用 `innerHTML` 插入数据。
- 不提交 git（由 Claude 验收后提交）。

## Review Focus

- 战报里同格有本体与异灵（7355/7356 本体相同）：对号必须按精确 raceId 先配，异灵不能被当成本体或「多余」。
- 战报 fighter_id 与布阵编号 `100+格` 数值重叠（例如战报单位 id 恰好是 100）：编号改写必须两阶段，不能串号。
- 交换左右：英雄技、阵型加成、场景里按阵营存的值都要跟着换（实现为构建前交换左右阵对象）。
- 单场重放抛异常：研究照常保存，该场标失败且不进汇总。
- 上传非 JSON、UTF-16 带 BOM 的 JSON、pcapng 端口 8000 与 8001：前者中文报错，后两者能读。

---

### Task 1: 伴生单位定义抽成纯函数（行为不变）

**Files:**
- Create: `aoqi_sim/companion.py`
- Modify: `aoqi_sim/engine.py`（`create_companion`，约 1242–1310 行）
- Modify: `aoqi_sim/carry_runtime.py`（`create_summon`，约 132–160 行）
- Test: `tests/sim/test_companion_spec.py`

**Interfaces:**
- Produces:
  - `companion_spec(owner_spec, kind, uid, slot, source_spec=None, virtual_contract=None) -> dict`：`kind` 为 `"克隆"` 或 `"异灵"`；不合法时抛 `CompanionError`（中文消息）。
  - `summon_spec(owner_spec, uid, slot) -> dict`：天觉契约单位定义；`owner_spec["summon"]` 不是 dict 时抛 `CompanionError`。
  - `class CompanionError(ValueError)`。

- [ ] **Step 1: 写测试 `tests/sim/test_companion_spec.py`**

```python
"""伴生单位定义的纯函数（从 Engine.create_companion / create_summon 抽出，行为不变）。"""
import pytest

from aoqi_sim.companion import CompanionError, companion_spec, summon_spec


def owner(**more):
    spec = {"uid": "0:1", "team": 0, "slot": 4, "race_id": 6777, "name": "以撒", "element": "23",
            "panel": {"生命": 100, "超物攻": 50}, "plugins": ["养成:星神", "子句:6777:normal:0"],
            "tags": [], "relation": None}
    spec.update(more)
    return spec


def test_clone_copies_source_and_takes_owner_panel():
    source = {"uid": "1:3", "team": 1, "slot": 0, "race_id": 7000, "name": "被克隆",
              "panel": {"生命": 999}, "plugins": ["继承:契约天命", "子句:7000:ultimate:0"],
              "skills": {"normal": {"id": 1}}, "attack_kind": None}
    spec = companion_spec(owner(), "克隆", "0:1#克隆", 2, source_spec=source, virtual_contract=7396)
    assert spec["uid"] == "0:1#克隆" and spec["fighter_id"] == "0:1#克隆"
    assert spec["team"] == 0 and spec["slot"] == 2
    assert spec["panel"] == {"生命": 100, "超物攻": 50}
    assert spec["plugins"] == ["子句:7000:ultimate:0"]          # 去掉「继承:」
    assert spec["name"] == "以撒"
    assert spec["relation"] == {"kind": "克隆", "owner": "0:1", "source": "1:3"}
    assert spec["initial"] is None and spec["handlers"] == []
    assert spec["virtual_contract"] == 7396
    assert source["plugins"] == ["继承:契约天命", "子句:7000:ultimate:0"]   # 不改入参


def test_alien_uses_owner_template_and_inherits_plugins():
    template = {"race_id": 6856, "name": "异灵", "plugins": ["子句:6856:normal:0"], "tags": []}
    spec = companion_spec(owner(companion=template, race_id=6855), "异灵", "0:1#异灵", 4)
    assert spec["slot"] == 4 and spec["race_id"] == 6856
    assert spec["element"] == "23" and "异灵" in spec["tags"]
    assert spec["relation"] == {"kind": "异灵", "owner": "0:1"}
    assert "子句:6856:normal:0" in spec["plugins"]
    assert template["plugins"] == ["子句:6856:normal:0"]          # 不改入参


def test_alien_without_template_raises():
    with pytest.raises(CompanionError):
        companion_spec(owner(), "异灵", "0:1#异灵", 4)


def test_unknown_kind_raises():
    with pytest.raises(CompanionError):
        companion_spec(owner(), "神使", "x", 0)


def test_summon_spec():
    template = {"uid": "0:7573", "race_id": 7573, "plugins": [], "initial": {"max_hp": 1}}
    spec = summon_spec(owner(summon=template), "0:9", 8)
    assert spec["uid"] == "0:9" and spec["slot"] == 8 and spec["team"] == 0
    assert spec["relation"] == {"kind": "天觉契约", "owner": "0:1"}
    assert spec["_summon_hero_applied"] is True
    assert template["uid"] == "0:7573"
    with pytest.raises(CompanionError):
        summon_spec(owner(), "0:9", 8)
```

- [ ] **Step 2: 运行，确认失败**

Run: `python -m pytest -q tests/sim/test_companion_spec.py`
Expected: FAIL（`ModuleNotFoundError: aoqi_sim.companion`）

- [ ] **Step 3: 实现 `aoqi_sim/companion.py`**

逻辑逐行搬自 `Engine.create_companion` 的「生成定义」部分与 `create_summon` 的模板复制部分；`companion_inherited_plugins`、`clone_attack_kind` 从它们现在所在的模块导入（用 `grep -n "def companion_inherited_plugins\|def clone_attack_kind" -r aoqi_sim` 定位，保持原导入来源）。

```python
"""伴生单位（克隆、异灵、天觉契约）的单位定义：引擎开战创建与试用回放对号共用。"""
import copy


class CompanionError(ValueError):
    """伴生单位定义无法生成（中文原因）。"""


def companion_spec(owner_spec, kind, uid, slot, source_spec=None, virtual_contract=None):
    """生成克隆/异灵的单位定义（深拷贝，不改入参）。"""
    if kind == "克隆":
        if not isinstance(source_spec, dict):
            raise CompanionError("克隆没有可克隆的精灵")
        template = copy.deepcopy(source_spec)
        # 继承契约复制来的插件（「继承:」前缀）属于契约精灵的天命，克隆体没有该契约，不带过去
        template["plugins"] = [item for item in template.get("plugins") or []
                               if not (item if isinstance(item, str) else item["id"]).startswith("继承:")]
        template["name"] = owner_spec.get("name") or template.get("name")
        # 攻击类型跟随被克隆者，数值取持有者面板对应的攻击（精灵试用 trial-35）
        kind_of_source = clone_attack_kind(source_spec)
        if kind_of_source is not None:
            template["attack_kind"] = kind_of_source
    elif kind == "异灵":
        template = owner_spec.get("companion")
        if not isinstance(template, dict):
            raise CompanionError("%s 没有异灵模板，无法创建异灵" % owner_spec.get("uid"))
        template = copy.deepcopy(template)
    else:
        raise CompanionError("未知的伴生单位类型 %s" % kind)
    relation = {"kind": kind, "owner": owner_spec["uid"]}
    if source_spec is not None and kind == "克隆":
        relation["source"] = source_spec["uid"]
    template.update({"uid": uid, "team": owner_spec["team"], "fighter_id": uid, "slot": slot,
                     "panel": copy.deepcopy(owner_spec.get("panel")), "relation": relation,
                     "initial": None, "handlers": []})
    if kind == "异灵":
        # 继承本体的养成插件与天命词条（精灵试用 trial-35）
        template["plugins"] = list(template.get("plugins") or []) + companion_inherited_plugins(
            owner_spec.get("plugins"), template.get("plugins"))
        template["element"] = owner_spec.get("element")
        template["tags"] = list(dict.fromkeys(list(template.get("tags") or []) + ["异灵"]))
    if virtual_contract is not None:
        template["virtual_contract"] = int(virtual_contract)
    return template


def summon_spec(owner_spec, uid, slot):
    """天觉契约的单位定义（深拷贝主人的独立模板）。"""
    template = owner_spec.get("summon")
    if not isinstance(template, dict):
        raise CompanionError("缺少天觉独立模板，无法召唤")
    template = copy.deepcopy(template)
    template.update({"uid": uid, "slot": slot, "team": owner_spec["team"],
                     "relation": {"kind": "天觉契约", "owner": owner_spec["uid"]},
                     "_summon_hero_applied": True})
    return template
```

注意 `relation["source"]`：原代码在 `source_uid is not None` 时写入（与 kind 无关）；`create_companion` 只在克隆时传 `source_uid`，所以上面按克隆写入等价。

- [ ] **Step 4: 改 `Engine.create_companion` 与 `create_summon` 调用新函数**

`create_companion`：保留「天觉分支、已有单位复用、克隆来源不存在、无空位」这些检查与 `unsupported` 报告，选好 `slot` 后：

```python
        uid = "%s#%s" % (owner_uid, kind)
        try:
            template = companion_spec(owner.spec, kind, uid, slot,
                                      source_spec=self.units[source_uid].spec if source_uid is not None else None,
                                      virtual_contract=virtual_contract)
        except CompanionError as e:
            self.unsupported(str(e), source)
            return None
        unit = self._new_unit(template)
        ...（其后 bindings、_emit、return 保持原样）
```

异灵缺模板的原报告文字是「%s 没有异灵模板，无法创建异灵」，与 `CompanionError` 消息一致，保持不变。

`create_summon`：把 `template = copy.deepcopy(template)` 到 `template.update({...})` 换成：

```python
    uid = template["uid"] if template["uid"] not in engine.units else owner.uid + "#天觉契约"
    template = summon_spec(owner.spec, uid, free[-1])
```

（`isinstance(template, dict)` 检查与 `_report(...)` 保留在前面；`uid` 选择逻辑与原代码一致。）

- [ ] **Step 5: 跑新测试与全部测试**

Run: `python -m pytest -q tests/sim/test_companion_spec.py` → PASS
Run: `python -m pytest -q` → 全部通过（行为不变的证据；数量不少于改前）

---

### Task 2: 读战报与单位对号

**Files:**
- Create: `aoqi_sim/trial_replay.py`
- Test: `tests/sim/test_trial_replay_match.py`、`tests/sim/trial_replay_build.py`（合成战报构造器）

**Interfaces:**
- Consumes: `aoqi_client.battle_report.inspect_messages(messages, skill_execute=None)`、`inspect_pcap(data, port, skill_execute=None)`；`aoqi_sim.inputs.slot_from_xy`、`observation_fields`、`_identify_aliens(units, warnings)`、`_identify_clones(units, warnings, linked_units)`；`aoqi_sim.lineup._base_of(src, race)`；`aoqi_sim.assemble.SPIRIT_COMPANIONS`（若定义在别处，用 `grep -rn "SPIRIT_COMPANIONS =" aoqi_sim` 定位）。
- Produces:
  - `class TrialReplayError(ValueError)`：属性 `details`（中文逐条列表）。
  - `read_report(name, data, ports=(8000, 8001), skill_execute=None) -> dict`
  - `match_units(src, units, battle) -> dict`

#### `read_report` 规格

输入文件名与原始字节，返回：

```python
{"name": name, "error": None 或 中文原因, "inspection": 检查结果或 None,
 "battles": [{"index": 1起, "battle_id": ..., "units": 初始单位数, "records": 行动记录数,
              "selectable": bool, "reason": 不可选原因或 None}]}
```

- 以 pcapng 魔数 `0A 0D 0D 0A` 开头 → 依次用 `ports` 调 `inspect_pcap`，取第一个 `status == "found"` 的结果；都没有 → 取最后一个结果，`error="抓包里没有找到战报（已试端口 8000、8001）"`。`PcapError` 等异常 → `error` 写异常信息。
- 否则按 JSON：BOM `EF BB BF` → utf-8-sig；`FF FE`/`FE FF` → utf-16；其余按 utf-8；解码失败 → `error="文件编码不支持（只支持 UTF-8 / UTF-16 带 BOM）"`。`json.loads` 失败 → `error="不是合法的 JSON：<异常>"`。顶层是 list 直接传，否则包成 `[obj]` 调 `inspect_messages`。
- 检查结果 `status != "found"` → `error="没有找到战报"`。
- 每场可选条件：`inspection.get("capture_complete") is not False` 且该战报 `fighters`、`actions` 都是非空列表；否则 `selectable=False`，`reason` 写「抓包不完整」或「战报缺少初始单位或行动记录」。
- `units`/`records` 取 `len(battle["fighters"])`、`len(battle["actions"])`。

#### `match_units` 规格

`units`：`trial_input` 输出的单位列表（已在构建前按需交换左右，所以布阵 team 与战报 `team_id` 一致）。`battle`：一份战报（`inspection["battles"][i]`）。

返回：

```python
{"rows": [行...], "problems": [中文问题...], "mapping": {布阵uid: 战报uid},
 "companions": [{"report_uid", "kind", "owner", "source"(克隆), "virtual_contract"(可空)}],
 "fighters": {战报uid: 战报 fighter 映射}}
```

行字段：`status`（一致/缺少/多余/冲突/伴生）、`team`、`slot`、`lineup_uid`、`report_uid`、`lineup_race`、`report_race`、`name`、`role`、`reason`。`problems` 非空当且仅当存在缺少/多余/冲突行，每条形如「队 0 4 号格：布阵 [灵初]甲（6982）在战报里没有对应单位」。

算法：

1. 战报单位存根：对每个 `f in battle["fighters"]`：`uid = "%d:%s" % (f["team_id"], f["fighter_id"])`，`slot = slot_from_xy(x, y)`，`race = int(f["race_id"])`，`base = _base_of(src, race)`，`flags = f.get("identity_flags") or {}`。
2. 布阵单位：`role` = `"main"`（`relation is None`）、`"link"`（`relation.kind in ("契约", "召唤")`）、`"servant"`（`"神使"`）；`base = _base_of(src, unit["race_id"])`。
3. 逐个布阵单位 L（按 uid 排序）找候选：同 team、同 slot、未配对的存根。
   - `exact = [c for c in 候选 if c.race == L.race]`；1 个 → 配对；多于 1 个 → 冲突。
   - 否则 `same = [c for c in 候选 if c.base == L.base and c.flags.get("ias") is not True and c.flags.get("ibs") is not True]`；1 个 → 配对；多于 1 → 冲突。
   - 否则若同 team 别的格子有 base 相同的未配对存根 → 冲突「格子不同（布阵 X 号格，战报 Y 号格）」，并把该存根标为已处理（后面不再算多余，也不参与伴生识别）；否则 → 缺少。
   - 配对后角色校验：L 为 link 而 `flags.get("ics") is False`，或 L 为 main 而 `flags.get("ics") is True` → 冲突「角色不同」。
4. 伴生识别（只看未配对的存根）：
   - 构造 `stubs` 列表：已配对的布阵单位用 `{"uid": 战报uid, "team", "slot", "race_id": L.race, "base_race_id": L.base, "name": 战报名, "relation": None, "skills": L.get("skills"), "panel": L.get("panel"), "observation": {}}`；未配对存根用 `{"uid", "team", "slot", "race_id": race, "base_race_id": base, "fighter_id", "name", "relation": None, "observation": observation_fields(f)}`。
   - 调 `_identify_aliens(stubs, warnings)` 与 `_identify_clones(stubs, warnings, linked)`；对未配对存根，若 `relation` 被设为异灵/克隆 → 伴生行（`kind`、`owner`，克隆另记 `source`；`virtual_contract` 取存根上 `_identify_clones` 写入的值）；若 `clone_source_ambiguous` 为真 → 冲突。
   - 天觉：未配对存根 `flags.get("ibs") is True`，同 team 有已配对布阵单位 O 带 dict 型 `summon`，且 `_base_of(src, O["summon"]["race_id"]) == 存根.base` → 伴生行 `kind="天觉契约"`、`owner=O 的战报uid`。多个 O 满足 → 冲突。
5. 仍未配对的存根 → 多余。

- [ ] **Step 1: 写合成构造器 `tests/sim/trial_replay_build.py`**

```python
"""试用回放测试用的合成战报（不读真实抓包）。"""


def fighter(team, fid, race, slot, name=None, hp=1000, max_hp=1000, vigour=50, shield=0, **flags):
    x, y = slot % 3, slot // 3
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": name or "单位%s" % fid,
            "hp": hp, "max_hp": max_hp, "vigour": vigour, "position": {"x": x, "y": y},
            "raw": {"shp": shield}, "path": "$/or/team/%d/cts/%s" % (team, fid),
            "identity_flags": {"ias": flags.get("ias"), "ibs": flags.get("ibs"),
                               "ics": flags.get("ics"), "is": None}}


def battle(fighters, actions=None, battle_id="b1"):
    return {"battle_id": battle_id, "fighters": fighters, "actions": actions if actions is not None else [{}]}
```

注意 `slot = y*3 + x`，所以 `x = slot % 3`、`y = slot // 3`。

- [ ] **Step 2: 写对号测试 `tests/sim/test_trial_replay_match.py`**

```python
"""试用回放：战报单位 ↔ 布阵单位对号（合成数据）。"""
import json

from aoqi_sim import trial_replay
from aoqi_sim.lineup import trial_input
from tests.sim.test_lineup import WB, side, trial_src
from tests.sim.trial_replay_build import battle, fighter


def units_of(left, right):
    inp, _w = trial_input(trial_src(), left, right, "精灵试用", {}, {})
    return inp["units"]


def statuses(result):
    return sorted((r["status"], r["lineup_uid"], r["report_uid"]) for r in result["rows"])


def test_main_link_and_whiteboard_match():
    units = units_of(side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}]),
                     side([{"p": 4, "r": 166645}], {"p4": WB}))
    b = battle([fighter(0, 1, 6982, 0), fighter(0, 2, 7577, 8, ics=True), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(trial_src(), units, b)
    assert result["problems"] == []
    assert result["mapping"] == {"0:100": "0:1", "0:208": "0:2", "1:104": "1:3"}


def test_missing_extra_and_slot_conflict():
    units = units_of(side([{"p": 0, "r": 6982}, {"p": 1, "r": 7577}]), side([{"p": 4, "r": 166645}], {"p4": WB}))
    b = battle([fighter(0, 1, 6982, 3), fighter(1, 3, 166645, 4), fighter(1, 9, 7577, 0)])
    result = trial_replay.match_units(trial_src(), units, b)
    kinds = sorted(r["status"] for r in result["rows"])
    assert kinds == ["一致", "冲突", "多余", "缺少"]
    assert len(result["problems"]) == 3
    assert any("格子不同" in p for p in result["problems"])


def test_role_conflict_when_ics_disagrees():
    units = units_of(side([{"p": 0, "r": 6982}]), side([{"p": 4, "r": 166645}], {"p4": WB}))
    b = battle([fighter(0, 1, 6982, 0, ics=True), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(trial_src(), units, b)
    assert any("角色不同" in p for p in result["problems"])


def test_skin_matches_base():
    src = trial_src()
    src["dictionary"]["16982"] = dict(src["dictionary"]["6982"], groupRaceId=6982)
    inp, _w = trial_input(src, side([{"p": 0, "r": 6982}]), side([{"p": 4, "r": 166645}], {"p4": WB}),
                          "精灵试用", {}, {})
    b = battle([fighter(0, 1, 16982, 0), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(src, inp["units"], b)
    assert result["problems"] == [] and result["mapping"]["0:100"] == "0:1"


def test_exact_race_wins_over_same_base_alien(monkeypatch):
    # 7355 与异灵 7356 本体相同、同格：先按精确 raceId 配本体，异灵进伴生识别
    src = trial_src()
    src["dictionary"]["7355"] = dict(src["dictionary"]["6982"], groupRaceId=0)
    src["dictionary"]["7356"] = dict(src["dictionary"]["6982"], groupRaceId=7355)
    units = [{"uid": "0:100", "team": 0, "slot": 4, "race_id": 7355, "relation": None,
              "skills": {"normal": {"id": 1, "alter": {"id": 2}}, "ultimate": {"id": 3}},
              "companion": {"race_id": 7356, "plugins": []}, "panel": {"生命": 1}, "plugins": []},
             {"uid": "1:104", "team": 1, "slot": 4, "race_id": 166645, "relation": None, "plugins": []}]
    monkeypatch.setitem(trial_replay.SPIRIT_COMPANIONS, 7355, {"kind": "异灵"})
    b = battle([fighter(0, 1, 7355, 4), fighter(0, 2, 7356, 4), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(src, units, b)
    assert result["problems"] == []
    assert result["mapping"]["0:100"] == "0:1"
    assert result["companions"] == [{"report_uid": "0:2", "kind": "异灵", "owner": "0:1",
                                     "source": None, "virtual_contract": None}]


def test_tianjue_identified_by_ibs():
    src = trial_src()
    units = [{"uid": "0:100", "team": 0, "slot": 0, "race_id": 6982, "relation": None, "plugins": [],
              "summon": {"uid": "0:7577", "race_id": 7577, "plugins": []}},
             {"uid": "1:104", "team": 1, "slot": 4, "race_id": 166645, "relation": None, "plugins": []}]
    b = battle([fighter(0, 1, 6982, 0), fighter(0, 5, 7577, 8, ibs=True), fighter(1, 3, 166645, 4)])
    result = trial_replay.match_units(src, units, b)
    assert result["problems"] == []
    assert result["companions"][0]["kind"] == "天觉契约" and result["companions"][0]["owner"] == "0:1"


def test_read_report_json_utf16_and_errors(tmp_path):
    msg = {"_cmd": "x", "br": {}}
    data = json.dumps(msg).encode("utf-16")             # Python 的 utf-16 带 BOM
    out = trial_replay.read_report("a.json", data)
    assert out["error"] is not None or out["inspection"] is not None   # 能解码，不报编码错误
    assert "编码" not in (out["error"] or "")
    bad = trial_replay.read_report("b.json", b"\x00\x01not json")
    assert bad["error"] and bad["battles"] == []
    plain = trial_replay.read_report("c.json", b"{\"a\": 1}")
    assert plain["error"] == "没有找到战报"
```

`test_exact_race_wins_over_same_base_alien` 依赖 `_identify_aliens` 的条件（同格、race+1、本体技能有 `alter`、`SPIRIT_COMPANIONS` 声明异灵）；`trial_replay` 需 `from .assemble import SPIRIT_COMPANIONS`（或其实际所在模块）并在模块里以同名暴露，`monkeypatch.setitem` 改的是同一个 dict 对象，`inputs` 里读到的也是它。若 `SPIRIT_COMPANIONS` 键是字符串，测试里同步改成 `"7355"`（先 `grep` 确认键类型）。

- [ ] **Step 3: 运行，确认失败**

Run: `python -m pytest -q tests/sim/test_trial_replay_match.py`
Expected: FAIL（模块不存在）

- [ ] **Step 4: 按上面两段规格实现 `read_report` 与 `match_units`**

- [ ] **Step 5: 运行通过**

Run: `python -m pytest -q tests/sim/test_trial_replay_match.py` → PASS

---

### Task 3: 构建战斗输入与开战初值检查

**Files:**
- Modify: `aoqi_sim/trial_replay.py`
- Test: `tests/sim/test_trial_replay_build.py`

**Interfaces:**
- Consumes: Task 1 `companion_spec`、`summon_spec`；Task 2 `match_units`、`TrialReplayError`；`aoqi_sim.lineup.trial_input`；`aoqi_sim.inputs.skill_book_from_report(src, battle, owner_race)`、`observation_fields`；`aoqi_sim.model.normalize_input`（返回 `(新输入, 警告)`）。
- Produces:
  - `build_input(src, left, right, battle, presets, plugins, handler_races=(), summon_pairs=None, swap=False) -> (inp, match, warnings)`；对号有问题时抛 `TrialReplayError("布阵与战报对不上", match["problems"])`。
  - `initial_check(inp, battle) -> dict`（与 `replay` 检查项同格式：`key/name/checked/matched/skipped/differences`）。
  - `INITIAL_FIELDS = ("max_hp", "hp", "vigour", "shield", "element")`

#### `build_input` 步骤

1. `swap` 为真时交换 `left`、`right` 再调 `trial_input(src, left, right, "精灵试用", presets, plugins, handler_races, summon_pairs)`（这样英雄技、阵型加成、场景按阵营的值都随之交换）。`LineupError` 原样抛出。
2. `match = match_units(src, inp["units"], battle)`；`problems` 非空 → 抛 `TrialReplayError`。
3. 记下开战预测：`predicted[战报uid] = {k: unit["initial"].get(k) for k in ("max_hp","hp","vigour","shield")}` 加 `"element": unit.get("element")`（`initial` 为 None 时各项为 None）。
4. **两阶段改写编号**：先把每个布阵 uid 换成占位串 `"\u0000tr%d" % i`，再把占位串换成战报 uid。递归遍历整个 `inp`（dict 的键和值、list 元素）；字符串 `s == 旧uid` 或 `s.startswith(旧uid + "#")` 时替换前缀。改写后对配对单位设 `fighter_id = 战报 fighter_id`。
5. 伴生单位：对 `match["companions"]` 每项，`owner_spec` 取改写后输入里 uid 为 `owner` 的单位；克隆的 `source_spec` 取 uid 为 `source` 的单位（为 None 时抛 `TrialReplayError`）；异灵/克隆用 `companion_spec(owner_spec, kind, 战报uid, 战报slot, source_spec, virtual_contract)`，天觉用 `summon_spec(owner_spec, 战报uid, 战报slot)`；再设 `fighter_id`、`race_id`、`name` 为战报值，追加进 `inp["units"]`。`CompanionError` → `TrialReplayError`。
6. 每个单位（含伴生）：`unit["initial"] = {"max_hp": f["max_hp"], "hp": f["hp"], "vigour": f["vigour"], "shield": (f.get("raw") or {}).get("shp") or 0}`；`unit["observation"] = observation_fields(f)`。
7. 技能簿：`book = skill_book_from_report(src, battle, {uid: f["race_id"] for uid, f in match["fighters"].items()})`；每单位 `catalog = {skills[k]["id"] for k in ("normal","ultimate") if isinstance(skills.get(k), dict)}`，`unit["skill_book"] = dict(unit.get("skill_book") or {}, **{k: v for k, v in book.get(uid, {}).items() if int(k) not in catalog})`。
8. `inp["sources"]["trial_replay"] = {"initial_predicted": predicted, "match": match["rows"], "swap": swap, "battle_id": battle.get("battle_id")}`；`inp, w = normalize_input(inp)`；返回 `(inp, match, warnings + w)`。

#### `initial_check` 规格

对 `inp["sources"]["trial_replay"]["initial_predicted"]` 中每个单位、每个 `INITIAL_FIELDS` 字段：战报值取 `match` 对应 fighter（`hp/max_hp/vigour`、`raw.shp or 0`、`element` 取 `raw.attr`）；模拟值为 None → `skipped["模拟值缺失"] += 1`；战报值为 None → `skipped["战报缺少该值"] += 1`；否则 `checked += 1`，相等（`element` 按字符串比较）`matched += 1`，不等时 `differences.append({"unit": uid, "field": 字段, "expected": 战报值, "predicted": 模拟值})`。伴生单位不在 `initial_predicted` 里，不检查。返回 `{"key": "initial", "name": "开战初值", ...}`。

- [ ] **Step 1: 写测试 `tests/sim/test_trial_replay_build.py`**

```python
"""试用回放：构建输入、编号改写、开战值与开战初值检查（合成数据）。"""
import pytest

from aoqi_sim import trial_replay
from tests.sim.test_lineup import WB, side, trial_src
from tests.sim.trial_replay_build import battle, fighter

LEFT = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}])
RIGHT = side([{"p": 4, "r": 166645}], {"p4": WB})


def report(**over):
    fs = [fighter(0, 1, 6982, 0, hp=777, max_hp=888, vigour=60), fighter(0, 2, 7577, 8, ics=True),
          fighter(1, 3, 166645, 4, shield=5)]
    return battle(fs)


def test_build_rewrites_uids_and_takes_report_initial():
    inp, match, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, report(), {}, {})
    by = {u["uid"]: u for u in inp["units"]}
    assert sorted(by) == ["0:1", "0:2", "1:3"]
    assert by["0:2"]["relation"]["owner"] == "0:1"
    assert by["0:1"]["fighter_id"] == 1
    assert by["0:1"]["initial"] == {"max_hp": 888, "hp": 777, "vigour": 60, "shield": 0}
    assert by["1:3"]["initial"]["shield"] == 5
    text = repr(inp)
    assert "0:100" not in text and "0:208" not in text and "1:104" not in text


def test_uid_rewrite_is_two_phase():
    # 战报 fighter_id 恰好等于布阵编号：两阶段替换不能串号
    fs = [fighter(0, 208, 6982, 0), fighter(0, 100, 7577, 8, ics=True), fighter(1, 3, 166645, 4)]
    inp, _m, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, battle(fs), {}, {})
    by = {u["uid"]: u for u in inp["units"]}
    assert by["0:208"]["race_id"] == 6982 and by["0:100"]["relation"]["owner"] == "0:208"


def test_swap_builds_with_sides_exchanged():
    fs = [fighter(1, 1, 6982, 0), fighter(1, 2, 7577, 8, ics=True), fighter(0, 3, 166645, 4)]
    inp, _m, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, battle(fs), {}, {}, swap=True)
    assert {u["uid"] for u in inp["units"]} == {"1:1", "1:2", "0:3"}


def test_problems_raise():
    fs = [fighter(0, 1, 6982, 0), fighter(1, 3, 166645, 4)]          # 缺契约
    with pytest.raises(trial_replay.TrialReplayError) as e:
        trial_replay.build_input(trial_src(), LEFT, RIGHT, battle(fs), {}, {})
    assert e.value.details


def test_initial_check_compares_predicted_with_report():
    b = report()
    inp, _m, _w = trial_replay.build_input(trial_src(), LEFT, RIGHT, b, {}, {})
    check = trial_replay.initial_check(inp, b)
    assert check["key"] == "initial" and check["name"] == "开战初值"
    assert check["checked"] >= 3
    diff = [d for d in check["differences"] if d["unit"] == "0:1" and d["field"] == "hp"]
    assert diff and diff[0]["expected"] == 777
    assert set(check) == {"key", "name", "checked", "matched", "skipped", "differences"}
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest -q tests/sim/test_trial_replay_build.py` → FAIL（`build_input` 不存在）

- [ ] **Step 3: 按规格实现 `build_input`、`_rewrite_uids`、`initial_check`**

- [ ] **Step 4: 运行通过并跑全量**

Run: `python -m pytest -q tests/sim/test_trial_replay_build.py tests/sim/test_trial_replay_match.py tests/sim/test_companion_spec.py` → PASS
Run: `python -m pytest -q` → 全部通过

---

### Task 4: 研究保存、重跑与样本导出

**Files:**
- Modify: `aoqi_sim/trial_replay.py`
- Test: `tests/sim/test_trial_replay_study.py`

**Interfaces:**
- Consumes: Task 3 `build_input`、`initial_check`；`aoqi_sim.replay.replay(inp, battle, plugins, handlers=None)`、`summarize(results)`。
- Produces:
  - `class Context`：只是属性容器，字段 `src`、`plugins`、`presets`、`handler_races`、`summon_pairs`、`handlers`（可 None）、`replay`（默认 `replay.replay`，测试可替换）、`code_version`（可调用，返回 `{"commit": str或None, "dirty": bool或None, "reason": str或None}`）。
  - `run_study(base_dir, name, sources, left, right, swap, ctx, parent=None, now=None) -> dict`：`sources` 为 `[{"file": 来源文件名, "battle": 战报对象}]`；返回 `study.json` 的内容（含 `"path"`：相对 `base_dir` 的目录名）。
  - `rerun_study(base_dir, study_name, mode, ctx, name, left=None, right=None, swap=None) -> dict`
  - `list_studies(base_dir) -> list`
  - `load_samples(study_dir) -> list`
  - `filter_samples(samples, actor=None, target=None, skill=None, result=None, crit=None, block=None) -> list`
  - `samples_csv(samples) -> str`（带 BOM）、`samples_jsonl(samples) -> str`
  - `git_version(program_dir, runner=subprocess.run) -> dict`
  - `NAME_RE = re.compile(r"^[一-龥A-Za-z0-9_-]{1,60}$")`

#### `run_study` 规格

1. `name` 不匹配 `NAME_RE` → `TrialReplayError("研究名只允许中文、字母、数字、-、_（1–60 个字符）")`。
2. 目标目录 `base_dir/name`，已存在则依次试 `name-2`、`name-3`…。
3. 先在 `base_dir` 下建临时目录 `.tmp-<目标名>-<8 位随机十六进制>`，所有文件写进去；全部成功后 `os.rename` 为目标目录；任何异常 → `shutil.rmtree` 临时目录后重新抛出。
4. 对第 i 场（从 1 起）：目录名 `"%02d-%s" % (i, 安全化的 battle_id)`（安全化：非 `[0-9A-Za-z_.-]` 换成 `_`）放在 `battles/` 下。
   - `build_input` 抛 `TrialReplayError` / `LineupError` → **整个研究失败**（对号问题必须先修），清理临时目录后抛出，`details` 前加「第 i 场：」。
   - 写 `inspection.json`（`{"status": "found", "capture_complete": True, "battles": [battle]}`）、`input.json`。
   - 调 `ctx.replay(inp, battle, ctx.plugins, handlers=ctx.handlers)`；抛任何异常 → 该场记 `status="运行失败"`、`error="<类型>: <信息>"`，**不写 `replay.json`**，继续下一场。
   - 成功：`r["checks"].append(initial_check(inp, battle))`、`r["input"] = "input.json"`、`r["inspection"] = "inspection.json"`，写 `replay.json`；每条 `damage_samples` 加 `battle_dir`，追加到总样本。
5. 写 `summary.json` = `summarize(成功结果)`，再 `summary["checks"].append(合并后的 initial)`（`checked/matched/skipped` 相加，`differences` 不合并），`summary["failed"] = [{"battle_dir", "error"}]`。
6. 写 `damage-samples.jsonl`（每行一条 JSON，`ensure_ascii=False`）。
7. 写 `study.json`：`{"version": 1, "name": 最终目录名, "created": now 或当前 ISO 时间, "code": ctx.code_version(), "left": left, "right": right, "swap": swap, "scene": "精灵试用", "parent": parent, "battles": [{"dir", "battle_id", "file", "status": "完成"|"运行失败", "error", "match": 对号行}]}`。
8. JSON 一律 `ensure_ascii=False, indent=1`、UTF-8。

#### `rerun_study`

读 `base_dir/study_name/study.json` 与各场 `inspection.json`；`mode == "code"` 用冻结的 `left/right/swap`；`mode == "lineup"` 用传入的 `left/right`（`swap` 为 None 时沿用旧值）；其他 mode → `TrialReplayError`。调 `run_study(..., parent=study_name)`；`file` 字段沿用旧值。

#### 样本筛选与导出

- `filter_samples`：`actor`/`target` 与样本 `actor`/`target` 相等；`skill` 与 `str(skill_id)` 相等；`result`：`"match"` = `skip is None and predicted == actual`，`"mismatch"` = `skip is None and predicted != actual`，`"skip"` = `skip is not None`；`crit`/`block` 为 `"1"`/`"0"` 时比较布尔。参数为 None 或空串时不筛。
- CSV 列顺序：`场次, 记录号, 大回合, 攻方, 攻方种族, 受击方, 受击方种族, 技能, 技能类别, 段号, 段数, 暴击, 格挡, 截断, 战报值, 预测值, 比值, 差值, 区间下限, 区间上限, 跳过原因, 备注`，其后是所有样本 `components` 键的并集（排序）列名 `乘区:<键>`。对应字段：`battle_dir, action_index, round, actor_name 或 actor, actor_race, target_name 或 target, target_race, skill_id, skill_kind, segment, segments, critical, block, capped, actual, predicted, actual/predicted（预测为 0 或 None 时空，保留 4 位小数）, actual-predicted（预测为 None 时空）, range[0], range[1], skip, "；".join(notes)`。值为 dict/list 时 `json.dumps(ensure_ascii=False)`；布尔写「是/否」；None 写空。用 `csv.writer`（自动按 RFC 4180 转义），换行 `\r\n`，开头 `﻿`。
- `samples_jsonl`：每条一行，`ensure_ascii=False`。

#### `git_version`

`runner(["git", "rev-parse", "HEAD"], cwd=program_dir, capture_output=True, text=True, timeout=5)` 与 `["git", "status", "--porcelain"]`；返回码非 0 或抛异常 → `{"commit": None, "dirty": None, "reason": "取不到代码版本：<原因>"}`。

#### `list_studies`

扫描 `base_dir` 下不以 `.`、`_` 开头且含 `study.json` 的目录；每项 `{"name", "created", "battles": 场数, "failed": 失败场数, "code", "parent", "rate": {"matched", "checked"}}`（`rate` 由 `summary.json` 全部检查项相加，读不到时为 None）；按 `created` 倒序。

- [ ] **Step 1: 写测试 `tests/sim/test_trial_replay_study.py`**

```python
"""试用回放研究：保存、失败隔离、重跑、样本导出（合成数据，替换 replay）。"""
import csv
import io
import json
import os

import pytest

from aoqi_sim import trial_replay
from tests.sim.test_lineup import WB, side, trial_src
from tests.sim.trial_replay_build import battle, fighter

LEFT = side([{"p": 0, "r": 6982}])
RIGHT = side([{"p": 4, "r": 166645}], {"p4": WB})


def ok_battle(bid):
    return battle([fighter(0, 1, 6982, 0), fighter(1, 3, 166645, 4)], battle_id=bid)


def fake_replay(inp, b, plugins, handlers=None):
    if b["battle_id"] == "boom":
        raise RuntimeError("故意失败")
    return {"battle_id": b["battle_id"],
            "checks": [{"key": "target", "name": "选目标", "checked": 2, "matched": 1, "skipped": {},
                        "differences": []}],
            "damage_samples": [{"action_index": 0, "actor": "0:1", "target": "1:3", "skill_id": 1,
                                "actual": 10, "predicted": 10, "skip": None, "critical": False,
                                "block": False, "notes": [], "components": {"攻防差": 5}}],
            "unexplained_count": 0}


def ctx():
    c = trial_replay.Context()
    c.src, c.plugins, c.presets, c.handler_races, c.summon_pairs, c.handlers = trial_src(), {}, {}, (), None, None
    c.replay = fake_replay
    c.code_version = lambda: {"commit": "abc", "dirty": False, "reason": None}
    return c


def sources(*ids):
    return [{"file": "%s.json" % i, "battle": ok_battle(i)} for i in ids]


def test_run_study_layout_and_isolation(tmp_path):
    study = trial_replay.run_study(str(tmp_path), "研究1", sources("a", "boom", "c"), LEFT, RIGHT, False, ctx())
    root = tmp_path / "研究1"
    assert study["name"] == "研究1"
    assert [b["status"] for b in study["battles"]] == ["完成", "运行失败", "完成"]
    assert (root / "battles" / "01-a" / "replay.json").is_file()
    assert not (root / "battles" / "02-boom" / "replay.json").exists()
    r = json.loads((root / "battles" / "01-a" / "replay.json").read_text("utf-8"))
    assert r["checks"][-1]["key"] == "initial" and r["input"] == "input.json"
    summary = json.loads((root / "summary.json").read_text("utf-8"))
    assert summary["failed"][0]["battle_dir"] == "02-boom"
    assert any(c["key"] == "initial" for c in summary["checks"])
    lines = (root / "damage-samples.jsonl").read_text("utf-8").splitlines()
    assert len(lines) == 2 and json.loads(lines[0])["battle_dir"] == "01-a"
    assert not [p for p in os.listdir(tmp_path) if p.startswith(".tmp")]


def test_same_name_gets_suffix_and_bad_name(tmp_path):
    trial_replay.run_study(str(tmp_path), "x", sources("a"), LEFT, RIGHT, False, ctx())
    second = trial_replay.run_study(str(tmp_path), "x", sources("a"), LEFT, RIGHT, False, ctx())
    assert second["name"] == "x-2"
    with pytest.raises(trial_replay.TrialReplayError):
        trial_replay.run_study(str(tmp_path), "../逃逸", sources("a"), LEFT, RIGHT, False, ctx())


def test_match_problem_fails_whole_study_and_cleans(tmp_path):
    bad = [{"file": "b.json", "battle": battle([fighter(0, 1, 6982, 5), fighter(1, 3, 166645, 4)])}]
    with pytest.raises(trial_replay.TrialReplayError) as e:
        trial_replay.run_study(str(tmp_path), "坏", bad, LEFT, RIGHT, False, ctx())
    assert e.value.details[0].startswith("第 1 场")
    assert os.listdir(tmp_path) == []


def test_rerun_modes(tmp_path):
    trial_replay.run_study(str(tmp_path), "原", sources("a"), LEFT, RIGHT, False, ctx())
    again = trial_replay.rerun_study(str(tmp_path), "原", "code", ctx(), "重跑")
    assert again["parent"] == "原" and again["left"] == LEFT
    right2 = side([{"p": 4, "r": 166645}], {"p4": WB}, affix=3)
    changed = trial_replay.rerun_study(str(tmp_path), "原", "lineup", ctx(), "换阵", left=LEFT, right=right2)
    assert changed["right"]["affix"] == 3
    with pytest.raises(trial_replay.TrialReplayError):
        trial_replay.rerun_study(str(tmp_path), "原", "别的", ctx(), "y")
    names = [s["name"] for s in trial_replay.list_studies(str(tmp_path))]
    assert set(names) == {"原", "重跑", "换阵"}


def test_filter_and_csv():
    samples = [{"battle_dir": "01-a", "actor": "0:1", "target": "1:3", "skill_id": 1, "actual": 10,
                "predicted": 10, "skip": None, "critical": True, "block": False, "notes": ["甲"],
                "components": {"攻防差": 5}},
               {"battle_dir": "01-a", "actor": "0:1", "target": "1:3", "skill_id": 2, "actual": 9,
                "predicted": 10, "skip": None, "critical": False, "block": False, "notes": [],
                "components": {"暴击": 2}},
               {"battle_dir": "01-a", "actor": "1:3", "target": "0:1", "skill_id": 1, "actual": 3,
                "predicted": None, "skip": "缺少面板", "critical": False, "block": False, "notes": [],
                "components": None}]
    f = trial_replay.filter_samples
    assert len(f(samples, result="match")) == 1 and len(f(samples, result="mismatch")) == 1
    assert len(f(samples, result="skip")) == 1 and len(f(samples, crit="1")) == 1
    assert len(f(samples, actor="0:1", skill="2")) == 1
    text = trial_replay.samples_csv(samples)
    assert text.startswith("﻿")
    rows = list(csv.reader(io.StringIO(text[1:])))
    assert rows[0][-2:] == ["乘区:攻防差", "乘区:暴击"] or rows[0][-2:] == ["乘区:暴击", "乘区:攻防差"]
    assert rows[1][rows[0].index("暴击")] == "是"
    assert rows[3][rows[0].index("比值")] == ""


def test_git_version_failure():
    def boom(*a, **k):
        raise OSError("没有 git")
    v = trial_replay.git_version(".", runner=boom)
    assert v["commit"] is None and "没有 git" in v["reason"]
```

- [ ] **Step 2: 运行确认失败**

Run: `python -m pytest -q tests/sim/test_trial_replay_study.py` → FAIL

- [ ] **Step 3: 按规格实现**

- [ ] **Step 4: 运行通过 + 全量**

Run: `python -m pytest -q tests/sim/test_trial_replay_study.py` → PASS；`python -m pytest -q` → 全部通过

---

### Task 5: 网页接口

**Files:**
- Modify: `aoqi_sim/webserver.py`
- Test: `tests/sim/test_trial_replay_api.py`

**Interfaces:**
- Consumes: Task 2/4 的 `read_report`、`run_study`、`rerun_study`、`list_studies`、`load_samples`、`filter_samples`、`samples_csv`、`samples_jsonl`、`git_version`、`Context`；`SimContext`（`src()`、`plugins()`、`presets()`、`handler_races()`、`summon_pairs()`、`capture_dir`、`files()`）。
- Produces（全部返回 JSON，错误走现有 `_fail` 映射：`WebDataError`→400、`NotFound`→404、`SimUnavailable`→503）：

| 方法 路径 | 请求 | 响应 |
|---|---|---|
| POST `/api/trial-replay/inspect` | `{"files": [{"name", "data": base64}], "captures": [文件名]}`（两者至少一个，合计 ≤ 20） | `{"token", "files": [{"name", "error", "battles": [{"key": "<文件序号>:<场序号>", "index", "battle_id", "units", "records", "selectable", "reason"}]}]}` |
| POST `/api/trial-replay/match` | `{"token", "keys": [...], "left", "right", "swap": bool}` | `{"battles": [{"key", "battle_id", "rows", "problems", "error"}]}`（`LineupError` 放进 `error` 与 `problems`，不报 400） |
| POST `/api/trial-replay/run` | 同 match + `"name"` | `{"study": study.json 内容, "path": "sim/web/trial-replays/<名>"}`；对号问题 → 400，`details` 为问题列表 |
| POST `/api/trial-replay/rerun` | `{"study": 研究名, "mode", "name", "left"?, "right"?, "swap"?}` | 同 run |
| GET `/api/trial-replays` | — | `{"studies": list_studies(...)}` |
| GET `/api/trial-replay/samples` | `study`、`format`=`json`/`csv`/`jsonl`、筛选参数 `actor/target/skill/result/crit/block` | `json`：`{"samples": [...]}`；`csv`/`jsonl`：直接返回文件（`Content-Type` 分别为 `text/csv; charset=utf-8`、`application/x-ndjson; charset=utf-8`，`Content-Disposition: attachment; filename*=UTF-8''<研究名>-samples.<ext>`） |

实现要点：

- 常量：`UPLOAD_LIMIT = 32 * 1024 * 1024`、`UPLOAD_FILES = 20`、`STAGING_TTL = 86400`、研究根 `webdata.resolve(root, "sim/web/trial-replays")`（不存在时创建）、暂存根 `<研究根>/_staging`。
- `_read_body(self, limit=POST_LIMIT)`：给现有方法加 `limit` 参数，`do_POST` 对 `/api/trial-replay/inspect` 传 `UPLOAD_LIMIT`，其余不变。超限时的「先读掉」上限改为 `limit * 8` 以内照旧。
- 令牌：`secrets.token_hex(16)`；接口只接受 `re.fullmatch(r"[0-9a-f]{32}", token)`，否则 400「暂存令牌无效」；目录不存在 → 404「暂存已过期，请重新导入」。
- inspect：每个文件原始字节写 `_staging/<令牌>/f<i>.bin`，`read_report` 结果的 `inspection` 写 `_staging/<令牌>/i<i>.json`，文件名列表写 `meta.json`；`captures` 的文件名校验与 `_opponent_messages` 相同（不含 `/`、`\`、以 `.pcapng` 结尾，在 `sim.capture_dir/capture/` 下）；base64 解码失败 → 该文件 `error="文件内容不是合法的 base64"`。`skill_execute` 取 `sim.src().get("skill_execute")`。
- match/run：按 `keys` 读暂存里对应的检查结果与第 index 场；该场不可选 → 400「第 X 场不可用：<原因>」。
- run 成功后删除该令牌暂存目录。
- 服务启动时（`make_server`/`serve` 创建处理器之前）删除 `_staging` 下修改时间早于 `STAGING_TTL` 的子目录。
- `Context` 从 `SimContext` 填：`src/plugins/presets/handler_races/summon_pairs`，`code_version = lambda: git_version(program_dir)`。
- samples：`study` 必须是 `list_studies` 里存在的名字（防越界）。

- [ ] **Step 1: 写测试 `tests/sim/test_trial_replay_api.py`**

参照现有接口测试的起服务方式（先 `grep -ln "make_server\|SimContext(" tests/sim/*.py` 找一个现成的测试，照它用临时 `root` 与假 `loader` 起服务、发请求）。用例：

```python
# 每个用例的断言要点（代码按现有接口测试的 helper 风格写全）：
# 1. inspect：上传 1 个合成 My JSON（用 tests/sim/trial_replay_build 的单位拼一份 inspect_messages 能识别的消息；
#    若构造完整 br 太繁琐，monkeypatch trial_replay.read_report 返回固定结果）→ 200，token 为 32 位十六进制，
#    files[0].battles[0].key == "0:1"
# 2. inspect：超过 20 个文件 → 400；非法 base64 → 该文件 error 含「base64」
# 3. inspect 请求体 2 MB → 200（不被 1 MB 限制拒绝）；同样 2 MB 发到 /api/lineups → 400「请求体过大」
# 4. match：令牌 "../x" → 400「暂存令牌无效」；合法但不存在的令牌 → 404
# 5. run：对号问题 → 400 且 details 非空；成功 → 研究目录在 <root>/sim/web/trial-replays/ 下、暂存目录已删
# 6. GET /api/trial-replays 列出刚建的研究；GET samples format=csv 返回以 BOM 开头的正文、
#    Content-Disposition 含 attachment；study=../.. → 400 或 404
# 7. 启动时清理：预先在 _staging 下建一个 mtime 设为 2 天前的目录（os.utime），起服务后该目录不存在
```

- [ ] **Step 2: 运行确认失败** — `python -m pytest -q tests/sim/test_trial_replay_api.py` → FAIL
- [ ] **Step 3: 实现接口**
- [ ] **Step 4: 运行通过 + 全量** — `python -m pytest -q` → 全部通过

---

### Task 6: 前端

**Files:**
- Create: `web/js/trial-replay/home.js`（`#/trial-replay`：向导 + 研究列表）
- Create: `web/js/trial-replay/study.js`（`#/trial-replay/study?name=…&tab=summary|battle|samples&battle=<目录>`）
- Create: `web/js/trial-replay/samples.js`（纯函数 + 表格渲染）
- Create: `web/js/trial-replay/samples.selftest.mjs`
- Modify: `web/js/main.js`（`PAGES` 加 `"trial-replay"`、`"trial-replay/study"`）、`web/js/api.js`（新接口封装）、`web/js/runs.js`（首页加「▶ 试用回放」链接，放在现有「▶ 试用模拟」旁边；用 `grep -n "试用模拟" web/js/runs.js` 定位）、`web/app.css`（只加新类名，不改旧样式）
- Test: `tests/sim/test_trial_replay_frontend.py`（用 `subprocess` 跑 `node web/js/trial-replay/samples.selftest.mjs`，参照 `tests/sim/test_fifth_reverify_frontend.py` 的写法；没有 node 时 `pytest.skip`）

**Interfaces:**
- Consumes: Task 5 接口；`overview.render(c, params)`（需要 `params.get("run")`，传 `new URLSearchParams({run: "sim/web/trial-replays/<名>/battles"})`）；`replay.mountReplay(c, data, options)` 与 `api.replay(path)`（path = `sim/web/trial-replays/<名>/battles/<场目录>`）；`compare.render(c, params)`（`a`/`b` 为两个研究的 `.../battles` 路径）；`api.lineups()`。
- Produces（`samples.js` 导出的纯函数）：
  - `filterSamples(samples, f)`：`f = {actor, target, skill, result, crit, block}`，语义与 Task 4 `filter_samples` 完全相同。
  - `pageOf(rows, page, size = 2000)` → `{rows, page, pages}`（page 从 1 起，越界夹到合法范围）。
  - `exportQuery(name, format, f)` → 下载地址字符串（空筛选项不写进查询串）。
  - `sampleRow(s)` → 表格一行的单元格数组（列顺序同 Task 4 CSV 前 22 列；比值保留 4 位）。

页面行为：

- **home.js**：
  - 第 1 步：`<input type="file" multiple accept=".json,.pcapng">`（读成 base64，`FileReader.readAsDataURL` 去掉前缀）+ 抓包多选（`api.captures()`）→ 「读取」调 inspect；表格列出每个文件、每场（battle_id、单位数、记录数），可选的场次带复选框，不可选的显示 `reason`/`error`。
  - 第 2 步：左右阵下拉，选项是 `api.lineups()` 的 `left[i]`/`right[i]`（`null` 显示「空槽 i+1」且不可选），「交换左右」复选框，「检查对号」调 match，每场一张对号表（状态列按 一致/伴生/缺少/多余/冲突 着色），有问题时显示问题清单 + 链接 `#/sim/edit?side=0`/`side=1`，「运行」按钮禁用。
  - 第 3 步：研究名输入（默认 `YYYYMMDD-HHMM`），「运行」调 run，成功跳到研究页。
  - 已有研究列表：名称、场数（失败数）、创建时间、代码版本（`dirty` 为真时加「含未提交改动」）、总一致率；操作：查看、用当前代码重跑（调 rerun mode=code，研究名默认 `<原名>-重跑`）、换布阵重跑（弹出同第 2 步的左右下拉后调 rerun mode=lineup）、对比（选另一个研究后跳 `#/compare?a=…&b=…`）。
- **study.js**：顶部研究名、代码版本、父研究链接、失败场次与原因；三个标签：
  - 汇总：新建容器调 `overview.render(box, new URLSearchParams({run: base + "/battles"}))`；
  - 单场：场次下拉，`mountReplay(box, await api.replay(base + "/battles/" + dir), {title: dir})`，上方单独列出该场 `checks` 里 `key === "initial"` 的 `differences`（单位、字段、战报值、模拟值）；
  - 伤害样本：`api.trialSamples(name)`（format=json）取全部样本，筛选控件（攻方、受击方、技能下拉由样本去重生成；结果、暴击、格挡下拉），表格分页（每页 2000），点行展开 `components` 键值表并给「打开该场」链接 `#/trial-replay/study?name=…&tab=battle&battle=<battle_dir>`，导出按钮用 `exportQuery` 生成的地址（`<a href download>`）。
- 所有切换都在本视图自己的容器内完成，异步返回后检查容器仍在文档中再渲染（参照 `main.js` 的过期视图处理）。

- [ ] **Step 1: 写 `samples.selftest.mjs`**

```js
// 试用回放样本表纯函数自检：node web/js/trial-replay/samples.selftest.mjs
import { filterSamples, pageOf, exportQuery, sampleRow } from "./samples.js";

let failed = 0;
const eq = (a, b, msg) => { if (JSON.stringify(a) !== JSON.stringify(b)) { failed++; console.error("失败：" + msg, a, b); } };

const S = [
  { battle_dir: "01-a", actor: "0:1", target: "1:3", skill_id: 1, actual: 10, predicted: 10, skip: null, critical: true, block: false },
  { battle_dir: "01-a", actor: "0:1", target: "1:3", skill_id: 2, actual: 9, predicted: 10, skip: null, critical: false, block: false },
  { battle_dir: "01-a", actor: "1:3", target: "0:1", skill_id: 1, actual: 3, predicted: null, skip: "缺少面板", critical: false, block: true },
];
eq(filterSamples(S, { result: "match" }).length, 1, "一致");
eq(filterSamples(S, { result: "mismatch" }).length, 1, "不一致");
eq(filterSamples(S, { result: "skip" }).length, 1, "跳过");
eq(filterSamples(S, { block: "1" }).length, 1, "格挡");
eq(filterSamples(S, { actor: "0:1", skill: "2" }).length, 1, "攻方 + 技能");
eq(filterSamples(S, {}).length, 3, "空筛选");
const many = Array.from({ length: 4500 }, (_, i) => i);
eq(pageOf(many, 3).rows.length, 500, "末页条数");
eq(pageOf(many, 99).page, 3, "越界夹回");
eq(pageOf([], 1).pages, 1, "空表一页");
eq(exportQuery("研究1", "csv", { actor: "0:1", skill: "" }),
   "/api/trial-replay/samples?study=" + encodeURIComponent("研究1") + "&format=csv&actor=0%3A1", "导出地址");
eq(sampleRow(S[1])[16], "0.9000", "比值");
eq(sampleRow(S[2])[16], "", "无预测时比值为空");

if (failed) { console.error("自检失败 " + failed + " 项"); process.exit(1); }
console.log("试用回放样本表自检通过");
```

（`sampleRow` 下标 16 = 第 17 列「比值」，列顺序见 Task 4。）

- [ ] **Step 2: 运行确认失败** — `node web/js/trial-replay/samples.selftest.mjs` → 报错（模块不存在）
- [ ] **Step 3: 实现 `samples.js`，再实现 `home.js`、`study.js` 与路由、api、首页入口、样式**
- [ ] **Step 4: 自检与测试通过**

Run: `node web/js/trial-replay/samples.selftest.mjs` → 「试用回放样本表自检通过」
Run: `node tools/frontend_selftest.js` → 通过（旧自检不受影响）
Run: `python -m pytest -q` → 全部通过

---

### Task 7: 真实数据交叉核对与浏览器验收（Claude 执行）

**Files:**
- Create: `docs/research/2026-10-1x-试用回放研究-验收.md`

- [ ] **Step 1: 回归不变**：`python tools/trial_regress.py . <输出> --inputs <最新输入目录>`，逐点相等 2550/3406、含区间 3325/3406。
- [ ] **Step 2: 交叉核对**：从 89 场挑能用布阵存档完整表达的场次（至少普通单体、多段、异灵、克隆各一类），在布阵器里配好阵容建研究；与 `from-report --trial` 同场的 `replay` 结果逐检查模块比较 `checked`/`matched`，不一致逐条写原因。
- [ ] **Step 3: 浏览器流程**：用 `output/精灵试用/10-09/双秩序.json`、`双秩序-都活.json`、`A2.json` 建研究 → 汇总 → 单场 → 样本筛选 → CSV 导出用 Excel 打开 → 用当前代码重跑 → 两份研究对比；记录截图位置与发现。
- [ ] **Step 4: 写验收文档并更新 `CLAUDE.md` 的入口说明（`web_main.py` 一条下补「试用回放」）后提交。**
