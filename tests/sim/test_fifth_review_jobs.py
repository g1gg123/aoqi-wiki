# -*- coding: utf-8 -*-
"""第五点验收 V10（P04）：官方职业编号、三组多选筛选与后端资格共用同一份规则。

编号与名称取自离线缓存里的官方表 `JobTypeConfigXML`（43 行，见 test_fifth_review_config.py 的真实表校验）；
这里用同一份编号/名称/type 造合成表，验证分组、物魔合并显示、双职组成匹配与筛选逻辑。
"""
import pytest

from aoqi_sim.jobs import (BASE_GROUP, DUAL_GROUP, FALLBACK_JOB_NAMES, SPECIAL_GROUP, attack_kind,
                           base_job, group_spec, hero_grantor, is_known_code, job_name, match_filter,
                           parse_filter, pet_jobs, profession_options, summoner_rank)

# 官方 JobTypeConfigXML 的实测内容（编号 → 名称、十位 type）：21/31 神速、22/32 神攻、23/33 神平衡、
# 24/34 神盾、26/36 神召唤师、28/38 神通灵师、29/39 超级英雄、40 天觉者、17/18 赋能师、
# 19/20 五行师（游戏界面叫元素师，显示层映射见 test_五行师在显示层叫元素师官方名不变）、
# 42/43 幻元师（**与元素师是不同职业**，规格 2026-10-12 第 0.1 节）
JOB_TYPES = {
    "21": {"nm": "物理神速", "type": "3"}, "31": {"nm": "魔法神速", "type": "4"},
    "22": {"nm": "物理神攻", "type": "3"}, "32": {"nm": "魔法神攻", "type": "4"},
    "23": {"nm": "物理神平衡", "type": "3"}, "33": {"nm": "魔法神平衡", "type": "4"},
    "24": {"nm": "物理神盾", "type": "3"}, "34": {"nm": "魔法神盾", "type": "4"},
    "26": {"nm": "物理神召唤师", "type": "3"}, "36": {"nm": "魔法神召唤师", "type": "4"},
    "28": {"nm": "物理神通灵师", "type": "3"}, "38": {"nm": "魔法神通灵师", "type": "4"},
    "29": {"nm": "物理超级英雄", "type": "3"}, "39": {"nm": "魔法超级英雄", "type": "4"},
    "40": {"nm": "物理天觉者", "type": "3"}, "41": {"nm": "魔法天觉者", "type": "4"},
    "17": {"nm": "物理赋能师", "type": "3"}, "18": {"nm": "魔法赋能师", "type": "4"},
    "19": {"nm": "物理五行师", "type": "3"}, "20": {"nm": "魔法五行师", "type": "4"},
    "42": {"nm": "物理幻元师", "type": "3"}, "43": {"nm": "魔法幻元师", "type": "4"},
    "16": {"nm": "神职BOSS", "type": "3"},
}


@pytest.mark.parametrize("code, name, attack", [
    (21, "物理神速", "物"), (31, "魔法神速", "魔"),
    (22, "物理神攻", "物"), (32, "魔法神攻", "魔"),
    (23, "物理神平衡", "物"), (33, "魔法神平衡", "魔"),
    (24, "物理神盾", "物"), (34, "魔法神盾", "魔"),
    (26, "物理神召唤师", "物"), (36, "魔法神召唤师", "魔"),
    (28, "物理神通灵师", "物"), (38, "魔法神通灵师", "魔"),
    (29, "物理超级英雄", "物"), (39, "魔法超级英雄", "魔"),
    (40, "物理天觉者", "物"),
    (17, "物理赋能师", "物"), (18, "魔法赋能师", "魔"),
    (19, "物理五行师", "物"), (20, "魔法五行师", "魔"),
    (42, "物理幻元师", "物"), (43, "魔法幻元师", "魔"),
])
def test_官方编号的名称与物魔类型(code, name, attack):
    """V10：职业名称与攻击类型只能来自官方表，编号表不能各自维护。"""
    assert job_name(code, JOB_TYPES) == name
    assert attack_kind(code, JOB_TYPES) == attack
    assert is_known_code(code, JOB_TYPES) is True
    assert is_known_code(code) is True


@pytest.mark.parametrize("code, kind, key", [
    (21, "基础", "神速"), (31, "基础", "神速"),
    (22, "基础", "神攻"), (32, "基础", "神攻"),
    (23, "基础", "神平衡"), (33, "基础", "神平衡"),
    (24, "基础", "神盾"), (34, "基础", "神盾"),
    (17, "特殊", "赋能师"), (18, "特殊", "赋能师"),
    (19, "特殊", "元素师"), (20, "特殊", "元素师"),
    (42, "特殊", "幻元师"), (43, "特殊", "幻元师"),
    (26, "特殊", "神召唤师"), (36, "特殊", "神召唤师"),
    (28, "特殊", "通灵师"), (38, "特殊", "通灵师"),
    (29, "特殊", "超级英雄"), (39, "特殊", "超级英雄"),
    (40, "特殊", "天觉者"), (41, "特殊", "天觉者"),
])
def test_官方编号命中的分组(code, kind, key):
    info = pet_jobs(str(code), JOB_TYPES)
    assert key in info["groups"][kind], info
    assert info["base"] == base_job(str(code))
    assert info["codes"] == [code] and info["unknown"] == []


def test_三组选项的编号与去物魔前缀():
    """V10：基础 4 项、特殊 7 项、双职 7 项；选项 key 不带物理/魔法前缀。"""
    assert [x["key"] for x in BASE_GROUP] == ["神速", "神攻", "神平衡", "神盾"]
    assert [x["key"] for x in SPECIAL_GROUP] == ["赋能师", "元素师", "神召唤师", "通灵师",
                                                 "超级英雄", "天觉者", "幻元师"]
    assert [x["key"] for x in DUAL_GROUP] == ["元素英雄", "召唤英雄", "元素召唤", "元素通灵",
                                              "赋能通灵", "赋能召唤", "幻元通灵"]
    for item in profession_options(JOB_TYPES):
        assert "物理" not in item["key"] and "魔法" not in item["key"]
        assert item["kind"] in ("基础", "特殊", "双职")
        assert item["codes"] and item["names"]
    base = {x["key"]: x["codes"] for x in profession_options(JOB_TYPES) if x["kind"] == "基础"}
    assert base == {"神速": [21, 31], "神攻": [22, 32], "神平衡": [23, 33], "神盾": [24, 34]}
    special = {x["key"]: x["codes"] for x in profession_options(JOB_TYPES) if x["kind"] == "特殊"}
    # 19/20 元素师（官方表名五行师）与 42/43 幻元师是**不同职业**，各自只有自己的编号
    assert special["赋能师"] == [17, 18] and special["元素师"] == [19, 20]
    assert special["幻元师"] == [42, 43]
    assert special["天觉者"] == [40, 41] and special["超级英雄"] == [29, 39]


def test_双职组必须同时具备两种特殊职业成分():
    """V10：双职组按两种特殊职业组成匹配；只有元素师的精灵不能命中「元素英雄」。"""
    only_element = pet_jobs("19", JOB_TYPES)
    # 19/20 只命中「元素师」（旧口径把 19/20 也算成幻元师，已按规格 2026-10-12 第 1 节更正）
    assert only_element["groups"]["特殊"] == ["元素师"]
    assert only_element["groups"]["双职"] == []
    assert match_filter(only_element, dual=("元素英雄",)) is False

    dual = pet_jobs("19-29", JOB_TYPES)                    # 元素师 + 超级英雄
    assert "元素英雄" in dual["groups"]["双职"]
    assert match_filter(dual, dual=("元素英雄",)) is True
    assert match_filter(dual, dual=("召唤英雄",)) is False

    assert "元素召唤" in pet_jobs("19-26", JOB_TYPES)["groups"]["双职"]
    assert "赋能通灵" in pet_jobs("38-18", JOB_TYPES)["groups"]["双职"]
    assert "元素通灵" in pet_jobs("28-20", JOB_TYPES)["groups"]["双职"]


def test_幻元师与元素师是不同职业筛选互不命中():
    """规格 2026-10-12 第 1 节：图鉴实例的元素通灵写 20,38-33、幻元通灵写 42,28-23/43,38-33。

    筛选「幻元师」只命中 42/43，「元素师」只命中 19/20，二者不互相命中；双职同理。
    """
    element_psychic = pet_jobs("20,38-33", JOB_TYPES)      # 元素通灵（154 条的真实写法）
    phantom_psychic = pet_jobs("42,28-23", JOB_TYPES)      # 幻元通灵（灵初昆吾 7552/7560）
    phantom_psychic_mage = pet_jobs("43,38-33", JOB_TYPES)  # 幻元通灵（灵初诺雅 7447/7471）
    phantom_only = pet_jobs("43-31", JOB_TYPES)            # 单幻元（灵初亚咪 7390、137394）

    assert match_filter(phantom_only, special=("幻元师",)) is True
    assert match_filter(phantom_psychic, special=("幻元师",)) is True
    assert match_filter(element_psychic, special=("幻元师",)) is False
    assert match_filter(element_psychic, special=("元素师",)) is True
    assert match_filter(phantom_only, special=("元素师",)) is False
    assert match_filter(phantom_psychic, special=("元素师",)) is False

    assert match_filter(phantom_psychic, dual=("幻元通灵",)) is True
    assert match_filter(phantom_psychic_mage, dual=("幻元通灵",)) is True
    assert match_filter(element_psychic, dual=("幻元通灵",)) is False
    assert match_filter(element_psychic, dual=("元素通灵",)) is True
    assert match_filter(phantom_psychic, dual=("元素通灵",)) is False
    assert match_filter(phantom_only, dual=("幻元通灵",)) is False
    # 假「幻元通灵」（元素通灵 + 通灵师）不能被算成幻元通灵
    assert match_filter(pet_jobs("19,38", JOB_TYPES), dual=("幻元通灵",)) is False
    assert match_filter(pet_jobs("19,38", JOB_TYPES), dual=("元素通灵",)) is True


def test_同组取或跨组取且空组不限制():
    """V10：同组多选取或、非空组之间取且、空组不限制（规格里的神速/神攻 + 通灵师 例）。"""
    speed = pet_jobs("31", JOB_TYPES)
    psychics = pet_jobs("38", JOB_TYPES)
    both = pet_jobs("38-31", JOB_TYPES)                    # 魔法神通灵师 + 魔法神速
    assert match_filter(speed, base=("神速", "神攻")) is True         # 同组取或
    assert match_filter(psychics, base=("神速", "神攻")) is False
    assert match_filter(both, base=("神速", "神攻")) is True
    assert match_filter(speed, base=("神速",), special=("通灵师",)) is False   # 跨组取且
    assert match_filter(both, base=("神速",), special=("通灵师",)) is True
    assert match_filter(both, base=("神盾",), special=("通灵师",)) is False
    assert match_filter(both) is True and match_filter(both, base=(), special=(), dual=()) is True
    # 基础神平衡 + 神召唤师：截图角色的双条件
    balance_summoner = pet_jobs("33-36", JOB_TYPES)
    assert match_filter(balance_summoner, base=("神平衡",), special=("神召唤师",)) is True
    assert match_filter(speed, base=("神平衡",), special=("神召唤师",)) is False


def test_属性与搜索条件也取且():
    info = pet_jobs("32", JOB_TYPES)
    assert match_filter(info, base=("神攻",), element="22", elements={"22"}, name="[灵初]甲") is True
    assert match_filter(info, element="23", elements={"22", "23"}, name="[灵初]甲") is True
    assert match_filter(info, element="24", elements={"22", "23"}, name="[灵初]甲") is False
    assert match_filter(info, text="乙", name="[灵初]甲", element="22", elements={"22"}) is False
    assert match_filter(info, text=" 甲 ", element="22", elements={"22"}, name="[灵初]甲") is True
    assert match_filter(info, text="甲", element="24", elements={"22"}, name="[灵初]甲") is False


def test_未知编号保留未知职业不能猜名称():
    assert job_name(99, JOB_TYPES) == "未知职业 99"
    assert job_name(99) == "未知职业 99"
    assert is_known_code(99, JOB_TYPES) is False
    info = pet_jobs("99-32", JOB_TYPES)
    assert info["unknown"] == [99] and "32" not in [str(x) for x in info["unknown"]]
    assert "未知职业 99" in info["names"] and "魔法神攻" in info["names"]
    assert info["base"] == "神攻"                          # 未知编号不阻断基础职业识别
    # 没有官方表时用兜底名称，仍不得编造编号（42/43 已补进兜底表，见规格 2026-10-12 第 1 节）
    assert job_name(21) == "物理神速" and job_name(42) == "物理幻元师"
    assert job_name(43) == "魔法幻元师" and job_name(41) == "魔法天觉者"
    assert job_name(44) == "未知职业 44"
    assert is_known_code(43, JOB_TYPES) is True and job_name(43, JOB_TYPES) == "魔法幻元师"
    assert is_known_code(44, JOB_TYPES) is False and job_name(44, JOB_TYPES) == "未知职业 44"


def test_职业表存在时优先于兜底名称():
    assert job_name(21, {"21": {"nm": "表内神速"}}) == "表内神速"
    assert job_name(21, {"21": "字符串名称"}) == "字符串名称"
    assert attack_kind(21, {"21": {"type": "2"}}) == "魔"     # 官方 type 十位优先


def test_五行师在显示层叫元素师官方名不变():
    """规格 §3：官方 `JobTypeConfigXML` 的 19/20 是「物理/魔法五行师」，游戏界面叫「元素师」，
    是同一个职业。`job_name`（官方原名）与内部规则不改，只在**显示层**映射别名。"""
    from aoqi_sim.jobs import DISPLAY_ALIASES, display_job_name, display_jobs

    assert DISPLAY_ALIASES == {"五行师": "元素师"}
    # 官方原名照旧（配置核对、兜底名称都不受影响）
    assert job_name(19, JOB_TYPES) == "物理五行师"
    assert job_name(20, JOB_TYPES) == "魔法五行师"
    # 显示名去掉物魔前缀之后再映射到游戏界面叫法
    assert display_job_name(19, JOB_TYPES) == "元素师"
    assert display_job_name(20, JOB_TYPES) == "元素师"
    assert display_jobs("19", JOB_TYPES)["special_names"] == ["元素师"]
    assert display_jobs("20-29", JOB_TYPES)["special_names"] == ["元素师", "超级英雄"]
    # 无表时的兜底名称同样只在显示层映射（兜底表本身仍是官方原名）
    assert display_job_name(19) == "元素师"
    assert FALLBACK_JOB_NAMES[19] == "物理五行师" and FALLBACK_JOB_NAMES[20] == "魔法五行师"
    # 其他职业与未知编号不做别名映射
    assert display_job_name(21, JOB_TYPES) == "神速"
    assert display_job_name(99, JOB_TYPES) == "未知职业 99"
    # 内部规则（是否神召唤师等）不受显示别名影响
    assert pet_jobs("19", JOB_TYPES)["names"] == ["物理五行师"]


def test_parse_filter_解析条件并对未知分组名报错():
    parsed = parse_filter({"base": "神速, 神攻", "special": "通灵师", "dual": "元素英雄",
                           "element": " 22 , 23 ", "q": " 女帝 "})
    assert parsed == {"base": ["神速", "神攻"], "special": ["通灵师"], "dual": ["元素英雄"],
                      "element": ["22", "23"], "elements": None, "text": "女帝"}
    assert parse_filter({}) == {"base": [], "special": [], "dual": [], "elements": None,
                                "element": None, "text": None}
    with pytest.raises(ValueError) as e:
        parse_filter({"base": "神速,神不属于"})
    assert "未知的基" in str(e.value) and "神不属于" in str(e.value) and "神速" in str(e.value)
    with pytest.raises(ValueError):
        parse_filter({"dual": "元素勇者"})
    with pytest.raises(ValueError):
        parse_filter({"special": "神"})
    # 分组定义表就是校验来源
    assert group_spec("基础", "神速")["codes"] == (21, 31)
    assert group_spec("基础", "召唤师") is None and group_spec("未知", "神速") is None


def test_英雄技资格与召唤师排序共用同一份职业规则():
    """P03/P10：资格判定不能各写一套编号表。"""
    assert hero_grantor("39", 306486, JOB_TYPES) == (True, "")
    ok, reason = hero_grantor("31", 306486, JOB_TYPES)
    assert ok is False and "超级英雄" in reason
    ok, reason = hero_grantor("39", 0, JOB_TYPES)
    assert ok is False and "英雄技" in reason
    assert summoner_rank("26", JOB_TYPES) == 0 and summoner_rank("36", JOB_TYPES) == 0
    assert summoner_rank("31", JOB_TYPES) == 1
    assert summoner_rank(None, JOB_TYPES) is None
