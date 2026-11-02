"""通灵技解析（官方通灵技原文，公开静态资源）。"""
from aoqi_sim.psychic import parse_psychic

EFFECT_MAX = ("化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%生命值上限的灵盾值"
              "（若自身死亡，则改为恢复20%生命值），然后立刻出手1次；")
EFFECT_BASE = ("化身为通灵形态，解除无法回血效果、[疗愈衰减]，获得30%基础生命值上限的灵盾值"
               "（若自身死亡，则改为恢复20%基础生命值上限的生命值），然后立刻出手1次；")

KUNWU = ("每集齐14点通灵之魂，触发通灵：" + EFFECT_MAX + "\n通灵之魂收集方式：\n"
         "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
         "2.己阵完整回合结束后，若有任意神火、神草、神水、神无极精灵在完整回合内出手，获得5点通灵之魂；\n"
         "3.进入战斗时，获得5点通灵之魂")
DIANA = ("每3个己阵完整回合结束后，触发通灵：" + EFFECT_BASE + "\n可收集14点通灵之魂，通灵之魂收集方式：\n"
         "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
         "2.己阵精灵完整回合结束后，若有任意1位神速职业精灵在完整回合内出手，则获得2点通灵之魂"
         "（若有2位及以上神速职业精灵在完整回合内出手，则强化至获得6点通灵之魂）")
KUNLUN = ("每集齐12点通灵之魂，触发通灵：" + EFFECT_MAX + "\n通灵之魂收集方式：\n"
          "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
          "2.己阵完整回合结束后，根据全阵精灵在完整回合内的合计出手次数获得通灵之魂"
          "（1次获得0点，2次获得2点，3次获得5点，4次获得8点，5次及以上获得12点）")
SERBENA = ("每集齐12点通灵之魂，触发通灵：" + EFFECT_MAX + "\n通灵之魂收集方式：\n"
           "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
           "2.己阵精灵受到攻击后，全阵每合计令500%攻击伤害触发格挡，就获得6点通灵之魂；\n"
           "3.己阵精灵出手后，全阵每合计令400%攻击伤害触发暴击，就获得4点通灵之魂")
# 806248 兰德斯「终海沧澜」：官方 SkillConfigSimple9999.as:1487-1489 原文（2026-11-02 补两条变身规则）
LANDES = ("每集齐10点通灵之魂，触发通灵：解除初级负面效果、控制技、无法回血效果、[疗愈衰减]，"
          "恢复满血并化身为通灵形态，然后立刻出手1次；\n通灵之魂收集方式：\n"
          "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
          "2.己阵精灵变身后，获得3点通灵之魂；\n"
          "3.己阵处于变身状态的精灵，完整出手后获得2点通灵之魂，受到攻击后获得1点通灵之魂")
# 弥娅 7632/7648：通灵技原文含「神幻」（属性编号 28），此前 ELEMENTS 缺这一项导致整条解析失败
MIYA = ("每集齐16点通灵之魂，触发通灵：" + EFFECT_MAX + "\n通灵之魂收集方式：\n"
        "1.己阵每位精灵首次死亡后，获得2点通灵之魂；\n"
        "2.己阵完整回合结束后，若有任意神幻、神光、神火、神无极精灵在完整回合内出手，获得6点通灵之魂")


def test_threshold_trigger_and_max_hp_effect():
    spec, unmodeled = parse_psychic(KUNWU)
    assert unmodeled == []
    assert spec["trigger"] == {"kind": "threshold", "n": 14}
    assert spec["cap"] == 14
    assert spec["effect"]["shield"] == {"rate": 0.3, "base": "max_hp"}
    assert spec["effect"]["revive"] == {"rate": 0.2, "base": "max_hp"}
    assert spec["rules"] == [
        {"type": "首次死亡", "n": 2},
        {"type": "回合内出手", "filter": {"elements": ["23", "21", "22", "27"]}, "n": 5},
        {"type": "开战", "n": 5},
    ]


def test_period_trigger_cap_and_boost():
    spec, unmodeled = parse_psychic(DIANA)
    assert unmodeled == []
    assert spec["trigger"] == {"kind": "period", "turns": 3}
    assert spec["cap"] == 14
    assert spec["effect"]["shield"]["base"] == "base_hp"
    assert spec["rules"][1] == {"type": "回合内出手", "filter": {"job": "神速"}, "n": 2,
                                "boost": {"count": 2, "n": 6}}


def test_action_count_table_and_damage_accumulators():
    spec, _ = parse_psychic(KUNLUN)
    assert spec["rules"][1] == {"type": "出手次数表", "table": {1: 0, 2: 2, 3: 5, 4: 8, 5: 12, "max": 5}}
    spec, _ = parse_psychic(SERBENA)
    assert spec["rules"][1:] == [
        {"type": "伤害累计", "side": "受击", "event": "格挡", "per": 5.0, "n": 6},
        {"type": "伤害累计", "side": "攻击", "event": "暴击", "per": 4.0, "n": 4},
    ]


def test_landes_morph_collection_rules_are_parsed():
    """806248「终海沧澜」的两条变身规则（官方 SkillConfigSimple9999.as:1487-1489）。"""
    spec, unmodeled = parse_psychic(LANDES)
    assert spec["trigger"] == {"kind": "threshold", "n": 10}
    assert spec["rules"] == [
        {"type": "首次死亡", "n": 2},
        {"type": "变身后", "n": 3},
        {"type": "变身状态出手受击", "action": 2, "hit": 1},
    ]
    assert not any("变身后" in text or "变身状态" in text for text in unmodeled)


def test_miya_mirage_element_is_parsed():
    """神幻 = 属性编号 28；此前 ELEMENTS 缺这一项，弥娅 7632/7648 的收集规则整条进 unmodeled。"""
    spec, unmodeled = parse_psychic(MIYA)
    assert spec["rules"][1] == {"type": "回合内出手",
                                "filter": {"elements": ["28", "25", "23", "27"]}, "n": 6}
    assert unmodeled == []


def test_unknown_rule_is_reported_not_dropped():
    text = KUNWU.replace("3.进入战斗时，获得5点通灵之魂", "3.己阵精灵每次回血后，获得1点通灵之魂")
    spec, unmodeled = parse_psychic(text)
    assert [r["type"] for r in spec["rules"]] == ["首次死亡", "回合内出手"]
    assert unmodeled == ["己阵精灵每次回血后，获得1点通灵之魂"]


def test_unknown_trigger_or_effect_rejects_whole_skill():
    shenyun = ("每个大回合的特定时机触发通灵：\n1.黛安娜首次出手后（不包括因触发通灵获得的出手）；\n"
               "可收集12点通灵之魂，通灵之魂收集方式：\n1.己阵每位精灵首次死亡后，获得2点通灵之魂")
    assert parse_psychic(shenyun) == (None, [shenyun])


def test_inverted_effect_is_parsed_since_batch2():
    """第 2 批 F4 起，倒装的「解除…，恢复满血并化身为通灵形态」按原文结构化解析（旧断言是 None）。"""
    full_heal = ("每集齐10点通灵之魂，触发通灵：解除初级负面效果、控制技、无法回血效果、[疗愈衰减]，"
                 "恢复满血并化身为通灵形态，然后立刻出手1次；\n通灵之魂收集方式：\n"
                 "1.己阵每位精灵首次死亡后，获得2点通灵之魂")
    spec, unmodeled = parse_psychic(full_heal)
    assert spec is not None
    assert spec["effect"]["heal"] == {"rate": 1.0, "base": "max_hp"}
    assert spec["effect"]["shield"]["rate"] == 0.0 and spec["effect"]["revive"]["rate"] == 0.0
    assert spec["effect"]["clear_tags"] == [["初级", "负面"], ["控制"]]
    assert spec["rules"] == [{"type": "首次死亡", "n": 2}]
    assert any("恢复满血" in text for text in unmodeled)
