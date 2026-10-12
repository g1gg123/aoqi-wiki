# -*- coding: utf-8 -*-
"""元能技上阵元素师授予与多幻元技生效测试（规格 2026-10-12）。

覆盖：
1. `element_skill_of` 皮肤优先、回退本体、类型 2 不算元素技、配置缺失返回 None；
   `element_skill_holders` 皮肤归本体去重；
2. 试用与 PVP 我方：上阵持有者 → 通过；未上阵 → 拒绝（中文错误含技能号）；
   配置不可用 → 只警告；
3. 两只幻元师各一条幻元技条目 → 拒绝；`_apply_formation_code` 收到两条幻元技时只改第一只的属性；
   同一格两条 → 拒绝；
4. `/api/catalog` 行带 `element_skill`、`/api/element-skills` 的 `skills[]` 带 `holders`；
5. 对手 tsd 含两只幻元师时 `extra["self_elements"]` 只有一条、`self_element` 是第一条。
"""
import base64
import copy
import json
import pytest

from aoqi_client.formation_code import decode
from aoqi_sim import webserver
from aoqi_sim.inputs import _apply_formation_code
from aoqi_sim.lineup import _validate_decoded_formation, lineup_from_opponent, validate_side
from aoqi_sim.transform import (
    element_skill_holders,
    element_skill_no,
    element_skill_of,
    self_element_holders,
    self_element_skill_no,
    self_element_skill_of,
)
from tests.sim.test_lineup import trial_src
from tests.sim.test_self_element_skill import opp_src
from tests.sim.test_webserver import get, sim_server


def opponent(tsd, records, ps="1317#0#0#0#0#0#0#0#0"):
    return {
        "uid": 77,
        "name": "合成对手",
        "cf": {"ps": ps, "hs": 0, "pcs": 0, "tsd": tsd, "addpi": 0},
        "records": {r["id"]: r for r in records},
    }


def opp_record(iid, race, **extra):
    record = {
        "id": iid,
        "r": race,
        "lv": 120,
        "ip": "120#0#0#0#0#0#0#120#100#100#100#100",
        "shenjue": "1042#1#12|8:7",
        "sgs": "66:8:66",
        "astrolabe": "",
        "badge": "",
        "ns": 100000 + race,
        "us": 200000 + race,
        "sepi": -1,
        "cepi": -1,
        "srpi": -1,
    }
    record.update(extra)
    return record

# ---------------------------------------------------------------- 合成测试数据
SKILL_ELEMENT_ISAAC = 507006      # 灵初王者以撒转化技（类型 0 = 元素技）
SKILL_EMPOWER_KING = 506496       # 王者赋能技（类型 1 = 赋能技）
SKILL_SELF_KHUNWU = 507560        # 灵初黑金昆吾幻元技（类型 2 = 幻元技），属性 21 神草、22 神水
SKILL_SELF_YAMI = 507390          # 灵初亚咪幻元技（类型 2 = 幻元技），属性 21-25, 28

TRANSFORM_SKILLS = {
    SKILL_ELEMENT_ISAAC: {
        "id": SKILL_ELEMENT_ISAAC,
        "name": "灵初王者以撒转化技",
        "desc": "将一只精灵变为神灵",
        "type": 0,
        "effects": ["ARR_RACE_TYPE:26:ALL:"],
        "attributes": [],
    },
    SKILL_EMPOWER_KING: {
        "id": SKILL_EMPOWER_KING,
        "name": "王者赋能技",
        "desc": "赋予一只精灵特殊能力",
        "type": 1,
        "effects": ["ENERGIZE::ALL:"],
        "attributes": [],
    },
    SKILL_SELF_KHUNWU: {
        "id": SKILL_SELF_KHUNWU,
        "name": "灵初黑金昆吾幻元技",
        "desc": "将自身变换属性",
        "type": 2,
        "effects": ["SELF_RACE_TYPE:21:SELF:", "SELF_RACE_TYPE:22:SELF:"],
        "attributes": [21, 22],
    },
    SKILL_SELF_YAMI: {
        "id": SKILL_SELF_YAMI,
        "name": "灵初亚咪幻元技",
        "desc": "将自身变换属性",
        "type": 2,
        "effects": ["SELF_RACE_TYPE:%d:SELF:" % x for x in (21, 22, 23, 24, 25, 28)],
        "attributes": [21, 22, 23, 24, 25, 28],
    },
}

DICTIONARY = {
    # 7505 以撒（本体，持有 507006 元素技）
    "7505": {
        "raceId": 7505,
        "groupRaceId": 0,
        "orgName": "[灵初]王者以撒",
        "job": "29-21",
        "attributes": "21",
        "transformSkillNo": SKILL_ELEMENT_ISAAC,
    },
    # 7506 以撒皮肤（没有自己的 transformSkillNo，回退本体 7505）
    "7506": {
        "raceId": 7506,
        "groupRaceId": 7505,
        "orgName": "以撒皮肤A",
        "job": "29-21",
        "attributes": "21",
        "transformSkillNo": 0,
    },
    # 7507 以撒皮肤（皮肤有自己的 transformSkillNo 506496 赋能技，皮肤优先）
    "7507": {
        "raceId": 7507,
        "groupRaceId": 7505,
        "orgName": "以撒皮肤B",
        "job": "29-21",
        "attributes": "21",
        "transformSkillNo": SKILL_EMPOWER_KING,
    },
    # 7560 昆吾（本体，持有 507560 幻元技，类型 2）
    "7560": {
        "raceId": 7560,
        "groupRaceId": 0,
        "orgName": "[灵初]创始开初·昆吾",
        "job": "42,28-23",
        "attributes": "23",
        "transformSkillNo": SKILL_SELF_KHUNWU,
    },
    # 7390 亚咪（本体，持有 507390 幻元技，类型 2）
    "7390": {
        "raceId": 7390,
        "groupRaceId": 0,
        "orgName": "[灵初]奥秘栖心·小亚咪",
        "job": "43-31",
        "attributes": "26",
        "transformSkillNo": SKILL_SELF_YAMI,
    },
    # 9999 普通精灵（无转换技）
    "9999": {
        "raceId": 9999,
        "groupRaceId": 0,
        "orgName": "普通精灵",
        "job": "31",
        "attributes": "21",
        "transformSkillNo": 0,
    },
}


def formation_code(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


def make_src():
    return {
        "dictionary": dict(DICTIONARY),
        "transform_skills": dict(TRANSFORM_SKILLS),
        "skills": {},
    }


# ---------------------------------------------------------------- 1. 后端数据纯函数
def test_element_skill_of_皮肤优先与回退本体及去重():
    """覆盖条目 1：

    - `element_skill_of` 皮肤优先、回退本体、类型 2 不算元素技、配置缺失返回 None；
    - `element_skill_holders` 皮肤归本体去重。
    """
    src = make_src()

    # 1. 皮肤优先：7507 皮肤自己的 transformSkillNo 是 506496（类型 1）
    skill_7507 = element_skill_of(src, 7507)
    assert skill_7507 is not None
    assert skill_7507["id"] == SKILL_EMPOWER_KING
    assert element_skill_no(src, 7507) == SKILL_EMPOWER_KING

    # 2. 回退本体：7506 皮肤没有 transformSkillNo，看 groupRaceId 7505
    skill_7506 = element_skill_of(src, 7506)
    assert skill_7506 is not None
    assert skill_7506["id"] == SKILL_ELEMENT_ISAAC
    assert element_skill_no(src, 7506) == SKILL_ELEMENT_ISAAC

    # 3. 本体：7505 拥有 507006
    skill_7505 = element_skill_of(src, 7505)
    assert skill_7505 is not None
    assert skill_7505["id"] == SKILL_ELEMENT_ISAAC

    # 4. 类型 2 不算元素技：7560 持有 507560（类型 2），element_skill_of 应返回 None
    assert element_skill_of(src, 7560) is None
    assert element_skill_no(src, 7560) is None
    # 但 self_element_skill_of 能拿到
    assert self_element_skill_of(src, 7560) is not None

    # 5. 配置缺失返回 None
    assert element_skill_of(src, 9999) is None
    assert element_skill_of(src, 12345) is None
    assert element_skill_of({}, 7505) is None
    assert element_skill_of(None, 7505) is None

    # 6. element_skill_holders：皮肤按 groupRaceId 归本体去重，只收类型 0/1
    holders = element_skill_holders(src)
    assert SKILL_ELEMENT_ISAAC in holders
    # 7505 本体与 7506 皮肤都指向 507006，但本体去重后只有 [7505]
    assert holders[SKILL_ELEMENT_ISAAC] == [7505]
    # 7507 皮肤拥有 506496，归到本体 7505
    assert holders[SKILL_EMPOWER_KING] == [7505]
    # 类型 2 的幻元技不在 element_skill_holders 中
    assert SKILL_SELF_KHUNWU not in holders
    assert SKILL_SELF_YAMI not in holders


# ---------------------------------------------------------------- 2. 试用与 PVP 我方校验
def test_试用与_PVP_我方校验元能技持有者():
    """覆盖条目 2：

    - 上阵持有者 → 通过；
    - 未上阵 → 拒绝（中文错误含技能号）；
    - 配置不可用 → 只警告。
    """
    src = make_src()

    # ---- 试用（validate_side）----
    # 1. 上阵持有者（7505 在 0 号格，元能技选 507006）→ 通过
    good_side = {
        "formation": {
            "ps": [{"p": 0, "r": 7505}],
            "sc": {"ts": {"s": [{"i": SKILL_ELEMENT_ISAAC, "s": [{"p": 0, "i": 0}]}]}},
        },
        "extras": {},
        "affix": 0,
    }
    assert validate_side(src, good_side, 0) == []

    # 2. 未上阵持有者（上阵 7560，但选了 507006）→ 拒绝，含技能号
    bad_side = {
        "formation": {
            "ps": [{"p": 0, "r": 7560}],
            "sc": {"ts": {"s": [{"i": SKILL_ELEMENT_ISAAC, "s": [{"p": 0, "i": 0}]}]}},
        },
        "extras": {},
        "affix": 0,
    }
    errors = validate_side(src, bad_side, 0)
    assert errors
    assert any(str(SKILL_ELEMENT_ISAAC) in e and "需要上阵持有它的元素师" in e for e in errors), errors

    # 3. 转换技配置表不可用（transform_skills 为 None 或空）→ 只警告，不拒绝
    src_no_cfg = dict(src, transform_skills=None)
    warnings = []
    errors_no_cfg = validate_side(src_no_cfg, bad_side, 0, warnings=warnings)
    assert errors_no_cfg == [], "配置不可用时不应拒绝"
    assert any("转换技配置不可用，无法校验元能技施放者" in w for w in warnings), warnings

    # ---- PVP 我方（_validate_decoded_formation）----
    roster = {
        "pets": [
            {"instance_id": 101, "race_id": 7505, "name": "以撒", "power": 1, "hp": 1, "speed": 1, "raw": {}},
            {"instance_id": 102, "race_id": 7560, "name": "昆吾", "power": 1, "hp": 1, "speed": 1, "raw": {}},
        ]
    }
    # 上阵持有者代码
    code_good = formation_code("{ps[{p0r7505}]sc{ts{s[{s[{p0i0}]i507006}]}}}")
    assert _validate_decoded_formation(src, code_good, roster, name="我方") == []

    # 未上阵持有者代码（阵型只有 7560，元能技 507006）
    code_bad = formation_code("{ps[{p0r7560}]sc{ts{s[{s[{p0i0}]i507006}]}}}")
    pvp_errors = _validate_decoded_formation(src, code_bad, roster, name="我方")
    assert any(str(SKILL_ELEMENT_ISAAC) in e and "需要上阵持有它的元素师" in e for e in pvp_errors), pvp_errors

    # PVP 配置不可用 → 只警告，不拒绝
    pvp_warnings = []
    pvp_errors_no_cfg = _validate_decoded_formation(src_no_cfg, code_bad, roster, name="我方", warnings=pvp_warnings)
    assert pvp_errors_no_cfg == []
    assert any("转换技配置不可用，无法校验元能技施放者" in w for w in pvp_warnings), pvp_warnings


# ---------------------------------------------------------------- 3. 多幻元师生效与同格拒绝
def test_多只幻元师只生效第一只与同格两条拒绝():
    """覆盖条目 3（更新为一阵只能一个幻元技生效）：

    - 两只幻元师各一条幻元技条目 → 校验拒绝（报错含两个格号）；
    - `_apply_formation_code` 收到两条幻元技时只改第一只的属性、第二只忽略并警告、`self_element_skills` 只有 1 条；
    - 同一格两条 → 拒绝（报错含两个格号）。
    """
    src = make_src()

    # 1. 阵型：0 号格昆吾（原属性 23），1 号格亚咪（原属性 26）
    # 昆吾 507560 选下标 0（属性 21 神草）；亚咪 507390 选下标 3（属性 24 神暗）
    text_two = "{v0ps[{p0r7560}{p1r7390}]sc{ts{s[{s[{p0i0}]i507560}{s[{p1i3}]i507390}]}}}"
    code_two = formation_code(text_two)
    decoded_two = decode(code_two)

    side_two = {"formation": decoded_two, "extras": {}, "affix": 0}
    errors = validate_side(src, side_two, 0)
    assert any("一阵只能有一个幻元技生效（现有 2 条：1 号格、2 号格）" in e for e in errors), errors

    # 运行 _apply_formation_code
    units = [
        {"uid": "0:1", "team": 0, "race_id": 7560, "base_race_id": 7560, "slot": 0,
         "element": "23", "name": "昆吾", "plugins": [], "fighter_id": 0},
        {"uid": "0:2", "team": 0, "race_id": 7390, "base_race_id": 7390, "slot": 1,
         "element": "26", "name": "亚咪", "plugins": [], "fighter_id": 1},
    ]
    warnings = []
    metadata = _apply_formation_code(src, code_two, decoded_two, units, warnings)

    # 只有第一只的开战属性改了，第二只未改且有忽略警告
    assert units[0]["element"] == "21"
    assert units[1]["element"] == "26"
    assert any("一阵只能有一个幻元技生效，已忽略 507390（2 号格）" in w for w in warnings), warnings

    # metadata["self_element_skills"] 只记录第一条生效条目
    self_skills = metadata.get("self_element_skills") or []
    assert len(self_skills) == 1
    assert self_skills[0]["skill_id"] == SKILL_SELF_KHUNWU
    assert self_skills[0]["element"] == "21"

    # 2. 同一施放者格两条幻元技条目 → 拒绝（「一阵只能有一个幻元技生效（现有 2 条：1 号格、1 号格）」）
    text_dup = "{v0ps[{p0r7560}]sc{ts{s[{s[{p0i0}]i507560}{s[{p0i1}]i507560}]}}}"
    code_dup = formation_code(text_dup)
    decoded_dup = decode(code_dup)
    side_dup = {"formation": decoded_dup, "extras": {}, "affix": 0}
    dup_errors = validate_side(src, side_dup, 0)
    assert any("一阵只能有一个幻元技生效（现有 2 条：1 号格、1 号格）" in e for e in dup_errors), dup_errors


# ---------------------------------------------------------------- 4. 接口字段测试
def test_接口字段带_element_skill_与_holders(tmp_path):
    """覆盖条目 4：

    - `/api/catalog` 行带 `element_skill`；
    - `/api/element-skills` 的 `skills[]` 带 `holders`。
    """
    def loader():
        src = trial_src()
        src["dictionary"].update(DICTIONARY)
        src["transform_skills"] = dict(TRANSFORM_SKILLS)
        return src, {}

    srv, base = sim_server(tmp_path, loader=loader)
    try:
        # /api/catalog
        status, _, body = get(base + "/api/catalog?race=7505,7560")
        assert status == 200
        data = json.loads(body)
        pets = {p["race_id"]: p for p in data.get("pets") or []}

        # 7505 是元素师，带 element_skill
        assert pets[7505]["element_skill"] == SKILL_ELEMENT_ISAAC
        assert pets[7505]["self_element_skill"] is None

        # 7560 是幻元师，带 self_element_skill
        assert pets[7560]["self_element_skill"] == SKILL_SELF_KHUNWU
        assert pets[7560]["element_skill"] is None

        # /api/element-skills
        status, _, body = get(base + "/api/element-skills")
        assert status == 200
        skills_data = json.loads(body)
        ele_skills = {s["id"]: s for s in skills_data.get("skills") or []}

        # 507006 在 skills 列表中，且每项包含 holders 字段
        assert SKILL_ELEMENT_ISAAC in ele_skills
        assert "holders" in ele_skills[SKILL_ELEMENT_ISAAC]
        assert ele_skills[SKILL_ELEMENT_ISAAC]["holders"] == [7505]
        assert "modeled" in ele_skills[SKILL_ELEMENT_ISAAC]
        assert "name" in ele_skills[SKILL_ELEMENT_ISAAC]
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 5. 对手两只幻元师 tsd 测试
def test_对手_tsd_含两只幻元师时_self_elements_只有一条且_self_element_为第一条():
    """覆盖条目 5（更新为一阵只能一个幻元技生效）：

    - 对手 tsd 含两只幻元师时 `extra["self_elements"]` 只有一条；
    - `self_element` 是第一条，第二条被忽略并警告。
    """
    opp = opponent(
        "$507560&1317:0$507390&1318:3",
        [opp_record(1317, 7560, rt="23"), opp_record(1318, 7390, rt="26")],
        ps="1317#1318#0#0#0#0#0#0#0",
    )
    src = opp_src()
    src["dictionary"]["7390"] = {
        "raceId": 7390,
        "groupRaceId": 0,
        "attributes": "26",
        "job": "43-31",
        "orgName": "小亚咪",
        "norSkillNo": 0,
        "ultSkillNo": 0,
        "legendSkillNo": None,
        "transformSkillNo": SKILL_SELF_YAMI,
    }
    src["base"][7390] = copy.deepcopy(src["base"][6982])
    src["transform_skills"][SKILL_SELF_YAMI] = TRANSFORM_SKILLS[SKILL_SELF_YAMI]

    _formation, units, _progressions, extra, _warnings = lineup_from_opponent(src, opp)

    # 验证 self_elements 只有一条
    self_elements = extra.get("self_elements") or []
    assert len(self_elements) == 1

    # self_element 是第一条
    assert extra.get("self_element") == self_elements[0]

    # 第一条对应 1317 昆吾（507560 下标 0 → 21 神草）
    assert self_elements[0]["skill_id"] == SKILL_SELF_KHUNWU
    assert self_elements[0]["instance_id"] == 1317
    assert self_elements[0]["element"] == "21"
    assert next(u for u in units if u["uid"] == "1:1317")["element"] == "21"

    # 第二条 1318 亚咪被忽略，保持原属性 26，并追加警告
    assert next(u for u in units if u["uid"] == "1:1318")["element"] == "26"
    assert any("一阵只能有一个幻元技生效，已忽略 507390（2 号格）" in w for w in _warnings), _warnings
