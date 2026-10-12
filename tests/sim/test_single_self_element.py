# -*- coding: utf-8 -*-
"""一阵只能一个幻元技生效与元能技官方转换属性测试（规格 2026-10-12）。

覆盖：
1. 试用与 PVP 我方：两条幻元技 → 拒绝（报错含两个格号）；一条 → 通过；
2. `_apply_formation_code` 收到两条幻元技时只改第一只的属性、有忽略警告、`self_element_skills` 只有 1 条；
3. 对手 tsd 两只幻元师 → `self_elements` 长度 1、有警告；
4. `element_skill_attribute`：类型 0 返回属性、类型 1/2/未知返回 None；`/api/element-skills` 的 `skills[]` 带 `type`/`element`/`element_name`；
5. 内置属性与官方配置不一致时按官方配置改属性并警告。
"""
import base64
import copy
import json
import pytest

from aoqi_client.formation_code import decode
from aoqi_sim import jobs, webserver
from aoqi_sim.inputs import _apply_formation_code, ELEMENT_SKILLS
from aoqi_sim.lineup import validate_side, _validate_decoded_formation, lineup_from_opponent
from aoqi_sim.transform import element_skill_attribute, element_attribute_of_effects
from tests.sim.test_lineup import trial_src
from tests.sim.test_self_element_skill import opp_src, opp_record
from tests.sim.test_webserver import get, sim_server


SKILL_ELEMENT_ISAAC = 507006      # 以撒转化技（类型 0 = 元素技，内置属性 26 神光）
SKILL_EMPOWER_KING = 506496       # 王者赋能技（类型 1 = 赋能技）
SKILL_SELF_KHUNWU = 507560        # 昆吾幻元技（类型 2 = 幻元技），属性 21 神草、22 神水
SKILL_SELF_YAMI = 507390          # 亚咪幻元技（类型 2 = 幻元技），属性 21-25, 28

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
    "7505": {
        "raceId": 7505,
        "groupRaceId": 0,
        "orgName": "[灵初]王者以撒",
        "job": "29-21",
        "attributes": "21",
        "transformSkillNo": SKILL_ELEMENT_ISAAC,
    },
    "7560": {
        "raceId": 7560,
        "groupRaceId": 0,
        "orgName": "[灵初]创始开初·昆吾",
        "job": "42,28-23",
        "attributes": "23",
        "transformSkillNo": SKILL_SELF_KHUNWU,
    },
    "7390": {
        "raceId": 7390,
        "groupRaceId": 0,
        "orgName": "[灵初]奥秘栖心·小亚咪",
        "job": "43-31",
        "attributes": "26",
        "transformSkillNo": SKILL_SELF_YAMI,
    },
}


def formation_code(text):
    return "AQ" + base64.b64encode(text.encode("ascii")).decode("ascii") + "LEGEND"


def opponent(tsd, records, ps="1317#0#0#0#0#0#0#0#0"):
    return {
        "cf": {"ps": ps, "hs": 0, "pcs": 0, "tsd": tsd, "addpi": 0},
        "records": {r["id"]: r for r in records},
    }


def make_src():
    return {
        "dictionary": dict(DICTIONARY),
        "transform_skills": dict(TRANSFORM_SKILLS),
        "skills": {
            str(SKILL_ELEMENT_ISAAC): {"name": "灵初王者以撒转化技"},
            str(SKILL_EMPOWER_KING): {"name": "王者赋能技"},
        },
    }


# ---------------------------------------------------------------- 1. 试用与 PVP 我方校验
def test_试用与_pvp_我方两条幻元技拒绝一条通过():
    """覆盖条目 1：

    - 试用与 PVP 我方：两条幻元技 → 拒绝（报错含两个格号，升序）；
    - 一条幻元技 → 通过。
    """
    src = make_src()

    # 4 号格（5 号格，昆吾 7560）与 8 号格（9 号格，亚咪 7390）
    text_two = "{v0ps[{p4r7560}{p8r7390}]sc{ts{s[{s[{p4i0}]i507560}{s[{p8i3}]i507390}]}}}"
    code_two = formation_code(text_two)
    decoded_two = decode(code_two)

    # 1.1 试用校验两条幻元技 → 拒绝，报错含 5 号格、9 号格
    side_two = {"formation": decoded_two, "extras": {}, "affix": 0}
    errors_trial = validate_side(src, side_two, 0)
    assert any("左阵：一阵只能有一个幻元技生效（现有 2 条：5 号格、9 号格）" in e for e in errors_trial), errors_trial

    # 1.2 PVP 我方校验两条幻元技 → 拒绝，报错含 5 号格、9 号格
    roster = {
        "pets": [
            {"instance_id": 101, "race_id": 7560, "name": "昆吾", "power": 1, "hp": 1, "speed": 1, "raw": {}},
            {"instance_id": 102, "race_id": 7390, "name": "亚咪", "power": 1, "hp": 1, "speed": 1, "raw": {}},
        ]
    }
    errors_pvp = _validate_decoded_formation(src, code_two, roster, name="我方")
    assert any("我方：一阵只能有一个幻元技生效（现有 2 条：5 号格、9 号格）" in e for e in errors_pvp), errors_pvp

    # 1.3 只有一条幻元技 → 试用与 PVP 均通过
    text_one = "{v0ps[{p4r7560}]sc{ts{s[{s[{p4i0}]i507560}]}}}"
    code_one = formation_code(text_one)
    decoded_one = decode(code_one)
    side_one = {"formation": decoded_one, "extras": {}, "affix": 0}

    assert validate_side(src, side_one, 0) == []
    assert _validate_decoded_formation(src, code_one, roster, name="我方") == []


# ---------------------------------------------------------------- 2. _apply_formation_code 多幻元技
def test_apply_formation_code_两条幻元技只应用第一条且追加警告():
    """覆盖条目 2：

    - `_apply_formation_code` 收到两条幻元技时只改第一只的属性；
    - 后续幻元技条目不改属性，追加警告「一阵只能有一个幻元技生效，已忽略 <技能号>（N 号格）」；
    - `metadata["self_element_skills"]` 只有真正生效的那 1 条。
    """
    src = make_src()
    # 4 号格（5 号格，昆吾）与 8 号格（9 号格，亚咪）
    text_two = "{v0ps[{p4r7560}{p8r7390}]sc{ts{s[{s[{p4i0}]i507560}{s[{p8i3}]i507390}]}}}"
    code_two = formation_code(text_two)
    decoded_two = decode(code_two)

    units = [
        {"uid": "0:1", "team": 0, "race_id": 7560, "base_race_id": 7560, "slot": 4,
         "element": "23", "name": "昆吾", "plugins": [], "fighter_id": 0},
        {"uid": "0:2", "team": 0, "race_id": 7390, "base_race_id": 7390, "slot": 8,
         "element": "26", "name": "亚咪", "plugins": [], "fighter_id": 1},
    ]
    warnings = []
    metadata = _apply_formation_code(src, code_two, decoded_two, units, warnings)

    # 只有第一只昆吾变属性（23 -> 21 神草）
    assert units[0]["element"] == "21"
    # 第二只亚咪不变（保持 26）
    assert units[1]["element"] == "26"

    # 有忽略警告，格号为 p+1 = 9 号格
    assert any("一阵只能有一个幻元技生效，已忽略 507390（9 号格）" in w for w in warnings), warnings

    # metadata["self_element_skills"] 只有 1 条
    self_skills = metadata.get("self_element_skills") or []
    assert len(self_skills) == 1
    assert self_skills[0]["skill_id"] == SKILL_SELF_KHUNWU
    assert self_skills[0]["element"] == "21"


# ---------------------------------------------------------------- 3. 对手 tsd 两只幻元师
def test_对手_tsd_两只幻元师只应用第一条且警告():
    """覆盖条目 3：

    - 对手 tsd 含两只幻元师时，只应用第一条生效的幻元技；
    - 后续给同样口径警告并跳过；
    - `extra["self_elements"]` 长度 1；`extra["self_element"]` 是那一条。
    """
    # 昆吾在 slot 4（5 号格），亚咪在 slot 8（9 号格）
    opp = opponent(
        "$507560&1317:0$507390&1318:3",
        [opp_record(1317, 7560, rt="23"), opp_record(1318, 7390, rt="26")],
        ps="0#0#0#0#1317#0#0#0#1318",
    )
    src = opp_src()
    src["dictionary"]["7390"] = DICTIONARY["7390"]
    src["base"][7390] = copy.deepcopy(src["base"][6982])
    src["transform_skills"][SKILL_SELF_YAMI] = TRANSFORM_SKILLS[SKILL_SELF_YAMI]

    _formation, units, _progressions, extra, warnings = lineup_from_opponent(src, opp)

    self_elements = extra.get("self_elements") or []
    assert len(self_elements) == 1
    assert extra.get("self_element") == self_elements[0]

    # 第一只 1317 昆吾生效并改属性（21）
    assert self_elements[0]["skill_id"] == SKILL_SELF_KHUNWU
    assert self_elements[0]["instance_id"] == 1317
    assert self_elements[0]["element"] == "21"
    assert next(u for u in units if u["uid"] == "1:1317")["element"] == "21"

    # 第二只 1318 亚咪被忽略，保持原属性 26
    assert next(u for u in units if u["uid"] == "1:1318")["element"] == "26"

    # 有警告，格号按 caster["slot"] + 1 即 9 号格
    assert any("一阵只能有一个幻元技生效，已忽略 507390（9 号格）" in w for w in warnings), warnings


# ---------------------------------------------------------------- 4. element_skill_attribute 与 web 接口
def test_element_skill_attribute与web接口字段(tmp_path):
    """覆盖条目 4：

    - `element_skill_attribute`：类型 0 返回属性编号字符串、类型 1/2/未知返回 None；
    - `element_attribute_of_effects` 纯函数解析；
    - `/api/element-skills` 的 `skills[]` 每项带 `type`/`element`/`element_name`。
    """
    src = make_src()

    # element_attribute_of_effects
    assert element_attribute_of_effects(["ARR_RACE_TYPE:27:ALL:"]) == "27"
    assert element_attribute_of_effects(["ARR_RACE_TYPE:26:ALL:"]) == "26"
    assert element_attribute_of_effects(["ENERGIZE::ALL:"]) is None
    assert element_attribute_of_effects(["SELF_RACE_TYPE:21:SELF:"]) is None
    assert element_attribute_of_effects([]) is None
    assert element_attribute_of_effects(None) is None

    # element_skill_attribute
    assert element_skill_attribute(src, SKILL_ELEMENT_ISAAC) == "26"
    assert element_skill_attribute(src, SKILL_EMPOWER_KING) is None
    assert element_skill_attribute(src, SKILL_SELF_KHUNWU) is None
    assert element_skill_attribute(src, 999999) is None

    def loader():
        srv_src = trial_src()
        srv_src["dictionary"].update(DICTIONARY)
        srv_src["transform_skills"] = dict(TRANSFORM_SKILLS)
        return srv_src, {}

    srv, base = sim_server(tmp_path, loader=loader)
    try:
        status, _, body = get(base + "/api/element-skills")
        assert status == 200
        skills_data = json.loads(body)
        skills_by_id = {s["id"]: s for s in skills_data.get("skills") or []}

        # 507006 类型 0
        assert SKILL_ELEMENT_ISAAC in skills_by_id
        isaac = skills_by_id[SKILL_ELEMENT_ISAAC]
        assert isaac["type"] == 0
        assert isaac["element"] == "26"
        assert isaac["element_name"] == "神灵"
        assert isaac["holders"] == [7505]

        # 506496 类型 1
        assert SKILL_EMPOWER_KING in skills_by_id
        empower = skills_by_id[SKILL_EMPOWER_KING]
        assert empower["type"] == 1
        assert empower["element"] is None
        assert empower["element_name"] is None

        # 未在官方配置里的技能，type / element / element_name 为 None
        unconfigured = [s for s in skills_data.get("skills") or [] if s["id"] not in TRANSFORM_SKILLS]
        for s in unconfigured:
            assert s["type"] is None
            assert s["element"] is None
            assert s["element_name"] is None
    finally:
        srv.shutdown()
        srv.server_close()


# ---------------------------------------------------------------- 5. 官方配置与内置属性不一致
def test_内置属性与官方配置不一致时以官方为准并警告():
    """覆盖条目 5：

    - `inputs.ELEMENT_SKILLS` 中 507006 内置 element 是 '26'；
    - 官方配置若将其转为 '27'（神无极），后端以官方为准改目标属性；
    - 追加警告「元素技 507006 内置属性 26 与官方配置 27 不一致，按官方配置」；
    - `_apply_formation_code` 与 `lineup_from_opponent` 均满足。
    """
    src = make_src()
    # 官方配置改成 27 神无极
    src["transform_skills"][SKILL_ELEMENT_ISAAC] = {
        "id": SKILL_ELEMENT_ISAAC,
        "name": "灵初王者以撒转化技",
        "desc": "将一只精灵变为神无极",
        "type": 0,
        "effects": ["ARR_RACE_TYPE:27:ALL:"],
        "attributes": [],
    }

    # 5.1 _apply_formation_code 测试
    text = "{v0ps[{p0r7505}]sc{ts{s[{s[{p0i0}]i507006}]}}}"
    code = formation_code(text)
    decoded = decode(code)
    units = [
        {"uid": "0:1", "team": 0, "race_id": 7505, "base_race_id": 7505, "slot": 0,
         "element": "21", "name": "以撒", "plugins": [], "fighter_id": 0},
    ]
    warnings = []
    _apply_formation_code(src, code, decoded, units, warnings)

    # 目标属性改为官方配置 27（而非内置 26）
    assert units[0]["element"] == "27"
    assert any("元素技 507006 内置属性 26 与官方配置 27 不一致，按官方配置" in w for w in warnings), warnings

    # 5.2 lineup_from_opponent 测试
    opp = opponent(
        "507006&1317:0",
        [opp_record(1317, 7505, rt="21")],
        ps="1317#0#0#0#0#0#0#0#0",
    )
    opp_test_src = opp_src()
    opp_test_src["dictionary"]["7505"] = DICTIONARY["7505"]
    opp_test_src["base"][7505] = copy.deepcopy(opp_test_src["base"][6982])
    opp_test_src["transform_skills"] = dict(src["transform_skills"])

    _formation, opp_units, _progressions, _extra, opp_warnings = lineup_from_opponent(opp_test_src, opp)

    # 对手目标属性改为官方配置 27
    target = next(u for u in opp_units if u["uid"] == "1:1317")
    assert target["element"] == "27"
    assert any("元素技 507006 内置属性 26 与官方配置 27 不一致，按官方配置" in w for w in opp_warnings), opp_warnings
