# 试用模拟器第 1 批（后端 + 接口）实现计划

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.
>
> **本计划的执行者是 DeepSeek Harness**：按任务顺序做；每个任务做完跑该任务的测试和全量测试；**不要提交**（模板里的 commit 步骤一律改为「跑测试」）；全部完成后汇报改动清单、测试结果、与计划不一致处、已知未完成项。

**Goal:** 让本地服务能把「试用布阵 / PVP 阵型代码 + 对手抓包」变成战斗输入，批量运行引擎并返回统计，供第 2 批前端调用。

**Architecture:** 新增纯函数模块 `aoqi_sim/lineup.py`（布阵 → 战斗输入、对手消息 → 敌方阵容、校验）与 `aoqi_sim/batch.py`（批量运行、统计）；`aoqi_client/formation_code.py` 加 `encode`；`aoqi_sim/inputs._apply_formation_code` 加 `team` 参数；`aoqi_sim/opponents.opponents_from_pcap` 加 `port` 参数；`aoqi_sim/webserver.py` 增加模拟相关接口（资源懒加载并常驻）。前端不在本批。

**Tech Stack:** Python 3.8 标准库、pytest；沿用仓库现有的 `aoqi_client`/`aoqi_sim` 模块。

**Spec:** `docs/superpowers/specs/2026-10-09-trial-simulator-design.md`（第三节「布阵」的数据结构以 2026-10-09 修正后的版本为准：一方阵容 = 阵型代码解码结构 `formation` + `extras`）

## Global Constraints

- 只用 Python 标准库；不引入第三方库；不访问外网（测试一律用合成数据，不调用 `fetch_all`）。
- 兼容 **Python 3.8**：不用 `list[int]` 这类运行时泛型注解，不用 `match`，不用 `str.removeprefix`。
- 代码注释、日志、报错一律**简体中文**。
- **禁止读取 `capture/`、`output/`；不联网；不要 git 提交。** 只在分配的工作树里改。
- 服务只监听 `127.0.0.1`；新增写入只能落在 `<root>/sim/web/` 下（root 即 `--root`，默认 `output`）。
- 测试命令：`PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider`（`tests/client` 偶发 Windows access violation，重跑即可）。
- 不改引擎（`engine.py`、`effects.py`、`rules/`、`replay.py` 等）的行为；本批只动本计划列出的文件。

## Review Focus

1. **阵容里引用了图鉴不存在、或没有养成模板 5 的 raceId**（例如前端传了皮肤号、或非灵初精灵）→ 400 + 中文原因指出哪一格，不能抛 Python 异常变 500。→ Task 4 `test_side_units_rejects_unknown_race_and_missing_template`。
2. **白板面板缺字段 / 是字符串 / 超范围、或一方放了 2 只白板** → 校验错误列出全部问题。→ Task 5 `test_validate_whiteboard_errors_listed`。
3. **抓包里没有对手消息，或指定的对手 UID 不在里面** → 400「抓包中没有对手阵容（16_24_F/16_6_11）」，不是空阵容静默开打。→ Task 2 `test_lineup_from_opponent_missing_uid` 与 Task 9 接口测试。
4. **批量运行中某一场引擎抛异常** → 该场记 `error`，其他场照跑，汇总只算成功场。→ Task 8 `test_run_batch_isolates_failures`。
5. **POST 请求体不是 JSON、过大、或 `n` 超出 1–200** → 400 中文原因，不写任何文件。→ Task 10 `test_simulate_rejects_bad_body`。

---

## 文件结构

| 文件 | 职责 |
|---|---|
| `aoqi_client/formation_code.py`（改） | 新增 `encode(decoded) -> str` |
| `aoqi_sim/opponents.py`（改） | `opponents_from_pcap(path, port=8000)` |
| `aoqi_sim/inputs.py`（改） | `_apply_formation_code(..., team=0)` 去掉写死的阵营 0 |
| `aoqi_sim/lineup.py`（新） | `WHITEBOARD_RACE`、`LineupError`、`side_units`、`validate_side`、`trial_input`、`lineup_from_opponent`、`pvp_input` |
| `aoqi_sim/batch.py`（新） | `run_batch`、`summarize_units` |
| `aoqi_sim/webserver.py`（改） | `SimContext`（资源懒加载）+ 模拟相关接口 |
| `web_main.py`（改） | `--port-game`、`--cache` 参数 |
| `tests/client/test_formation_code.py`（改） | `encode` 往返 |
| `tests/sim/test_lineup.py`、`tests/sim/test_batch.py`（新） | 新模块测试 |
| `tests/sim/test_opponents.py`、`tests/sim/test_inputs.py`、`tests/sim/test_webserver.py`（改） | 追加测试 |

---

### Task 1: 阵型代码编码 `encode`

**Files:**
- Modify: `aoqi_client/formation_code.py`（在 `decode` 之后新增）
- Test: `tests/client/test_formation_code.py`（追加）

**Interfaces:**
- Produces: `encode(decoded: dict) -> str`：`decode(encode(d)) == d`（对 `decode` 能产生的任意结构）；输出 `"AQ" + base64(紧凑文本，带 = 填充) + "LEGEND"`，与游戏导出的写法一致。

- [ ] **Step 1: 写失败测试**（追加到 `tests/client/test_formation_code.py`）

```python
from aoqi_client.formation_code import encode


@pytest.mark.parametrize("code", [CODE1, CODE2])
def test_encode_round_trips_real_codes(code):
    d = decode(code)
    assert decode(encode(d)) == d


def test_encode_matches_compact_text_and_padding():
    d = {"v": 0, "ps": [{"p": 0, "r": 7403}, {"p": 6, "r": 6506, "ar": 1, "a": {"p": 8, "r": 6486}}],
         "sc": {"h": {"i": 306486}, "ts": {"s": [{"s": [{"p": 4, "i": 0}], "i": 506496}]}}, "a": 1, "i": 17}
    code = encode(d)
    assert code.startswith("AQ") and code.endswith("LEGEND")
    body = code[2:-6]
    assert len(body) % 4 == 0                      # 保留 = 填充，与游戏导出一致
    assert base64.b64decode(body).decode("ascii") == (
        "{v0ps[{p0r7403}{p6r6506ar1a{p8r6486}}]sc{h{i306486}ts{s[{s[{p4i0}]i506496}]}}a1i17}")


@pytest.mark.parametrize("bad", [{"ps": "x"}, {"Ab": 1}, {"ps": [1.5]}, {"ps": [True]}, [], {"ps": [[1, 2]]}])
def test_encode_rejects_unencodable(bad):
    with pytest.raises(FormationCodeError):
        encode(bad)
```

说明：数组里两个相邻整数在紧凑文本里会粘在一起（`[12]` 解不回 `[1, 2]`），所以数组只允许对象元素；键只允许小写字母；布尔、浮点不允许。

- [ ] **Step 2: 跑测试确认失败**

Run: `PYTHONUTF8=1 python -m pytest -q -p no:cacheprovider tests/client/test_formation_code.py`
Expected: 新增测试 FAIL（`ImportError: cannot import name 'encode'`）

- [ ] **Step 3: 实现**（在 `decode` 函数后面）

```python
def _compact(value, where="代码"):
    """dict/list/int → 紧凑文本；数组只允许对象元素（相邻整数会粘连，解不回来）。"""
    if isinstance(value, bool) or isinstance(value, float):
        raise FormationCodeError("%s里有无法编码的值 %r" % (where, value))
    if isinstance(value, int):
        return str(value)
    if isinstance(value, dict):
        parts = []
        for key, item in value.items():
            if not isinstance(key, str) or not _KEY.fullmatch(key):
                raise FormationCodeError("%s里的键 %r 只能由小写字母组成" % (where, key))
            parts.append(key + _compact(item, "%s.%s" % (where, key)))
        return "{" + "".join(parts) + "}"
    if isinstance(value, list):
        for item in value:
            if not isinstance(item, dict):
                raise FormationCodeError("%s的数组元素必须是对象（相邻整数无法区分）" % where)
        return "[" + "".join(_compact(item, where) for item in value) + "]"
    raise FormationCodeError("%s里有无法编码的值 %r" % (where, value))


def encode(decoded):
    """解析后的 dict → 阵型代码（AQ + Base64(紧凑文本) + LEGEND），是 decode 的逆运算。"""
    if not isinstance(decoded, dict):
        raise FormationCodeError("阵型代码的顶层必须是对象")
    text = _compact(decoded)
    return PREFIX + base64.b64encode(text.encode("ascii")).decode("ascii") + SUFFIX
```

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 2: 对手抓包端口参数与 `lineup_from_opponent`

**Files:**
- Modify: `aoqi_sim/opponents.py:40`（`opponents_from_pcap` 加 `port=8000`）
- Create: `aoqi_sim/lineup.py`（本任务先写常量、`LineupError`、`lineup_from_opponent`）
- Test: `tests/sim/test_opponents.py`（追加端口测试）、`tests/sim/test_lineup.py`（新建）

**Interfaces:**
- Consumes: `aoqi_sim.sources.panel_from_raw(src, raw)`、`aoqi_sim.inputs`：`_panel_keys`、`_dictionary_element`、`skill_entry`、`uid_of`（从 `aoqi_sim.model`）、`_progression_codes`、`_number`
- Produces:
  - `opponents_from_pcap(path, port=8000) -> {uid: {"uid","name","cf","records"}}`
  - `class LineupError(ValueError)`：`details` 属性是中文原因列表
  - `lineup_from_opponent(src, opponent) -> (formation: dict, units: list, progressions: dict, extra: dict, warnings: list)`：
    `formation` 是阵型代码同构结构（`ps`、`sc`），供前端只读展示；`units` 是阵营 1 的单位（未装配插件）；`progressions` `{uid: 三类编码}`；`extra = {"affix": addpi 或 0, "hero_skill": hs 或 None, "psychic_skill": pcs 或 None, "element_skill": (技能号, 目标 uid) 或 None}`

对手消息结构（已用真实抓包核对，见规格第三节）：`cf.ps` 9 项 `#` 分隔的记录号，第 i 项 = i 号格，0 为空；`cf.hs` 英雄技；`cf.pcs` 生效通灵技；`cf.tsd` 元能技，形如 `507396&2269:0$`（`&` 前技能号，后面是 `记录号:…$`）；`cf.addpi` 阵型加成 0–9；`records[id]` 原始记录，`sepi` 指向契约精灵记录（契约精灵在 `ps` 里有自己的格子），`cepi` 指向同格附属精灵（神使/书灵，不在 `ps` 里）；`-1` 表示无。

- [ ] **Step 1: 写失败测试**

`tests/sim/test_opponents.py` 追加：

```python
def test_opponents_from_pcap_uses_given_port(tmp_path, monkeypatch):
    import aoqi_sim.opponents as mod
    seen = []
    monkeypatch.setattr(mod, "server_streams", lambda data, port=8000: seen.append(port) or [])
    path = tmp_path / "x.pcapng"
    path.write_bytes(b"")
    assert mod.opponents_from_pcap(str(path), port=8001) == {}
    assert seen == [8001]
```

新建 `tests/sim/test_lineup.py`：

```python
"""试用模拟器：布阵 → 战斗输入（合成数据）。"""
import copy

import pytest

from aoqi_sim import lineup
from aoqi_sim.lineup import LineupError
from tests.sim.test_trial_mode import RECIPE, src_stub


def opp_src():
    src = src_stub()
    src["dictionary"] = {"6982": {"groupRaceId": 0, "attributes": "22", "job": "21", "orgName": "[灵初]甲",
                                  "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None},
                         "7577": {"groupRaceId": 0, "attributes": "23", "job": "32", "orgName": "[灵初]乙",
                                  "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None}}
    src["base"][7577] = copy.deepcopy(src["base"][6982])
    return src


def raw(iid, race=6982, **extra):
    record = {"id": iid, "r": race, "lv": 120, "ip": "120#0#0#0#0#0#0#120#100#100#100#100",
              "shenjue": "1042#1#12|8:7", "sgs": "66:8:66", "astrolabe": "", "badge": "",
              "sepi": -1, "cepi": -1, "srpi": -1}
    record.update(extra)
    return record


def opponent(ps, records, **cf):
    base = {"ps": ps, "hs": 0, "pcs": 0, "tsd": "", "addpi": 2}
    base.update(cf)
    return {"uid": 77, "name": "合成对手", "cf": base, "records": {r["id"]: r for r in records}}


def test_lineup_from_opponent_slots_relations_and_extra():
    opp = opponent("11#0#0#0#0#0#0#0#12",
                   [raw(11, sepi=12), raw(12, race=7577, srpi=11), raw(13, race=7577)],
                   hs=306486, pcs=806477, tsd="507396&12:0$")
    opp["records"][11]["cepi"] = 13
    formation, units, progressions, extra, warnings = lineup.lineup_from_opponent(opp_src(), opp)
    by_uid = {u["uid"]: u for u in units}
    assert sorted(by_uid) == ["1:11", "1:12", "1:13"]
    assert by_uid["1:11"]["slot"] == 0 and by_uid["1:12"]["slot"] == 8 and by_uid["1:13"]["slot"] == 0
    assert by_uid["1:12"]["relation"] == {"kind": "契约", "owner": "1:11"}
    assert by_uid["1:13"]["relation"] == {"kind": "神使", "owner": "1:11"}
    assert by_uid["1:11"]["panel"]["生命"] > 0 and by_uid["1:11"]["initial"] is None
    assert set(progressions) == {"1:11", "1:12", "1:13"}
    assert extra == {"affix": 2, "hero_skill": 306486, "psychic_skill": 806477,
                     "element_skill": (507396, "1:12")}
    assert formation["ps"] == [{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 7577}},
                               {"p": 8, "r": 7577}]
    assert formation["sc"]["h"] == {"i": 306486}


def test_lineup_from_opponent_bad_ps():
    with pytest.raises(LineupError):
        lineup.lineup_from_opponent(opp_src(), opponent("11#0", [raw(11)]))


def test_lineup_from_opponent_missing_record_is_warning():
    formation, units, _p, _e, warnings = lineup.lineup_from_opponent(
        opp_src(), opponent("11#0#0#0#0#0#0#0#99", [raw(11)]))
    assert [u["uid"] for u in units] == ["1:11"]
    assert any("99" in w for w in warnings)
```

说明：主精灵的契约精灵在 `ps` 里有自己的格子（例中 8 号格），在 `formation.ps` 里仍作为独立条目出现（游戏导出的代码也这样，契约关系体现在单位 `relation` 上）；`cepi` 附属精灵与主人同格，写成主人条目的 `ar: 2, a: {...}`。

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**

`aoqi_sim/opponents.py`：

```python
def opponents_from_pcap(path, port=8000):
    """读取 pcapng 下行流中的对手阵容消息；帧解码策略与 pcap_pets 一致。port 是游戏服务器端口（2026-10-09 起为 8001）。"""
    with open(path, "rb") as stream:
        data = stream.read()
    messages = []
    for server_stream in server_streams(data, port):
        decoded, _warnings = decode_messages(server_stream)
        messages.extend(message for _start, _end, message in decoded)
    return opponents_from_messages(messages)
```

新建 `aoqi_sim/lineup.py`：

```python
"""试用模拟器：布阵（阵型代码结构 + 附加项）→ 战斗输入；对手阵容消息 → 敌方单位；校验。

一方阵容 Side = {"formation": 阵型代码解码结构（ps、sc）, "extras": {"p<格>"/"a<格>": {...}},
"affix": 0–9, "scene_plugins_off": [...], "scene_plugins_add": [...], "pvp": None 或 {...}}。
设计见 docs/superpowers/specs/2026-10-09-trial-simulator-design.md 第三、五节。
"""
from .inputs import _dictionary_element, _number, _panel_keys, _progression_codes, skill_entry
from .model import uid_of
from .sources import panel_from_raw

WHITEBOARD_RACE = 166645                  # [灵初]御界次元·龙尊（白板精英），图鉴 job 32 → 魔法、属性 27
WHITEBOARD_HP_BASE = 5544                 # 开战生命 = 设定值 + 5544（实测 3632～5608 浮动，原因未明）
WHITEBOARD_RANGES = {"生命": (10000000, 1000000000), "超物攻": (100000, 3000000), "超魔攻": (100000, 3000000),
                     "超物防": (100000, 3000000), "超魔防": (100000, 3000000)}


class LineupError(ValueError):
    """布阵不合法；details 是逐条中文原因。"""

    def __init__(self, message, details=None):
        ValueError.__init__(self, message)
        self.details = list(details or [message])


def _int_or_none(value):
    number = _number(value)
    if number is None or number in (-1, 0):
        return None
    return int(number)


def _opponent_unit(src, record, slot, warnings):
    p, w = panel_from_raw(src, record)
    warnings += ["对手 %s：%s" % (record.get("id"), x) for x in w]
    race = int(record["r"])
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    return {"uid": uid_of(1, int(record["id"])), "team": 1, "fighter_id": int(record["id"]), "race_id": race,
            "element": _dictionary_element(src, race), "name": pet.get("orgName") or record.get("n") or "",
            "slot": slot, "panel": _panel_keys(p),
            "skills": {"normal": skill_entry(src, record.get("ns")), "ultimate": skill_entry(src, record.get("us"))},
            "relation": None, "plugins": [], "tags": [], "initial": None}


def lineup_from_opponent(src, opponent):
    """对手阵容消息（opponents_from_* 的一项）→ (formation, units, progressions, extra, warnings)。"""
    cf = opponent.get("cf") or {}
    records = opponent.get("records") or {}
    try:
        ids = [int(x) for x in str(cf.get("ps") or "").split("#")]
    except ValueError:
        raise LineupError("对手站位 ps 格式不对：%r" % cf.get("ps"))
    if len(ids) != 9:
        raise LineupError("对手站位 ps 应为 9 项，实际 %d 项" % len(ids))
    warnings, units, progressions, by_id = [], [], {}, {}
    for slot, rid in enumerate(ids):
        if not rid:
            continue
        record = records.get(rid)
        if record is None:
            warnings.append("对手 %d 号格的精灵记录 %d 不在消息里，已跳过" % (slot, rid))
            continue
        unit = _opponent_unit(src, record, slot, warnings)
        units.append(unit)
        by_id[rid] = unit
        progressions[unit["uid"]] = _progression_codes(record)
    entries = {}
    for rid, unit in list(by_id.items()):
        entries[rid] = {"p": unit["slot"], "r": unit["race_id"]}
    for rid, owner in list(by_id.items()):
        record = records[rid]
        contract = _int_or_none(record.get("sepi"))
        if contract is not None:
            linked = by_id.get(contract)
            if linked is None:
                warnings.append("对手精灵 %d 的契约精灵 %d 不在站位里" % (rid, contract))
            else:
                linked["relation"] = {"kind": "契约", "owner": owner["uid"]}
        companion = _int_or_none(record.get("cepi"))
        if companion is not None:
            crec = records.get(companion)
            if crec is None:
                warnings.append("对手精灵 %d 的附属精灵 %d 不在消息里" % (rid, companion))
            else:
                unit = _opponent_unit(src, crec, owner["slot"], warnings)
                unit["relation"] = {"kind": "神使", "owner": owner["uid"]}
                units.append(unit)
                progressions[unit["uid"]] = _progression_codes(crec)
                entries[rid].update({"ar": 2, "a": {"p": owner["slot"], "r": unit["race_id"]}})
    sc = {}
    hero = _int_or_none(cf.get("hs"))
    psychic = _int_or_none(cf.get("pcs"))
    if hero is not None:
        sc["h"] = {"i": hero}
    if psychic is not None:
        sc["p"] = {"i": psychic}
    element = None
    tsd = str(cf.get("tsd") or "")
    if tsd:
        head, _sep, rest = tsd.partition("&")
        target_id = rest.split(":", 1)[0] if rest else ""
        try:
            skill = int(head)
            target = by_id.get(int(target_id)) if target_id else None
            element = (skill, target["uid"] if target else None)
        except ValueError:
            warnings.append("对手元能技 tsd 格式不认识：%s" % tsd)
    addpi = cf.get("addpi")
    extra = {"affix": addpi if type(addpi) is int and 0 <= addpi <= 9 else 0,
             "hero_skill": hero, "psychic_skill": psychic, "element_skill": element}
    formation = {"ps": [entries[rid] for rid in ids if rid in entries], "sc": sc}
    return formation, units, progressions, extra, warnings
```

- [ ] **Step 4: 跑测试确认通过**（若 `test_opponents.py` 原有测试依赖 `server_streams` 的单参数调用方式，更新为兼容 `port` 参数的写法；不要改测试断言含义）；**Step 5: 全量测试**（不提交）

---

### Task 3: `_apply_formation_code` 支持阵营参数

**Files:**
- Modify: `aoqi_sim/inputs.py`（`_apply_formation_code` 定义处，约 661 行起）
- Test: `tests/sim/test_inputs.py`（追加）

**Interfaces:**
- Produces: `_apply_formation_code(src, raw_code, decoded, units, warnings, scene=None, report_units=False, team=0)`：只把 `team` 阵营的单位与代码格子配对；生效通灵技写进 `scene["active_psychic"][str(team)]`；元能技 `[元素活化]` 只挂给 `team` 阵营的单位。默认 0，现有调用不变。

- [ ] **Step 1: 写失败测试**（追加到 `tests/sim/test_inputs.py`，沿用该文件的 `formation_src`、`CODE`、`DICTIONARY` 等夹具）

```python
def test_apply_formation_code_for_team_one():
    from aoqi_sim.inputs import _apply_formation_code
    src = formation_src()
    decoded = {"ps": [{"p": 0, "r": 7505}], "sc": {"p": {"i": 806477}}}
    mine = {"uid": "0:1", "team": 0, "race_id": 7505, "slot": 0, "plugins": []}
    theirs = {"uid": "1:1", "team": 1, "race_id": 7505, "slot": 0, "plugins": []}
    scene, warnings = {}, []
    result = _apply_formation_code(src, "X", decoded, [mine, theirs], warnings, scene=scene, team=1)
    assert scene["active_psychic"] == {"0": None, "1": 806477}
    assert not any("对应不上" in w for w in warnings)
    result0 = _apply_formation_code(src, "X", decoded, [mine, theirs], [], scene={}, team=0)
    assert result0["formation_code"]["psychic_skill"] == 806477
```

（若 `DICTIONARY` 里没有 7505，改用该文件 `DICTIONARY` 中已有的任一 raceId，保持两处一致。）

- [ ] **Step 2: 跑测试确认失败**（`TypeError: unexpected keyword argument 'team'`）

- [ ] **Step 3: 实现**：函数签名加 `team=0`；把函数体中三处写死的阵营 0 换成参数：

```python
    for unit in units:
        if unit.get("team") != team:
            continue
```

```python
    if scene is not None and psychic_skill is not None:
        scene.setdefault("active_psychic", {"0": None, "1": None})[str(team)] = psychic_skill
```

```python
            for unit in units:
                if unit.get("team") != team or str(unit.get("element")) != skill["element"]:
                    continue
```

文档字符串补一句「team 指定按哪一方的单位配对（默认我方 0）」。

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 4: 试用单位构建 `side_units`

**Files:**
- Modify: `aoqi_sim/lineup.py`
- Test: `tests/sim/test_lineup.py`

**Interfaces:**
- Consumes: `aoqi_sim.sources.template_panel(src, race, 5, wildcard_converted=False)`、`aoqi_sim.sources._legend(src, race)`、`aoqi_sim.initial.initial_state`、`aoqi_sim.initial.companion_hp_rate`、`aoqi_client.panel.template_key`、`aoqi_sim.inputs.hero_entry`
- Produces: `side_units(src, side, team) -> (units, progressions, warnings)`：
  - 每个 `formation.ps` 条目生成主精灵，`fighter_id = 100 + p`；有 `a` 时生成关联精灵，`fighter_id = 200 + a.p`；`uid = "<team>:<fighter_id>"`。
  - 关联关系：`ar` 缺省 → `契约`，1 → `召唤`，2 → `神使`；`relation = {"kind", "owner": 主精灵 uid}`；`slot` 取各自的 `p`。
  - 普通精灵：面板 = 模板 5（`_panel_keys`），`progressions[uid]` = 模板编码，`trial_template` 字段记模板键。
  - 白板（`r == WHITEBOARD_RACE`）：面板全 0，再写入 `extras[...]["whiteboard"]` 的五项；单位加 `attack_kind`（extras 里给出的 `物`/`魔`，否则按图鉴 job 十位：2 → 物、3 → 魔）；`element` 取 extras 的 `element` 或 `"27"`；不进 progressions。
  - 开战状态 `initial`：普通精灵 `initial_state(panel, 0.0, legend_rate, hero_hp, hero_stats, book_rate)`（英雄技取 `side.formation.sc.h.i` 的 `hero_entry`；`book_rate` 只对神使附属：`companion_hp_rate(主本体, 附属本体)` 加在主精灵上）只保留 `max_hp/hp/vigour` 并加 `shield: 0`；白板 `max_hp = 设定生命 + WHITEBOARD_HP_BASE + 英雄技生命`、`vigour = 50`。
  - 技能：图鉴 `norSkillNo`/`ultSkillNo` 经 `skill_entry`；名称取 `orgName`。
  - raceId 不在图鉴、或普通精灵没有模板 5 → 抛 `LineupError`，`details` 逐格列出（「左阵 3 号格 raceId 9999 不在图鉴」）。`team` 0/1 分别写作「左阵」「右阵」。

- [ ] **Step 1: 写失败测试**

```python
def trial_src():
    src = opp_src()
    src["dictionary"]["166645"] = {"groupRaceId": 0, "attributes": "27", "job": "32",
                                   "orgName": "[灵初]御界次元·龙尊", "norSkillNo": 0, "ultSkillNo": 0,
                                   "legendSkillNo": None}
    src["ideals"]["PET_CONFIGS"]["7577"] = RECIPE
    return src


def side(ps, extras=None, sc=None, **more):
    out = {"formation": {"ps": ps, "sc": sc or {}}, "extras": extras or {}, "affix": 0,
           "scene_plugins_off": [], "scene_plugins_add": [], "pvp": None}
    out.update(more)
    return out


WB = {"whiteboard": {"生命": 10000000, "超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000}}


def test_side_units_template_whiteboard_and_relations():
    s = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}, {"p": 4, "r": 166645}], {"p4": WB})
    units, progressions, warnings = lineup.side_units(trial_src(), s, 1)
    by = {u["uid"]: u for u in units}
    assert sorted(by) == ["1:100", "1:104", "1:208"]
    assert by["1:208"]["relation"] == {"kind": "契约", "owner": "1:100"} and by["1:208"]["slot"] == 8
    assert by["1:100"]["panel"]["生命"] > 0 and "1:100" in progressions and "1:104" not in progressions
    wb = by["1:104"]
    assert wb["panel"]["超物攻"] == 100000 and wb["panel"]["生命"] == 0
    assert wb["attack_kind"] == "魔" and wb["element"] == "27"
    assert wb["initial"] == {"max_hp": 10000000 + lineup.WHITEBOARD_HP_BASE, "hp": 10000000 + lineup.WHITEBOARD_HP_BASE,
                             "vigour": 50, "shield": 0}
    assert by["1:100"]["initial"]["max_hp"] == by["1:100"]["initial"]["hp"] > 0


def test_side_units_link_kinds():
    s = side([{"p": 0, "r": 6982, "ar": 2, "a": {"p": 0, "r": 7577}},
              {"p": 1, "r": 6982, "ar": 1, "a": {"p": 5, "r": 7577}}])
    units, _p, _w = lineup.side_units(trial_src(), s, 0)
    rel = {u["uid"]: u["relation"] for u in units}
    assert rel["0:200"] == {"kind": "神使", "owner": "0:100"}
    assert rel["0:205"] == {"kind": "召唤", "owner": "0:101"}


def test_side_units_rejects_unknown_race_and_missing_template():
    src = trial_src()
    src["dictionary"]["7000"] = {"groupRaceId": 0, "attributes": "21", "job": "21", "orgName": "无模板",
                                 "norSkillNo": 0, "ultSkillNo": 0, "legendSkillNo": None}
    with pytest.raises(LineupError) as e:
        lineup.side_units(src, side([{"p": 0, "r": 9999}, {"p": 1, "r": 7000}]), 0)
    text = "；".join(e.value.details)
    assert "左阵 0 号格" in text and "9999" in text and "左阵 1 号格" in text and "模板" in text


def test_side_units_whiteboard_attack_kind_override():
    extras = {"p4": {"whiteboard": dict(WB["whiteboard"], attack_kind="物", element="22")}}
    units, _p, _w = lineup.side_units(trial_src(), side([{"p": 4, "r": 166645}], extras), 0)
    assert units[0]["attack_kind"] == "物" and units[0]["element"] == "22"
```

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**（追加到 `aoqi_sim/lineup.py`；在文件开头补 import）

```python
from aoqi_client.panel import template_key
from .initial import companion_hp_rate, initial_state
from .inputs import hero_entry
from .model import PANEL_KEYS
from .sources import _legend, template_panel

LINK_KINDS = {None: "契约", 1: "召唤", 2: "神使"}
SIDE_NAMES = {0: "左阵", 1: "右阵"}


def _attack_kind_of(pet):
    tens = str(pet.get("job") or "")[:1]
    return {"2": "物", "3": "魔"}.get(tens)


def _whiteboard_unit(src, entry, extra, team, fid, hero):
    data = (extra or {}).get("whiteboard") or {}
    panel = dict((k, 0) for k in PANEL_KEYS)
    for key in WHITEBOARD_RANGES:
        panel[key] = data.get(key)
    pet = (src.get("dictionary") or {}).get(str(entry["r"])) or {}
    hp = int(data.get("生命") or 0) + WHITEBOARD_HP_BASE + int((hero or {}).get("hp") or 0)
    panel["生命"] = 0                              # 开战生命直接写 initial；面板生命只作「基础生命」用，白板记 0
    unit = _unit_skeleton(src, entry, team, fid, panel)
    unit["element"] = str(data.get("element") or pet.get("attributes") or "27")
    unit["attack_kind"] = data.get("attack_kind") or _attack_kind_of(pet)
    unit["initial"] = {"max_hp": hp, "hp": hp, "vigour": 50, "shield": 0}
    return unit


def _unit_skeleton(src, entry, team, fid, panel):
    race = int(entry["r"])
    pet = (src.get("dictionary") or {}).get(str(race)) or {}
    return {"uid": uid_of(team, fid), "team": team, "fighter_id": fid, "race_id": race,
            "element": _dictionary_element(src, race), "name": pet.get("orgName") or str(race),
            "slot": entry["p"], "panel": panel,
            "skills": {"normal": skill_entry(src, pet.get("norSkillNo")),
                       "ultimate": skill_entry(src, pet.get("ultSkillNo"))},
            "relation": None, "plugins": [], "tags": [], "initial": None}


def _template_unit(src, entry, team, fid, errors, where):
    template = template_panel(src, entry["r"], 5, wildcard_converted=False)
    if template.get("panel") is None:
        errors.append("%s raceId %s 没有养成模板 5" % (where, entry["r"]))
        return None, None
    unit = _unit_skeleton(src, entry, team, fid, _panel_keys(template["panel"]))
    unit["trial_template"] = template["template_key"]
    return unit, template.get("codes") or {}


def side_units(src, side, team):
    """一方阵容 → (单位列表, 养成编码 {uid: codes}, warnings)；不合法时抛 LineupError（逐格列出）。"""
    dictionary = src.get("dictionary") or {}
    formation = side.get("formation") or {}
    extras = side.get("extras") or {}
    hero_sid = ((formation.get("sc") or {}).get("h") or {}).get("i")
    hero = hero_entry(src, hero_sid) if hero_sid else None
    units, progressions, warnings, errors = [], {}, [], []
    pending = []                                   # (主精灵 entry, 关联 entry, 关联种类)
    for entry in formation.get("ps") or []:
        pending.append((entry, None, None))
        if isinstance(entry.get("a"), dict):
            pending.append((entry["a"], entry, LINK_KINDS.get(entry.get("ar"), "契约")))
    owners = {}
    for entry, owner_entry, kind in pending:
        linked = owner_entry is not None
        fid = (200 if linked else 100) + int(entry["p"])
        key = ("a%d" if linked else "p%d") % entry["p"]
        where = "%s %d 号格" % (SIDE_NAMES[team], entry["p"])
        if str(entry.get("r")) not in dictionary:
            errors.append("%s raceId %s 不在图鉴" % (where, entry.get("r")))
            continue
        if int(entry["r"]) == WHITEBOARD_RACE:
            unit = _whiteboard_unit(src, entry, extras.get(key), team, fid, hero)
        else:
            unit, codes = _template_unit(src, entry, team, fid, errors, where)
            if unit is None:
                continue
            progressions[unit["uid"]] = codes
        if linked:
            owner = owners.get(id(owner_entry))
            if owner is not None:
                unit["relation"] = {"kind": kind, "owner": owner["uid"]}
        else:
            owners[id(entry)] = unit
        units.append(unit)
    if errors:
        raise LineupError("；".join(errors), errors)
    by_uid = {u["uid"]: u for u in units}
    for unit in units:
        if unit["initial"] is not None:            # 白板已写开战状态
            continue
        _legend_id, legend_rate = _legend(src, unit["race_id"])
        book_rate = 0.0
        for other in units:
            rel = other.get("relation") or {}
            if rel.get("kind") == "神使" and rel.get("owner") == unit["uid"]:
                book_rate = companion_hp_rate(int(template_key(unit["race_id"], dictionary)),
                                              int(template_key(other["race_id"], dictionary)))
        state = initial_state(unit["panel"], 0.0, legend_rate, int((hero or {}).get("hp") or 0),
                              int((hero or {}).get("stats") or 0), book_rate=book_rate)
        unit["initial"] = {"max_hp": state["max_hp"], "hp": state["hp"], "vigour": state["vigour"], "shield": 0}
    return units, progressions, warnings
```

说明：白板面板生命记 0、开战生命直接写 `initial`，与现有试用输入（`from_report --trial` + `--unit-panel`）里白板的表示一致（见计划作者核对：trial-35-1 输入白板 `panel.生命 == 0`，`initial.max_hp == 设定值 + 基础`）。`model.validate` 要求「面板生命 > 0 或有 initial」，白板有 initial，能通过。

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 5: 阵容校验 `validate_side`

**Files:**
- Modify: `aoqi_sim/lineup.py`
- Test: `tests/sim/test_lineup.py`

**Interfaces:**
- Produces:
  - `SCENE_LINEUPS = {"精灵试用": None, "排位赛": "6+1", "经典竞技场": "6+1", "传奇竞技场": "5+1"}`
  - `validate_side(src, side, team, lineup=None, summon_pairs=None) -> list`：返回中文错误列表（空表示通过），不抛异常。检查：
    1. `formation.ps` 是列表、每项 `p` 为 0–8 整数、`r` 为整数；同一格不能有两个主精灵；关联精灵若与主精灵不同格，该格不能再有主精灵。
    2. 白板：每方最多 1 只；必须有 `extras[...]["whiteboard"]`；五项都是数值且在 `WHITEBOARD_RANGES` 内；`attack_kind` 若给出只能是 `物`/`魔`；`element` 若给出必须是字符串数字。
    3. 人数：`lineup` 形如 `"6+1"` 时，主精灵（非关联）数 ≤ 前一个数，契约/召唤关联 ≤ 后一个数（神使不计）；`lineup` 为 None 时主精灵 ≤ 9。
    4. 契约/召唤合法性：`summon_pairs`（`{(主本体, 契约本体)}`，由 `aoqi_client.summon.build_atlas` 的 `summoners` 展开）给出时，契约/召唤的主-契约本体对必须在表中；未给出时跳过。本体用 `aoqi_client.summon.base_race`。
    5. `extras` 的键必须对应存在的精灵（`p<格>` 主精灵、`a<格>` 关联精灵）；`plugins_add`/`plugins_remove` 必须是字符串列表。
    6. `affix` 是 0–9 整数。

- [ ] **Step 1: 写失败测试**

```python
def test_validate_ok():
    s = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}, {"p": 4, "r": 166645}], {"p4": WB})
    assert lineup.validate_side(trial_src(), s, 0, "6+1", {(6982, 7577)}) == []


def test_validate_whiteboard_errors_listed():
    bad = {"whiteboard": {"生命": 5, "超物攻": "x", "超魔攻": 100000, "超物防": 100000}}
    s = side([{"p": 4, "r": 166645}, {"p": 5, "r": 166645}], {"p4": bad})
    errors = lineup.validate_side(trial_src(), s, 0)
    text = "；".join(errors)
    assert "最多 1 只" in text and "生命" in text and "超物攻" in text and "超魔防" in text
    assert "5 号格" in text                      # 第二只白板缺 whiteboard


def test_validate_counts_and_contract():
    ps = [{"p": i, "r": 6982} for i in range(7)]
    errors = lineup.validate_side(trial_src(), side(ps), 0, "6+1")
    assert any("主精灵" in e and "6" in e for e in errors)
    s = side([{"p": 0, "r": 6982, "a": {"p": 8, "r": 7577}}])
    assert any("召唤表" in e for e in lineup.validate_side(trial_src(), s, 0, "6+1", {(1, 2)}))


def test_validate_structure_errors():
    errors = lineup.validate_side(trial_src(), side([{"p": 9, "r": 6982}, {"p": 0, "r": 6982},
                                                     {"p": 0, "r": 6982}], {"p7": {}}, affix=12), 0)
    text = "；".join(errors)
    assert "0–8" in text and "重复" in text and "p7" in text and "阵型加成" in text
```

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**

```python
from aoqi_client.summon import base_race

SCENE_LINEUPS = {"精灵试用": None, "排位赛": "6+1", "经典竞技场": "6+1", "传奇竞技场": "5+1"}


def _is_slot(value):
    return isinstance(value, int) and not isinstance(value, bool) and 0 <= value <= 8


def _is_num(value):
    return isinstance(value, (int, float)) and not isinstance(value, bool)


def validate_side(src, side, team, lineup=None, summon_pairs=None):
    """一方阵容的结构、白板、人数、契约合法性检查；返回中文错误列表（空即通过）。"""
    name = SIDE_NAMES[team]
    errors = []
    formation = side.get("formation") if isinstance(side, dict) else None
    ps = (formation or {}).get("ps")
    if not isinstance(ps, list):
        return ["%s：缺少站位列表 formation.ps" % name]
    dictionary = src.get("dictionary") or {}
    mains, links, keys, whiteboards = {}, [], set(), []
    for entry in ps:
        if not isinstance(entry, dict) or not _is_slot(entry.get("p")) or not isinstance(entry.get("r"), int):
            errors.append("%s：站位 %r 的格子编号应为 0–8 的整数、raceId 应为整数" % (name, entry))
            continue
        if entry["p"] in mains:
            errors.append("%s %d 号格重复放了主精灵" % (name, entry["p"]))
        mains[entry["p"]] = entry
        keys.add("p%d" % entry["p"])
        if entry["r"] == WHITEBOARD_RACE:
            whiteboards.append("p%d" % entry["p"])
        a = entry.get("a")
        if a is not None:
            if not isinstance(a, dict) or not _is_slot(a.get("p")) or not isinstance(a.get("r"), int):
                errors.append("%s %d 号格的关联精灵格式不对：%r" % (name, entry["p"], a))
                continue
            kind = LINK_KINDS.get(entry.get("ar"))
            if kind is None:
                errors.append("%s %d 号格的关联类型 ar=%r 未知" % (name, entry["p"], entry.get("ar")))
                continue
            links.append((entry, a, kind))
            keys.add("a%d" % a["p"])
            if a["r"] == WHITEBOARD_RACE:
                whiteboards.append("a%d" % a["p"])
    for entry, a, kind in links:
        if kind != "神使" and a["p"] in mains:
            errors.append("%s %d 号格已有主精灵，不能再放 %d 号格的%s精灵" % (name, a["p"], entry["p"], kind))
    extras = side.get("extras") or {}
    for key in extras:
        if key not in keys:
            errors.append("%s：附加项 %s 对应的格子没有精灵" % (name, key))
        else:
            for field in ("plugins_add", "plugins_remove"):
                value = extras[key].get(field, [])
                if not isinstance(value, list) or not all(isinstance(x, str) for x in value):
                    errors.append("%s %s 的 %s 应为字符串列表" % (name, key, field))
    if len(whiteboards) > 1:
        errors.append("%s：白板精英每方最多 1 只（现有 %d 只）" % (name, len(whiteboards)))
    for key in whiteboards:
        data = (extras.get(key) or {}).get("whiteboard")
        where = "%s %s 号格白板" % (name, key[1:])
        if not isinstance(data, dict):
            errors.append("%s缺少面板设置" % where)
            continue
        for field, (low, high) in WHITEBOARD_RANGES.items():
            value = data.get(field)
            if not _is_num(value):
                errors.append("%s的%s应为数值" % (where, field))
            elif not low <= value <= high:
                errors.append("%s的%s应在 %d～%d 之间（现为 %s）" % (where, field, low, high, value))
        if data.get("attack_kind") not in (None, "物", "魔"):
            errors.append("%s的攻击类型只能是 物 或 魔" % where)
        element = data.get("element")
        if element is not None and not (isinstance(element, str) and element.isdigit()):
            errors.append("%s的属性编号应为数字字符串" % where)
    main_limit, link_limit = (9, 9) if lineup is None else (int(x) for x in lineup.split("+"))
    contract_links = [x for x in links if x[2] != "神使"]
    if len(mains) > main_limit:
        errors.append("%s：主精灵最多 %d 只（现有 %d 只）" % (name, main_limit, len(mains)))
    if len(contract_links) > link_limit:
        errors.append("%s：契约/召唤精灵最多 %d 只（现有 %d 只）" % (name, link_limit, len(contract_links)))
    if summon_pairs is not None:
        for entry, a, kind in contract_links:
            pair = (base_race(entry["r"], dictionary), base_race(a["r"], dictionary))
            if pair not in summon_pairs:
                errors.append("%s %d 号格：%s 不能%s %s（不在召唤表）" % (name, entry["p"], entry["r"], kind, a["r"]))
    affix = side.get("affix", 0)
    if not (isinstance(affix, int) and not isinstance(affix, bool) and 0 <= affix <= 9):
        errors.append("%s：阵型加成应为 0–9 的整数" % name)
    return errors
```

注意 `base_race` 读的是 `dictionary.get(str(id))["groupRaceId"]`；合成图鉴里 `groupRaceId` 为 0，本体即自身。

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 6: 试用战斗输入 `trial_input`

**Files:**
- Modify: `aoqi_sim/lineup.py`
- Test: `tests/sim/test_lineup.py`

**Interfaces:**
- Consumes: Task 3 `_apply_formation_code(team=)`、Task 4 `side_units`、Task 5 `validate_side`；`aoqi_sim.inputs`：`_assemble`、`_add_hero_skill_effects`、`_infer_active_psychics`、`_scene`、`apply_unit_plugins`、`hero_entry`；`aoqi_sim.presets.build_scene`；`aoqi_sim.model.validate`（若仓库里名称不同，用 `battle_sim_main` 里 `Engine` 前做输入校验的那个函数；Engine 构造时本身也会校验）
- Produces: `trial_input(src, left, right, scene_name, presets, plugins, handler_races=(), summon_pairs=None) -> (inp: dict, warnings: list)`：
  - 先 `validate_side` 两边，有错误合并后抛 `LineupError(details=全部错误)`。
  - `presets` 是 `load_presets(dir)` 的结果；`scene_name` 为 `精灵试用` 时 `preset=None`，否则取 `presets[scene_name]`（找不到抛 `LineupError`）。
  - 场景：`build_scene(preset, extra_plugins, [], known_plugins=plugins)`，`extra_plugins = [(team, id) for 每方 scene_plugins_add]`；再从 `scene["plugins"][team]` 去掉该方 `scene_plugins_off`；`scene["formation_affix"] = {"0": left.affix, "1": right.affix}`；`scene = _scene(scene)`。
  - 单位：`side_units(left, 0) + side_units(right, 1)`；两方各调用 `_apply_formation_code(src, encode(side.formation), side.formation, units, warnings, scene=scene, team=t)`（`encode` 失败时 raw_code 传 `None`）。
  - 装配：`entry_ids = {k for k in plugins if k.startswith(("词条:", "星神:", "星灵:", "元魂:"))}`；`_assemble(src, units, entry_ids, handler_races, progressions, plugins)`；两方英雄技 `_add_hero_skill_effects(hero_id, 该方单位)`；`_infer_active_psychics(units, scene, warnings)`。
  - 增减插件：把 `extras[key].plugins_remove/plugins_add` 转成 `apply_unit_plugins` 的 specs（`{"uid", "op", "plugin"}`），uid 按 Task 4 的 fighter_id 规则。`apply_unit_plugins` 抛的 `ValueError` 转成 `LineupError`。
  - `heroes = {"0": hero_entry(src, 左英雄技), "1": hero_entry(src, 右英雄技)}`；`scene["restraint"] = src.get("restraint")`。
  - `sources = {"kind": "trial_lineup", "scene_name": scene_name, "trial": {"template_id": 5}, "formation_codes": {"0": 左代码, "1": 右代码}, "unmodeled": 装配结果}`。
  - 返回前用模型校验函数校验一次（不合法抛 `LineupError`）。

- [ ] **Step 1: 写失败测试**

```python
from aoqi_sim.engine import Engine


def test_trial_input_runs_and_applies_extras():
    left = side([{"p": 0, "r": 6982}], {"p0": {"plugins_add": ["测试:增伤"]}}, affix=1)
    right = side([{"p": 4, "r": 166645}], {"p4": WB})
    library = {"测试:增伤": {"id": "测试:增伤", "name": "增伤", "status": "待验证", "params": {},
                            "triggers": [{"when": "开战", "target": "自身", "do": [{"effect": "伤害提升", "value": 0.1}]}]}}
    from aoqi_sim.plugins import load_plugin
    plugins = {k: load_plugin(v) for k, v in library.items()}
    inp, warnings = lineup.trial_input(trial_src(), left, right, "精灵试用", {}, plugins)
    by = {u["uid"]: u for u in inp["units"]}
    assert "测试:增伤" in by["0:100"]["plugins"]
    assert inp["scene"]["formation_affix"] == {"0": 1, "1": 0}
    assert inp["sources"]["kind"] == "trial_lineup"
    result = Engine(inp, plugins).run()
    assert result["winner"] in (0, 1)


def test_trial_input_collects_both_sides_errors():
    bad_left = side([{"p": 0, "r": 9999}])
    bad_right = side([{"p": 4, "r": 166645}])
    with pytest.raises(LineupError) as e:
        lineup.trial_input(trial_src(), bad_left, bad_right, "精灵试用", {}, {})
    text = "；".join(e.value.details)
    assert "右阵 4 号格白板缺少面板设置" in text


def test_trial_input_unknown_scene():
    with pytest.raises(LineupError):
        lineup.trial_input(trial_src(), side([{"p": 0, "r": 6982}]), side([{"p": 0, "r": 6982}]),
                           "不存在的场景", {}, {})


def test_trial_input_scene_plugin_toggle():
    from aoqi_sim.plugins import load_plugin
    scene_plugin = load_plugin({"id": "场景:测试", "name": "测试规则", "status": "待验证", "params": {},
                                "triggers": [{"when": "开战", "target": "自身", "do": [{"effect": "伤害提升", "value": 0.1}]}]})
    presets = {"排位赛": {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
                       "scene": {"lineup": "6+1", "plugins": {"0": ["场景:测试"], "1": ["场景:测试"]}}}}
    left = side([{"p": 0, "r": 6982}], scene_plugins_off=["场景:测试"])
    inp, _ = lineup.trial_input(trial_src(), left, side([{"p": 0, "r": 6982}]), "排位赛", presets,
                                {"场景:测试": scene_plugin})
    assert inp["scene"]["plugins"]["0"] == [] and inp["scene"]["plugins"]["1"] == ["场景:测试"]
```

（`load_plugin` 校验插件结构；若合成插件字段与当前 `plugins.py` 校验规则不符，按报错补齐必需字段，不要改断言含义。）

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**（追加到 `aoqi_sim/lineup.py`）

```python
from aoqi_client.formation_code import FormationCodeError, encode
from .inputs import (_add_hero_skill_effects, _apply_formation_code, _assemble, _infer_active_psychics, _scene,
                     apply_unit_plugins)
from .presets import build_scene

ENTRY_PREFIXES = ("词条:", "星神:", "星灵:", "元魂:")


def _hero_id(side):
    return (((side.get("formation") or {}).get("sc") or {}).get("h") or {}).get("i")


def _scene_for(scene_name, presets, left, right, plugins):
    if scene_name == "精灵试用":
        preset = None
    elif scene_name in (presets or {}):
        preset = presets[scene_name]
    else:
        raise LineupError("未知场景：%s（可用：精灵试用、%s）" % (scene_name, "、".join(sorted(presets or {}))))
    extra = [(str(t), pid) for t, s in ((0, left), (1, right)) for pid in s.get("scene_plugins_add") or []]
    scene, warnings = build_scene(preset, extra, [], known_plugins=plugins)
    scene = dict(scene or {})
    for t, s in ((0, left), (1, right)):
        off = set(s.get("scene_plugins_off") or [])
        team_plugins = scene.setdefault("plugins", {}).setdefault(str(t), [])
        scene["plugins"][str(t)] = [p for p in team_plugins if p not in off]
    scene["formation_affix"] = {"0": left.get("affix", 0), "1": right.get("affix", 0)}
    return _scene(scene), warnings


def _plugin_specs(side, team):
    specs = []
    for key, extra in (side.get("extras") or {}).items():
        fid = (200 if key.startswith("a") else 100) + int(key[1:])
        uid = uid_of(team, fid)
        specs += [{"uid": uid, "op": "remove", "plugin": p} for p in extra.get("plugins_remove") or []]
        specs += [{"uid": uid, "op": "add", "plugin": p} for p in extra.get("plugins_add") or []]
    return specs


def _code_of(side):
    try:
        return encode((side.get("formation") or {}))
    except FormationCodeError:
        return None


def trial_input(src, left, right, scene_name, presets, plugins, handler_races=(), summon_pairs=None):
    """试用布阵（双方都手摆，模板 5）→ (战斗输入, warnings)；不合法时抛 LineupError。"""
    lineup_text = SCENE_LINEUPS.get(scene_name)
    if scene_name != "精灵试用" and scene_name in (presets or {}):
        lineup_text = (presets[scene_name].get("scene") or {}).get("lineup") or lineup_text
    errors = (validate_side(src, left, 0, lineup_text, summon_pairs)
              + validate_side(src, right, 1, lineup_text, summon_pairs))
    if errors:
        raise LineupError("布阵不合法", errors)
    scene, warnings = _scene_for(scene_name, presets, left, right, plugins)
    units, progressions = [], {}
    errors = []
    for team, s in ((0, left), (1, right)):
        try:
            u, p, w = side_units(src, s, team)
        except LineupError as e:
            errors += e.details
            continue
        units += u
        progressions.update(p)
        warnings += w
    if errors:
        raise LineupError("布阵不合法", errors)
    codes = {}
    for team, s in ((0, left), (1, right)):
        codes[str(team)] = _code_of(s)
        _apply_formation_code(src, codes[str(team)], s["formation"], units, warnings, scene=scene, team=team)
    entry_ids = {k for k in plugins if k.startswith(ENTRY_PREFIXES)}
    assembled = _assemble(src, units, entry_ids, handler_races, progressions, plugins)
    for team, s in ((0, left), (1, right)):
        _add_hero_skill_effects(_hero_id(s), [u for u in units if u["team"] == team])
    _infer_active_psychics(units, scene, warnings)
    inp = {"version": 1, "units": units,
           "heroes": {"0": hero_entry(src, _hero_id(left)), "1": hero_entry(src, _hero_id(right))},
           "scene": scene,
           "sources": {"kind": "trial_lineup", "scene_name": scene_name, "trial": {"template_id": 5},
                       "formation_codes": codes, "unmodeled": dict(assembled)}}
    scene["restraint"] = src.get("restraint")
    try:
        apply_unit_plugins(inp, _plugin_specs(left, 0) + _plugin_specs(right, 1), plugins)
    except ValueError as e:
        raise LineupError(str(e))
    return inp, warnings
```

模型校验：查 `aoqi_sim/model.py` 里供 `Engine` 调用的输入校验函数（`normalize_input` 或同类，`tests/sim/test_inputs.py` 里有 `normalize_input` 的用法），在 `return` 前调用一次，捕获 `InputError` 转成 `LineupError`。

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 7: PVP 战斗输入 `pvp_input`

**Files:**
- Modify: `aoqi_sim/lineup.py`
- Test: `tests/sim/test_lineup.py`

**Interfaces:**
- Consumes: `aoqi_sim.inputs.from_formation(src, code, roster, lineup, instance_choice, scene, entry_ids, handler_races, plugins)`、Task 2 `lineup_from_opponent`、`_assemble`、`hero_entry`、`_element_skill_plugin`、`ELEMENT_SKILLS`
- Produces: `pvp_input(src, code, roster, opponent, scene_name, presets, plugins, instance_choice=None, handler_races=(), left_extras=None) -> (inp, warnings, enemy_formation)`：
  - 敌方：`lineup_from_opponent` → 对敌方单位单独 `_assemble`（progressions 用返回值）→ 元能技：`extra["element_skill"]` 在 `ELEMENT_SKILLS` 中时，按 `from_report` 的做法给属性匹配的敌方单位挂 `_element_skill_plugin`，目标单位改属性 → `enemy_lineup = {"version": 1, "units": 敌方单位, "hero": hero_entry(src, extra["hero_skill"]), "sources": {"kind": "opponent", "uid": opponent["uid"], "name": opponent["name"]}}`；`extra["psychic_skill"]` 写入 `scene["active_psychic"]["1"]`。
  - 场景：同 Task 6 的 `_scene_for`，但 `formation_affix` 右方用 `extra["affix"]`；`scene_name` 必须是排位赛/经典竞技场/传奇竞技场之一，否则 `LineupError`。
  - 我方：`from_formation(src, code, roster, enemy_lineup, instance_choice, scene=scene, entry_ids=..., handler_races=..., plugins=...)`；`from_formation` 的 `ValueError`/`FormationCodeError` 转 `LineupError`。
  - `left_extras`（可选，同 Side.extras 但只用 `plugins_add/remove`；键按我方单位 uid 直接给出：`{"0:<实例ID>": {...}}`）→ `apply_unit_plugins`。
  - 返回的 `enemy_formation` 是 `lineup_from_opponent` 的 `formation`（前端只读展示）。

- [ ] **Step 1: 写失败测试**（沿用 `tests/sim/test_inputs.py` 的 `formation_src`、`CODE`、`ROSTER`）

```python
def test_pvp_input_builds_both_sides():
    from tests.sim.test_inputs import CODE, ROSTER, formation_src
    src = formation_src()
    src.update({k: v for k, v in opp_src().items() if k not in ("dictionary", "skills")})
    src["dictionary"] = dict(src["dictionary"], **opp_src()["dictionary"])
    presets = {"排位赛": {"id": "排位赛", "name": "排位赛", "kind": "pvp", "status": "待验证",
                       "scene": {"lineup": "6+1", "pvp": True}}}
    opp = opponent("11#0#0#0#0#0#0#0#0", [raw(11)], addpi=3)
    inp, warnings, enemy_formation = lineup.pvp_input(src, CODE, ROSTER, opp, "排位赛", presets, {})
    teams = sorted({u["team"] for u in inp["units"]})
    assert teams == [0, 1]
    assert inp["scene"]["formation_affix"]["1"] == 3 and inp["scene"]["pvp"] is True
    assert enemy_formation["ps"] == [{"p": 0, "r": 6982}]


def test_pvp_input_rejects_trial_scene():
    from tests.sim.test_inputs import CODE, ROSTER, formation_src
    with pytest.raises(LineupError):
        lineup.pvp_input(formation_src(), CODE, ROSTER, opponent("0#0#0#0#0#0#0#0#0", []), "精灵试用", {}, {})
```

（合成 `src` 需要同时有阵型代码夹具的图鉴/技能与模板面板夹具；若字段冲突导致夹具对不上，按报错补字段，保持断言含义。）

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**

```python
from .inputs import ELEMENT_SKILLS, _element_skill_plugin, from_formation

PVP_SCENES = ("排位赛", "经典竞技场", "传奇竞技场")


def pvp_input(src, code, roster, opponent, scene_name, presets, plugins, instance_choice=None,
              handler_races=(), left_extras=None):
    """PVP：我方阵型代码 + 背包，敌方对手阵容消息 → (战斗输入, warnings, 敌方 formation)。"""
    if scene_name not in PVP_SCENES:
        raise LineupError("PVP 场景只能是：%s" % "、".join(PVP_SCENES))
    formation, enemy, progressions, extra, warnings = lineup_from_opponent(src, opponent)
    entry_ids = {k for k in plugins if k.startswith(ENTRY_PREFIXES)}
    _assemble(src, enemy, entry_ids, handler_races, progressions, plugins)
    skill_id, target_uid = extra["element_skill"] or (None, None)
    skill = ELEMENT_SKILLS.get(skill_id) if skill_id is not None else None
    if skill_id is not None and skill is None:
        warnings.append("对手元能技 %s 未建模" % skill_id)
    if skill is not None:
        for unit in enemy:
            if unit["uid"] == target_uid:
                unit["element"] = skill["element"]
        for unit in enemy:
            if str(unit.get("element")) == skill["element"]:
                unit["plugins"].append(_element_skill_plugin(skill_id, unit["uid"], skill))
    left = {"affix": 0, "scene_plugins_off": [], "scene_plugins_add": []}
    right = {"affix": extra["affix"], "scene_plugins_off": [], "scene_plugins_add": []}
    scene, scene_warnings = _scene_for(scene_name, presets, left, right, plugins)
    warnings = scene_warnings + warnings
    if extra["psychic_skill"] is not None:
        scene.setdefault("active_psychic", {"0": None, "1": None})["1"] = extra["psychic_skill"]
    enemy_lineup = {"version": 1, "units": enemy, "hero": hero_entry(src, extra["hero_skill"]),
                    "sources": {"kind": "opponent", "uid": opponent.get("uid"), "name": opponent.get("name")}}
    try:
        inp, w = from_formation(src, code, roster, enemy_lineup, instance_choice, scene=scene,
                                entry_ids=entry_ids, handler_races=handler_races, plugins=plugins)
    except (ValueError, FormationCodeError) as e:
        raise LineupError("我方阵型代码或背包无法使用：%s" % e)
    warnings += w
    specs = []
    for uid, item in (left_extras or {}).items():
        specs += [{"uid": uid, "op": "remove", "plugin": p} for p in item.get("plugins_remove") or []]
        specs += [{"uid": uid, "op": "add", "plugin": p} for p in item.get("plugins_add") or []]
    if specs:
        try:
            apply_unit_plugins(inp, specs, plugins)
        except ValueError as e:
            raise LineupError(str(e))
    return inp, warnings, formation
```

说明：`from_formation` 对我方阵营加成取 `scene["formation_affix"]`（`_scene_for` 已写入 `{"0": 0, "1": addpi}`）；我方阵型加成第 2 批再从界面传入（本批固定 0，写进汇报的已知未完成项）。

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 8: 批量运行 `batch.py`

**Files:**
- Create: `aoqi_sim/batch.py`
- Test: `tests/sim/test_batch.py`

**Interfaces:**
- Consumes: `aoqi_sim.engine.Engine`
- Produces:
  - `run_batch(inp, plugins, n, seed, on_battle=None) -> dict`：第 i 场（0 起）用 `copy.deepcopy(inp)`，`scene["seed"] = seed + i`，`Engine(inp_i, plugins).run()`；异常时该场 `error` 写「运行失败：<异常类名>：<信息>」。`on_battle(i, result_or_None, error_or_None)` 每场结束后调用一次。返回规格第三节的 `summary`、`units`、`battles` 三项（`run`/`scene`/`warnings` 由调用方补）。
  - `summarize_units(inp, results) -> list`：按规格口径（输出 = 作为 actor 的 `伤害` 事件 `value` 之和，`damage_type` 为「毁灭」的也算；承伤 = 作为 target 的同类之和；出手 = `出手` 事件数；死亡回合 = 首个 `死亡` 事件 `round`，没死为 None；存活率 = 结束时 `final[uid].alive` 为真的比例），只统计成功场次；`avg_death_round` 是死亡场次的平均，没死过为 None。按 `inp["units"]` 顺序输出，包含 `uid, name, team`。

- [ ] **Step 1: 写失败测试**

```python
"""批量运行与统计（合成数据）。"""
import pytest

from aoqi_sim import batch
from tests.sim.simbuild import make_input, make_unit


def inp():
    return make_input([make_unit(0, 1, 0, hp=5000, pa=800), make_unit(1, 2, 0, hp=5000, pa=600)], max_rounds=5)


def test_run_batch_reproducible_and_seeds():
    a = batch.run_batch(inp(), {}, 3, 100)
    b = batch.run_batch(inp(), {}, 3, 100)
    assert [x["seed"] for x in a["battles"]] == [100, 101, 102]
    assert a == b
    assert a["summary"]["wins"][0] + a["summary"]["wins"][1] == 3 and a["summary"]["failed"] == 0


def test_run_batch_isolates_failures(monkeypatch):
    real = batch.Engine
    calls = {"n": 0}

    class Flaky(real):
        def run(self):
            calls["n"] += 1
            if calls["n"] == 2:
                raise RuntimeError("故意失败")
            return real.run(self)

    monkeypatch.setattr(batch, "Engine", Flaky)
    seen = []
    out = batch.run_batch(inp(), {}, 3, 1, on_battle=lambda i, r, e: seen.append((i, r is None, e)))
    assert out["summary"]["failed"] == 1
    assert out["battles"][1]["error"].startswith("运行失败：RuntimeError")
    assert [s[0] for s in seen] == [0, 1, 2] and seen[1][1] is True


def test_summarize_units_counts():
    result = {"winner": 0, "rounds": 2, "final": {"0:1": {"alive": True}, "1:2": {"alive": False}},
              "log": [{"type": "出手", "actor": "0:1"},
                      {"type": "伤害", "actor": "0:1", "target": "1:2", "value": 300, "damage_type": "直接"},
                      {"type": "伤害", "actor": "0:1", "target": "1:2", "value": 50, "damage_type": "毁灭"},
                      {"type": "死亡", "unit": "1:2", "round": 2}]}
    units = batch.summarize_units(inp(), [result])
    me, them = units
    assert me["avg_damage_dealt"] == 350 and me["avg_actions"] == 1 and me["alive_rate"] == 1.0
    assert them["avg_damage_taken"] == 350 and them["avg_death_round"] == 2 and them["alive_rate"] == 0.0
```

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**

```python
"""试用模拟器：同一份战斗输入按不同种子批量运行，并汇总胜负与单位统计。"""
import copy

from .engine import Engine


def _mean(values):
    return round(sum(values) / len(values), 4) if values else None


def summarize_units(inp, results):
    """按成功场次平均：输出、承伤、出手次数、存活率、死亡回合。"""
    out = []
    for unit in inp["units"]:
        uid = unit["uid"]
        dealt, taken, actions, alive, deaths = [], [], [], [], []
        for result in results:
            d = t = a = 0
            death = None
            for e in result.get("log") or []:
                kind = e.get("type")
                if kind == "伤害":
                    if e.get("actor") == uid:
                        d += e.get("value") or 0
                    if e.get("target") == uid:
                        t += e.get("value") or 0
                elif kind == "出手" and e.get("actor") == uid:
                    a += 1
                elif kind == "死亡" and e.get("unit") == uid and death is None:
                    death = e.get("round")
            dealt.append(d)
            taken.append(t)
            actions.append(a)
            alive.append(1.0 if (result.get("final") or {}).get(uid, {}).get("alive") else 0.0)
            if death is not None:
                deaths.append(death)
        out.append({"uid": uid, "name": unit.get("name"), "team": unit["team"],
                    "alive_rate": _mean(alive), "avg_damage_dealt": _mean(dealt),
                    "avg_damage_taken": _mean(taken), "avg_actions": _mean(actions),
                    "avg_death_round": _mean(deaths)})
    return out


def run_batch(inp, plugins, n, seed, on_battle=None):
    """跑 n 场（第 i 场种子 seed+i）；单场异常记 error，不影响其他场。"""
    battles, results = [], []
    wins = [0, 0]
    unsupported_by_unit = {}
    for i in range(n):
        one = copy.deepcopy(inp)
        one.setdefault("scene", {})["seed"] = seed + i
        row = {"i": i, "seed": seed + i, "winner": None, "reason": None, "rounds": None,
               "alive": None, "unsupported": 0, "error": None}
        result = None
        try:
            result = Engine(one, plugins).run()
        except Exception as e:                    # 单场失败不影响其他场（规格第三节）
            row["error"] = "运行失败：%s：%s" % (type(e).__name__, e)
        if result is not None:
            results.append(result)
            final = result.get("final") or {}
            row.update({"winner": result["winner"], "reason": result["reason"], "rounds": result["rounds"],
                        "alive": [sum(1 for u in one["units"] if u["team"] == t and final.get(u["uid"], {}).get("alive"))
                                  for t in (0, 1)],
                        "unsupported": len(result.get("unsupported") or [])})
            if result["winner"] in (0, 1):
                wins[result["winner"]] += 1
            for item in result.get("unsupported") or []:
                key = str(item.get("message", "")).split(" ", 1)[0]
                unsupported_by_unit[key] = unsupported_by_unit.get(key, 0) + 1
        battles.append(row)
        if on_battle is not None:
            on_battle(i, result, row["error"])
    ok = [b for b in battles if b["error"] is None]
    summary = {"wins": wins, "avg_rounds": _mean([b["rounds"] for b in ok]),
               "avg_alive": [_mean([b["alive"][t] for b in ok]) for t in (0, 1)],
               "failed": n - len(ok), "unsupported_total": sum(b["unsupported"] for b in ok),
               "unsupported_by_unit": unsupported_by_unit}
    return {"summary": summary, "units": summarize_units(inp, results), "battles": battles}
```

说明：`unsupported_by_unit` 的键取「不支持」消息开头的 uid（如「1:10001 缺少攻防面板…」）；消息不以 uid 开头时键就是首个词，第 2 批前端照样显示。

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交）

---

### Task 9: 服务端模拟资源与只读接口

**Files:**
- Modify: `aoqi_sim/webserver.py`、`web_main.py`
- Test: `tests/sim/test_webserver.py`（追加）

**Interfaces:**
- Consumes: Task 1 `encode`、`decode`；Task 2 `opponents_from_pcap(path, port)`、`lineup_from_opponent`；`aoqi_sim.sources.template_panel`、`aoqi_sim.progression_plugins.progression_items`；`aoqi_sim.presets.load_presets`；`aoqi_sim.plugins.load_dir`；`aoqi_client.summon.load_power_coeffs/build_atlas`；`aoqi_sim.inputs.ELEMENT_SKILLS/ELEMENT_EMPOWERMENT_SKILLS`
- Produces:
  - `class SimContext`：构造参数 `(program_dir, cache_dir, game_port=8001, loader=None)`；`loader` 为可注入的函数 `loader() -> (src, files)`，默认是 `lambda: (load_sources(fetch_all(Downloader(cache), keys=KEYS).files), 那份 files)`；方法 `src()`（第一次调用时加载并缓存，失败抛 `SimUnavailable(中文原因)`）、`plugins()`（`load_dir(program_dir/plugins)`，缓存）、`presets()`（`load_presets(program_dir/presets)`，缓存）、`handler_races()`（`set(load_handlers())`）、`summon_pairs()`（从 `files["petdataservice"]` 读 `load_power_coeffs` → `build_atlas(raw, src["dictionary"])["summoners"]` 展开成 `{(主, 契约)}`；失败返回 None 并记一次警告）、`atlas()`。
  - `make_server(root, port, web_dir, program_dir, sim=None)`：`sim` 为 `SimContext` 或 None（None 时模拟接口一律 503）。
  - 新只读接口（GET，返回 JSON）：

| 路径 | 返回 |
|---|---|
| `/api/catalog` | `{"pets": [{race_id, base_race_id, name, element, job, sex, has_template5, is_whiteboard}]}`：图鉴里 `orgName` 以「[灵初]」开头的全部记录（含白板 166645），按 raceId 升序；`has_template5` = `template_key` 在 `src["ideals"]["PET_CONFIGS"]` 中 |
| `/api/presets` | `{"scenes": [{"name": "精灵试用", "lineup": null, "plugins": {"0": [], "1": []}}, …排位赛/经典竞技场/传奇竞技场（取 presets 的 scene.lineup 与 scene.plugins）]}` |
| `/api/plugins?kind=养成` | `{"plugins": [{id, name, status}]}`：ID 以「星神:」「星灵:」「元魂:」开头的插件；`kind=场景` 时返回 ID 以「场景:」开头的插件 |
| `/api/hero-skills` | `{"skills": [{id, name, desc}]}`：图鉴灵初记录里非 0 的 `heroSkillNo`，去重，名称说明取 `src["skills"]` |
| `/api/element-skills` | `{"skills": [{id, name, modeled}]}`：`ELEMENT_SKILLS` 与 `ELEMENT_EMPOWERMENT_SKILLS` 的并集 |
| `/api/summon?owner=<raceId>` | `{"owner": 本体, "contracts": [{race_id, name, coeff}]}`（`atlas()["summoners"]` 里该本体的项；表不可用时 503） |
| `/api/unit-preview?race_id=` | `{"race_id", "panel", "template_key", "plugins": progression_items(codes, cfg, plugins)[0] 的 ID 列表, "unmodeled": …}`；无模板 5 → 404 |
| `/api/roster` | `{"pets": [{instance_id, race_id, name, power_max}]}`：读 `program_dir/output/roster.json`（即 `<root>/roster.json`）；不存在 → 404「先运行 roster_main.py 导出背包」 |
| `/api/captures` | `{"files": [{name, size, mtime}]}`：`program_dir/capture/` 下的 `*.pcapng`，按时间倒序；目录不存在返回空列表 |
| `/api/opponents?pcap=<文件名>&port=` | `{"opponents": [{uid, name, formation, warnings}]}`：`pcap` 只能是 `capture/` 里的文件名（不含路径分隔符、以 `.pcapng` 结尾，否则 400）；`port` 缺省为 `SimContext.game_port`；`formation` 来自 `lineup_from_opponent`；一个对手也没有 → 404「抓包中没有对手阵容（16_24_F/16_6_11）」 |

  - POST（本任务实现解析 JSON 的公共部分 + 两个代码转换接口）：`/api/formation/decode` 体 `{"code"}` → `{"formation": decode(code)}`（`FormationCodeError` → 400）；`/api/formation/encode` 体 `{"formation"}` → `{"code", "note": "导出代码待游戏验证"}`。POST 体上限 1 MB，`Content-Type` 必须含 `application/json`，否则 400。
  - `SimUnavailable` → 503 `{"error"}`；`LineupError` → 400 `{"error", "details"}`。
  - `web_main.py` 新参数：`--port-game`（默认 8001）、`--cache`（默认程序目录下 `cache`）；创建 `SimContext(PROGRAM_DIR, cache, port_game)` 传给 `make_server`。资源在第一次调用模拟接口时加载，启动不联网。

- [ ] **Step 1: 写失败测试**（追加到 `tests/sim/test_webserver.py`；用注入的 loader，不联网）

```python
from aoqi_sim.webserver import SimContext
from tests.sim.test_lineup import trial_src


def sim_server(tmp_path, loader=None, program_dir=None):
    root = str(tmp_path / "output")
    os.makedirs(root, exist_ok=True)
    program = program_dir or str(tmp_path)
    ctx = SimContext(program, str(tmp_path / "cache"), 8001,
                     loader=loader or (lambda: (trial_src(), {})))
    srv = make_server(root, 0, WEB_DIR, program, sim=ctx)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, "http://127.0.0.1:%d" % srv.server_address[1]


def post(url, body, ctype="application/json"):
    data = body if isinstance(body, bytes) else json.dumps(body).encode("utf-8")
    req = urllib.request.Request(url, data=data, headers={"Content-Type": ctype}, method="POST")
    try:
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read().decode("utf-8"))


def test_catalog_and_formation_roundtrip(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        status, _, body = get(base + "/api/catalog")
        pets = json.loads(body)["pets"]
        assert status == 200 and any(p["race_id"] == 166645 and p["is_whiteboard"] for p in pets)
        status, data = post(base + "/api/formation/encode", {"formation": {"ps": [{"p": 0, "r": 6982}]}})
        assert status == 200 and data["code"].startswith("AQ")
        status, data = post(base + "/api/formation/decode", {"code": data["code"]})
        assert status == 200 and data["formation"] == {"ps": [{"p": 0, "r": 6982}]}
        status, data = post(base + "/api/formation/decode", {"code": "坏"})
        assert status == 400 and data["error"]
    finally:
        srv.shutdown(); srv.server_close()


def test_sim_unavailable_is_503(tmp_path):
    def broken():
        raise OSError("断网")
    srv, base = sim_server(tmp_path, loader=broken)
    try:
        status, _, body = get(base + "/api/catalog")
        assert status == 503 and "断网" in json.loads(body)["error"]
        status, _, _ = get(base + "/api/runs")                # 查看器接口不受影响
        assert status == 200
    finally:
        srv.shutdown(); srv.server_close()


def test_post_rejects_non_json_and_large(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        assert post(base + "/api/formation/decode", b"code=1", "text/plain")[0] == 400
        assert post(base + "/api/formation/decode", b"{" + b" " * (1024 * 1024 + 1) + b"}")[0] == 400
    finally:
        srv.shutdown(); srv.server_close()


def test_captures_and_opponents_path_guard(tmp_path):
    os.makedirs(str(tmp_path / "capture"))
    (tmp_path / "capture" / "a.pcapng").write_bytes(b"")
    srv, base = sim_server(tmp_path)
    try:
        status, _, body = get(base + "/api/captures")
        assert status == 200 and [f["name"] for f in json.loads(body)["files"]] == ["a.pcapng"]
        assert get(base + "/api/opponents?pcap=../x.pcapng")[0] == 400
        assert get(base + "/api/opponents?pcap=a.txt")[0] == 400
        status, _, body = get(base + "/api/opponents?pcap=a.pcapng")
        assert status == 404 and "16_24_F" in json.loads(body)["error"]
    finally:
        srv.shutdown(); srv.server_close()


def test_roster_missing_is_404(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        status, _, body = get(base + "/api/roster")
        assert status == 404 and "roster_main.py" in json.loads(body)["error"]
    finally:
        srv.shutdown(); srv.server_close()
```

说明：空 pcapng 文件交给 `opponents_from_pcap` 可能抛 `PcapError`；接口把 `PcapError`/`MessageError` 转成 400「抓包无法解析：…」，没有对手消息（解析成功但为空）才是 404。上面测试的空文件若走 400 分支，把断言改成接受 400 或 404 二者之一，并在汇报里说明实际行为。

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**（`webserver.py` 关键结构；`api()` 分派里加 GET 新路径，`do_POST` 新增）

```python
import threading

from aoqi_client.formation_code import FormationCodeError, decode, encode
from aoqi_client.gamemsg import MessageError
from aoqi_client.panel import template_key
from aoqi_client.pcap import PcapError
from .lineup import LineupError, lineup_from_opponent

POST_LIMIT = 1024 * 1024


class SimUnavailable(Exception):
    """模拟资源（官方 SWF 等）加载失败，对应 HTTP 503。"""


class SimContext(object):
    """试用模拟器的常驻资源：第一次用到时加载，之后复用；加载失败不影响查看器接口。"""

    def __init__(self, program_dir, cache_dir, game_port=8001, loader=None):
        self.program_dir, self.cache_dir, self.game_port = program_dir, cache_dir, game_port
        self._loader = loader or self._default_loader
        self._lock = threading.Lock()
        self._loaded = None
        self._plugins = self._presets = self._pairs = None

    def _default_loader(self):
        from aoqi_client.resources import Downloader, fetch_all
        from .sources import KEYS, load_sources
        files = fetch_all(Downloader(self.cache_dir), keys=KEYS).files
        return load_sources(files), files

    def _load(self):
        with self._lock:
            if self._loaded is None:
                try:
                    self._loaded = self._loader()
                except Exception as e:
                    raise SimUnavailable("模拟资源加载失败（需要能访问官方资源或已有缓存）：%s" % e)
            return self._loaded

    def src(self):
        return self._load()[0]

    def files(self):
        return self._load()[1]

    def plugins(self):
        if self._plugins is None:
            from .plugins import load_dir
            self._plugins = load_dir(os.path.join(self.program_dir, "plugins"))
        return self._plugins

    def presets(self):
        if self._presets is None:
            from .presets import load_presets
            self._presets = load_presets(os.path.join(self.program_dir, "presets"))
        return self._presets

    def handler_races(self):
        from .handlers import load_handlers
        return set(load_handlers())

    def atlas(self):
        from aoqi_client.summon import build_atlas, load_power_coeffs
        swf = (self.files() or {}).get("petdataservice")
        if swf is None:
            raise SimUnavailable("召唤表不可用（缺少 petdataservice）")
        return build_atlas(load_power_coeffs(swf), self.src()["dictionary"])

    def summon_pairs(self):
        if self._pairs is None:
            try:
                self._pairs = {(m, c) for m, row in self.atlas()["summoners"].items() for c in row}
            except Exception:
                self._pairs = False                 # 召唤表不可用：跳过契约合法性检查
        return self._pairs or None
```

`plugins()`、`presets()` 的目录在测试里不存在时，`load_dir`/`load_presets` 的行为以现有实现为准；若它们对不存在的目录抛异常，在 `SimContext` 里捕获后返回空字典 `{}`。`presets()` 同理。

GET 路由（加在 `api()` 的 `/api/replay` 分支之后；`sim` 为 None 时抛 `SimUnavailable("服务未启用模拟功能")`）：按上面接口表逐个实现，每个一个小函数（`_catalog(sim)`、`_scene_list(sim)`、`_plugin_list(sim, kind)`、`_hero_skills(sim)`、`_element_skills(sim)`、`_summon(sim, owner)`、`_unit_preview(sim, race)`、`_roster(sim)`、`_captures(sim)`、`_opponents(sim, name, port)`）。示例：

```python
def _catalog(sim):
    src = sim.src()
    configs = (src.get("ideals") or {}).get("PET_CONFIGS") or {}
    pets = []
    for key, pet in (src.get("dictionary") or {}).items():
        name = pet.get("orgName") or ""
        if not name.startswith("[灵初]"):
            continue
        race = int(key)
        pets.append({"race_id": race, "base_race_id": int(pet.get("groupRaceId") or 0) or race, "name": name,
                     "element": pet.get("attributes"), "job": pet.get("job"), "sex": pet.get("sex"),
                     "has_template5": template_key(race, src["dictionary"]) in configs,
                     "is_whiteboard": race == 166645})
    pets.sort(key=lambda p: p["race_id"])
    return {"pets": pets}


def _opponents(sim, name, port):
    if not name or "/" in name or "\\" in name or not name.endswith(".pcapng"):
        raise WebDataError("抓包文件名不合法：%s" % name)
    path = os.path.join(sim.program_dir, "capture", name)
    if not os.path.isfile(path):
        raise NotFound("找不到抓包：%s" % name)
    from .opponents import opponents_from_pcap
    try:
        found = opponents_from_pcap(path, port or sim.game_port)
    except (PcapError, MessageError, ValueError) as e:
        raise WebDataError("抓包无法解析：%s" % e)
    if not found:
        raise NotFound("抓包中没有对手阵容（16_24_F/16_6_11）")
    out = []
    for uid, opp in found.items():
        formation, _units, _p, extra, warnings = lineup_from_opponent(sim.src(), opp)
        out.append({"uid": uid, "name": opp.get("name"), "formation": formation, "extra": extra,
                    "warnings": warnings})
    return {"opponents": out}
```

`do_POST`：读取 `Content-Length`（缺失或 > `POST_LIMIT` → 400「请求体过大或缺少长度」）、检查 `Content-Type` 含 `application/json`、`json.loads`（失败 400），再按路径分派；未知路径 404。异常映射：`WebDataError`/`LineupError`（400，`LineupError` 带 `details`）、`FormationCodeError`（400）、`NotFound`（404）、`SimUnavailable`（503）、其余 `ValueError`（500）。GET 也补上 `SimUnavailable` → 503、`LineupError` → 400 的映射。

- [ ] **Step 4: 实现 `web_main.py` 参数**

```python
    p.add_argument("--port-game", type=int, default=8001, help="解析抓包时的游戏服务器端口，默认 8001")
    p.add_argument("--cache", default=None, help="官方资源缓存目录，默认程序目录下的 cache")
    ...
    cache = a.cache if a.cache is not None else os.path.join(PROGRAM_DIR, "cache")
    sim = SimContext(PROGRAM_DIR, cache, a.port_game)
    server = make_server(root, a.port, os.path.join(PROGRAM_DIR, "web"), PROGRAM_DIR, sim=sim)
```

- [ ] **Step 5: 跑测试确认通过**；**Step 6: 全量测试**（不提交）

---

### Task 10: 模拟运行、回放读取、阵容保存接口

**Files:**
- Modify: `aoqi_sim/webserver.py`
- Test: `tests/sim/test_webserver.py`（追加）

**Interfaces:**
- Consumes: Task 6 `trial_input`、Task 7 `pvp_input`、Task 8 `run_batch`、Task 9 `SimContext` 与 POST 公共部分
- Produces:
  - `POST /api/simulate`，体 `{"scene", "left", "right", "n", "seed"}`：
    - `n` 必须是 1–200 的整数（默认 10），`seed` 为整数或 null（null 时取 `int(time.time())`）；否则 400，不写文件。
    - `scene` 为「精灵试用」时 `trial_input(src, left, right, scene, presets, plugins, handler_races, summon_pairs)`；为 PVP 场景时要求 `left.pvp = {"code", "instance_choice"?}`、`right.pvp = {"pcap", "uid", "port"?}`：读 `<root>/roster.json`（缺失 404）、按 Task 9 的规则读抓包并取出 `uid` 对应的对手（没有 → 404「抓包中没有该对手」），调用 `pvp_input`。
    - 运行目录 `<root>/sim/web/runs/<YYYYmmdd-HHMMSS>`（同名已存在时加 `-2`、`-3`…）：写 `input.json`、每场 `battle-<i>.json`（`{"winner","reason","rounds","log","unsupported","final","seed"}`，失败场写 `{"error", "seed"}`）、`summary.json`（即返回体）。写文件用「先写临时文件再 `os.replace`」。
    - 返回规格第三节的结果结构：`{"run": "sim/web/runs/…", "scene", "n", "seed", "summary", "units", "battles", "warnings"}`；PVP 时另加 `"enemy_formation"`。
  - `GET /api/sim-battle?run=<相对 root 的运行目录>&i=<场次>`：`run` 走 `webdata.resolve` 且必须以 `sim/web/runs/` 开头；返回 `{"units": [...], "log", "winner", "reason", "unsupported"}`，`units` 从该运行的 `input.json` 取，字段同查看器 `/api/replay`（`webdata.UNIT_FIELDS` + `max_hp`）；场次文件不存在 404；失败场返回 404「该场运行失败：…」。
  - `GET /api/sim-runs`：`{"runs": [{"run", "mtime", "scene", "n", "wins"}]}`，读各运行的 `summary.json`，按时间倒序。
  - `GET /api/lineups` → 读 `<root>/sim/web/lineups.json`（不存在返回 `{"left": [null×5], "right": [null×5]}`）；`POST /api/lineups` 体 `{"left": [5 项], "right": [5 项]}`（每项为 Side 或 null，长度必须为 5）→ 写回并返回同样内容。

- [ ] **Step 1: 写失败测试**

```python
from tests.sim.test_lineup import WB, side


def test_simulate_trial_writes_run_and_battle(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        body = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]),
                "right": side([{"p": 4, "r": 166645}], {"p4": WB}), "n": 2, "seed": 5}
        status, data = post(base + "/api/simulate", body)
        assert status == 200, data
        assert data["n"] == 2 and [b["seed"] for b in data["battles"]] == [5, 6]
        assert data["run"].startswith("sim/web/runs/")
        run_dir = os.path.join(str(tmp_path / "output"), *data["run"].split("/"))
        assert os.path.isfile(os.path.join(run_dir, "input.json"))
        status, _, raw_body = get(base + "/api/sim-battle?run=%s&i=1" % data["run"])
        battle = json.loads(raw_body)
        assert status == 200 and battle["log"] and {u["uid"] for u in battle["units"]} == {"0:100", "1:104"}
        status, _, raw_body = get(base + "/api/sim-runs")
        assert json.loads(raw_body)["runs"][0]["run"] == data["run"]
    finally:
        srv.shutdown(); srv.server_close()


def test_simulate_rejects_bad_body(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        good = {"scene": "精灵试用", "left": side([{"p": 0, "r": 6982}]), "right": side([{"p": 0, "r": 6982}])}
        for bad in (dict(good, n=0), dict(good, n=201), dict(good, n="3"), dict(good, seed="x")):
            assert post(base + "/api/simulate", bad)[0] == 400
        status, data = post(base + "/api/simulate", dict(good, right=side([{"p": 4, "r": 166645}])))
        assert status == 400 and any("白板" in d for d in data["details"])
        assert not os.path.exists(os.path.join(str(tmp_path / "output"), "sim", "web", "runs"))
    finally:
        srv.shutdown(); srv.server_close()


def test_sim_battle_path_guard(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        assert get(base + "/api/sim-battle?run=regress/x&i=0")[0] == 400
        assert get(base + "/api/sim-battle?run=../x&i=0")[0] == 400
        assert get(base + "/api/sim-battle?run=sim/web/runs/none&i=0")[0] == 404
    finally:
        srv.shutdown(); srv.server_close()


def test_lineups_roundtrip(tmp_path):
    srv, base = sim_server(tmp_path)
    try:
        status, _, raw_body = get(base + "/api/lineups")
        assert json.loads(raw_body) == {"left": [None] * 5, "right": [None] * 5}
        payload = {"left": [side([{"p": 0, "r": 6982}])] + [None] * 4, "right": [None] * 5}
        assert post(base + "/api/lineups", payload) == (200, payload)
        assert post(base + "/api/lineups", {"left": [], "right": []})[0] == 400
        status, _, raw_body = get(base + "/api/lineups")
        assert json.loads(raw_body) == payload
    finally:
        srv.shutdown(); srv.server_close()
```

- [ ] **Step 2: 跑测试确认失败**

- [ ] **Step 3: 实现**：按上面接口说明写 `_simulate(sim, root, body)`、`_sim_battle(sim, root, run, i)`、`_sim_runs(root)`、`_lineups_get(root)`、`_lineups_post(root, body)`，各自一个函数；`_simulate` 的流程：校验 `n`/`seed` → 构建输入（`trial_input`/`pvp_input`，`LineupError` 直接抛给分派层）→ 建运行目录 → `run_batch(inp, sim.plugins(), n, seed, on_battle=写 battle 文件)` → 写 `summary.json` → 返回。写文件的公共函数：

```python
def _write_json(path, data):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, ensure_ascii=False, default=str)
    os.replace(tmp, path)
```

运行目录必须由 `webdata.resolve(root, "sim/web/runs/<名>")` 得到（保证在 root 内）。

- [ ] **Step 4: 跑测试确认通过**；**Step 5: 全量测试**（不提交），按回复格式汇报。

---

## 自查记录（计划作者）

- 规格覆盖：第二节架构（SimContext 懒加载、写入范围）→ Task 9/10；第三节 Side（修正后结构）→ Task 4/5/6，模拟请求与结果 → Task 8/10；第四节接口表 → Task 9（只读、代码转换）+ Task 10（运行、回放、阵容、运行列表）；第五节 lineup/batch/encode → Task 1–8；第七节测试 → 各任务；第八节分批 → 本计划只含第 1 批。
- 规格之外的细化：`_apply_formation_code` 增加 `team` 参数（Task 3）；`opponents_from_pcap` 增加 `port`（Task 2）；对手消息字段含义已用真实抓包核对（`ps` 第 i 项 = i 号格、`sepi` 契约、`cepi` 同格附属）；白板 raceId 166645、job 32 → 魔法、开战生命 = 设定值 + 5544（近似）；单位 fighter_id 规则（主 100+格、关联 200+格）。
- 已知留给第 2 批或后续：PVP 我方阵型加成从界面传入（本批固定 0）；批量 > 50 场的进度提示；前端全部内容。
