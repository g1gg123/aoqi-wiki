"""插件：一组触发器 + 元数据。一个关卡、一套 PVP 加成、一个技能、一颗星神、一个词条各是一个插件文件。

触发器：{"when": 时机, "if": {条件}, "target": 选择器, "filter": {筛选}, "do": [积木], "limit": 次数限制}
条件与选择器中的「己阵/敌阵」相对于插件绑定的阵营：单位插件绑定到该单位所在阵营，场景插件由
scene.plugins 指定阵营。
"""
import json
import os
import re

from .effects import NEEDS_TARGET, PluginError, validate_effect
from .jobs import BASE_JOBS, base_job
from .model import CONTRACT_KINDS
from .status import DURATION_UNITS, is_no_action_status

TIMINGS = ("开战", "大回合开始", "完整回合开始", "出手前", "攻击前", "受击", "受击后", "闪避后", "获得无法行动", "获得状态后",
           "击杀", "首次死亡", "出手后", "出手结算后", "完整回合结束", "完整回合结束后", "大回合结束", "通灵", "回血后")
# 神属性（神草、神水、神火、神暗、神光、神灵、神无极），与 psychic.ELEMENTS 一致
GOD_ELEMENTS = frozenset(("21", "22", "23", "24", "25", "26", "27"))
# 用户 2026-10-07 确认：「神运或灵初终湮神」只指本体 raceId 7580，皮肤通过 base_race_id 匹配。
TERMINAL_GOD_RACES = frozenset((7580,))
ROUND_SKILL_COUNTER = "本大回合技能%d出手次数"   # 引擎每次出手按技能号累加，大回合开始清零
# 受到过一次直接攻击（含被闪避、被免疫的段）的标记：引擎在每段攻击结算前记一次（「己阵精灵受到攻击后」）
ATTACKED_COUNTER = "已受到攻击"
_LOWEST_HEALTH_SELECTOR = re.compile(r"^己阵(存活)?生命值最低([1-9])位$")
_ENEMY_BLOCK_POWER_SELECTOR = re.compile(r"^敌阵格挡之力最多([1-9])位$")
_ROW_VIGOUR_SELECTOR = re.compile(r"^目标同横排气势最高([1-9])位$")
_ROW_DEFENSE_SELECTOR = re.compile(r"^同横排双防最大值最低其他([1-9])位$")
SELECTORS = ("自身", "行动者", "目标", "己阵全体", "敌阵全体", "己阵神速", "己阵神攻",
             "自身神使", "敌阵站位最前1位", "敌阵站位最前1位所在横排",
             "己阵站位最前", "己阵事件目标以外随机3位", "敌阵随机4位",
             "敌阵与目标同属性生命上限最高2位其他", "目标同阵营其他元素环链", "全场元素环链",
             "己阵神平衡", "己阵神盾", "敌阵所有精灵", "目标神攻", "目标非神攻", "攻击目标全体",
             "自身契约精灵", "自身神平衡或神盾契约精灵", "自身神速或神攻契约精灵",
             "自身及神平衡或神盾契约精灵", "自身身后存活精灵") + tuple(
                 selector % n for selector in ("己阵生命值最低%d位", "己阵存活生命值最低%d位",
                                                "敌阵生命值最低%d位", "己阵生命值上限最高%d位")
                 for n in range(1, 10)) + (
                     "己阵各横排首位", "己阵各横排末位", "敌阵同横排首位", "敌阵同横排末位",
                     "己阵同横排和同纵列", "己阵气势最高神攻", "己阵优先神攻极限战斗力最高1位", "自身及契约精灵",
                     "敌阵气势最高1位", "己阵神平衡或神盾通灵师", "己阵神攻或神速通灵师",
                     "己阵其他存活极限战斗力最低1位", "己阵其他存活极限战斗力最高1位",
                     "敌阵极限战斗力最高神攻或神速优先", "己阵气势最高且站位最后1位",
                     "施放者", "敌阵与施放者同格", "己阵随机2位神攻", "敌阵双攻最高",
                     "目标同横排存活单位", "攻击目标所在横排存活单位",
                     "敌阵首位", "目标与身后相邻1位", "敌阵同横排站位靠前2位",
                     "目标所在横排双攻最高1位", "自身与己阵同行生命值最低其他1位",
                     "敌阵与自身同站位",
                     "攻击者同横排首位", "敌阵神通灵师", "身前相邻女性", "敌阵同横排双攻最高",
                     "目标同横排生命上限最低1位", "自身同横排生命值上限最高1位",
                     "赋能目标", "敌阵下1位出手", "己阵同神属性", "目标同纵列所有存活",
                     "敌阵存活极限战斗力最低1位",
                     "自身身后随机1位存活精灵",
                     "己阵存活终湮神", "自身横排最前神速", "己阵生命比例不高于自身随机1位其他存活精灵",
                     "目标同格子编号", "己阵存活持有者", "身前女性目标",
                     "己阵生效通灵师", "敌阵生效通灵师", "己阵已受到攻击的存活单位")
SELECTORS = SELECTORS + tuple("目标同横排气势最高%d位" % n for n in range(1, 10)) + tuple(
    "同横排双防最大值最低其他%d位" % n for n in range(1, 10))
_DYNAMIC_SELECTORS = tuple(re.compile(pattern) for pattern in (
    r"^己阵(存活)?生命值最低([1-9])位$", r"^敌阵生命值最低([1-9])位$",
    r"^己阵生命值上限最高([1-9])位$", r"^目标同横排生命上限最低([1-9])位$"))


def is_registered_selector(selector):
    """检查插件可用的静态选择器和按数量展开的动态选择器。"""
    return isinstance(selector, str) and (selector in SELECTORS or any(
        pattern.fullmatch(selector) is not None
        for pattern in (_ENEMY_BLOCK_POWER_SELECTOR, _ROW_VIGOUR_SELECTOR, _ROW_DEFENSE_SELECTOR)
        + _DYNAMIC_SELECTORS))
CONDITIONS = ("actor.side", "target.side", "event.side", "actor.tag", "target.tag", "actor.is_owner",
              "actor.is_owner_or_servant", "actor.is_servant", "target.not_restrained",
              "owner_vs_actor.restrained", "owner_vs_actor.not_restrained", "event.multiplier_gte",
              "target.is_owner", "round.gte", "round.lte", "skill.kind", "skill.id", "actor.hp_full",
              "target.base_job_in", "target.base_job_not_in", "owner.status", "owner.no_status",
              "target.status", "owner.has_contract", "owner.crit_rate_gte", "owner.hp_rate_gte",
              "owner.slot_in", "enemy.same_row_count_gte", "event.damage_positive", "target.status_in",
              "actor.sex", "target.sex", "owner.sex", "owner.team_sex_count_gte",
              "owner.status_stacks_gte",
              "owner.actions_round_gte", "owner.actions_round_eq", "owner.base_crit_gte",
              "owner.psychic_nth",
              "event.team_turns_mod", "target.status_tags",
              "event.psychic_consumed_gte", "owner.psychic_total_gte",
              "target.restrained",
              "scene.pvp",
              "team.dead_count_gte", "team.dead_count_lt", "owner.resist_power_gte", "owner.counter_eq", "team.has_other_race",
              "owner.contract_race_in", "actor.first_element_ult_round", "owner.transformed",
              "owner.counter_gte", "owner.counter_lt", "target.alive", "owner.hp_shield_base_gte",
              "actor.base_job_in", "actor.status", "owner.hp_shield_base_lt",
              "actor.first_action_round", "team.resource_between",
              "event.immune", "event.dodged", "event.restraint_lt", "event.restraint_lte", "event.hp_unchanged",
              "event.target_count_gte", "owner.actions_turn_gte", "owner.is_contract_of_caster",
              "owner.shield_gt0", "target.power_gte_owner_plus", "team.active_psychic_in",
              "team.alive_lt_enemy", "enemy.has_dead", "team.job_count_cmp", "event.blocked", "event.crit",
              "owner.target_same_row", "owner.front_adjacent_female", "team.god_element_kinds_gte",
              "enemy.dead_count_lte", "enemy.dead_count_gt", "enemy.any_status", "enemy.same_row_all_dead",
              "owner.hp_full", "owner.is_servant", "targets.any_shield", "owner.element_target_alive",
              "enemy.no_action_count_gte", "owner.first_action_battle", "team.same_god_element_gte",
              "team.god_elements_each_and_max_lte", "team.alive_god_element_kinds_gte",
              "event.vigour_before_gte", "event.status", "owner.tag", "owner.not_tag",
              "team.tagged_status_all", "owner.status_duration_left", "owner.status_unshared",
              "owner.team_sex_count_lte", "owner.team_same_element_count_gte", "team.actions_gte",
              "target.race_in", "team.psychic_count_lte_enemy")
CONDITIONS = CONDITIONS + ("owner.alive", "owner.hp_gt")
TRANSFORM_STATUS = "变身契约"                     # 「变身为契约精灵（持续1次完整出手）」，见 Engine.execute
FILTERS = ("tag", "not_tag", "target.base_job", "sex", "no_status", "status_from_owner",
           "hp_rate_lte", "hp_rate_gt", "race_in")
STATUSES = ("文档确认", "实战验证", "待验证")
_PLUGIN_KEYS = ("id", "name", "status", "source", "triggers", "note", "params", "register", "requires",
                "activate_on_gain")
_TRIGGER_KEYS = ("when", "if", "target", "filter", "do", "limit", "allow_dead_owner", "pay")


def load_plugin(data, where="插件"):
    if not isinstance(data, dict):
        raise PluginError("%s 应为对象" % where)
    for key in ("id", "name", "status", "triggers"):
        if key not in data:
            raise PluginError("%s 缺少 %s" % (where, key))
    extra = sorted(set(data) - set(_PLUGIN_KEYS))
    if extra:
        raise PluginError("%s 有未知字段：%s" % (where, "、".join(extra)))
    for key in ("id", "name"):
        if not (isinstance(data[key], str) and data[key]):
            raise PluginError("%s：%s 应为非空字符串" % (where, key))
    if "source" in data and not isinstance(data["source"], dict):
        raise PluginError("%s：source 应为对象" % where)
    if "note" in data and not isinstance(data["note"], str):
        raise PluginError("%s：note 应为字符串" % where)
    if "activate_on_gain" in data and not isinstance(data["activate_on_gain"], bool):
        raise PluginError("%s：activate_on_gain 应为 true/false" % where)
    requires = data.get("requires", [])
    if not (isinstance(requires, list) and all(isinstance(pid, str) and pid for pid in requires)):
        raise PluginError("%s：requires 应为插件 ID 字符串列表" % where)
    params = data.get("params") or {}
    if not isinstance(params, dict) or not all(
            isinstance(k, str) and k and (
                v is None or (isinstance(v, (int, float)) and not isinstance(v, bool))
                or (k == "caster" and isinstance(v, str) and re.fullmatch(r"\d+:\d+", v) is not None))
            for k, v in params.items()):
        raise PluginError("%s：params 应为 {参数名: 默认数值、施放者 uid 或 null}" % where)
    if data["status"] not in STATUSES:
        raise PluginError("%s：status 应为 %s 之一" % (where, "、".join(STATUSES)))
    triggers = data["triggers"]
    if not isinstance(triggers, list) or not triggers:
        raise PluginError("%s：triggers 应为非空列表" % where)
    label = "%s（%s）" % (where, data["id"])
    result = {"id": data["id"], "name": data["name"], "status": data["status"],
              "source": data.get("source") or {}, "params": dict(params),
              "register": _check_register(data.get("register", []), "%s.register" % label),
              "triggers": [_check_trigger(t, "%s.triggers[%d]" % (label, n), params)
                           for n, t in enumerate(triggers)]}
    if "activate_on_gain" in data:
        result["activate_on_gain"] = data["activate_on_gain"]
    if "requires" in data:
        result["requires"] = list(requires)
    return result


def _check_register(entries, where):
    """校验精灵登记并补齐排序与挂载方式的默认值。"""
    if not isinstance(entries, list):
        raise PluginError("%s 应为列表" % where)
    result = []
    for index, entry in enumerate(entries):
        label = "%s[%d]" % (where, index)
        if not isinstance(entry, dict):
            raise PluginError("%s 应为对象" % label)
        races = entry.get("races")
        if not (isinstance(races, list) and races and all(
                isinstance(race, int) and not isinstance(race, bool) for race in races)):
            raise PluginError("%s：races 应为非空整数列表" % label)
        text = entry.get("text")
        if not (isinstance(text, str) and text):
            raise PluginError("%s：text 应为非空字符串" % label)
        order = entry.get("order", 0)
        if not (isinstance(order, int) and not isinstance(order, bool)):
            raise PluginError("%s：order 应为整数" % label)
        attach = entry.get("attach", "always")
        if attach not in ("always", "on_clause"):
            raise PluginError("%s：attach 应为 always 或 on_clause" % label)
        result.append({"races": list(races), "text": text, "order": order, "attach": attach})
    return result


def _check_trigger(t, where, declared=()):
    if not isinstance(t, dict):
        raise PluginError("%s 应为对象" % where)
    extra = sorted(set(t) - set(_TRIGGER_KEYS))
    if extra:
        raise PluginError("%s 有未知字段：%s" % (where, "、".join(extra)))
    if t.get("when") not in TIMINGS:
        raise PluginError("%s：未知时机 %r" % (where, t.get("when")))
    for key in ("if", "filter", "limit"):
        if key in t and not isinstance(t[key], dict):
            raise PluginError("%s：%s 应为对象" % (where, key))
    cond = t.get("if", {})
    for key, value in cond.items():
        if key not in CONDITIONS:
            raise PluginError("%s：未知条件 %s" % (where, key))
        if key in ("round.gte", "round.lte", "skill.id") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key == "owner.crit_rate_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 owner.crit_rate_gte 应为非负数" % where)
        if key == "owner.base_crit_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 owner.base_crit_gte 应为非负数" % where)
        if key == "owner.actions_round_gte" and not (
                (isinstance(value, int) and not isinstance(value, bool) and value >= 0)
                or (isinstance(value, dict) and set(value) == {"gte", "skills"}
                    and isinstance(value["gte"], int) and not isinstance(value["gte"], bool)
                    and value["gte"] >= 0
                    and isinstance(value["skills"], list) and value["skills"]
                    and all(isinstance(s, int) and not isinstance(s, bool) and s >= 1
                            for s in value["skills"]))
                or (isinstance(value, dict) and set(value) == {"gte", "skill_kind"}
                    and isinstance(value["gte"], int) and not isinstance(value["gte"], bool)
                    and value["gte"] >= 0 and value["skill_kind"] in ("normal", "ultimate", "all"))):
            raise PluginError("%s：条件 owner.actions_round_gte 应为非负整数、{gte, skills} 或 {gte, skill_kind}" % where)
        if key == "owner.actions_round_eq" and not (
                (isinstance(value, int) and not isinstance(value, bool) and value >= 0)
                or (isinstance(value, dict) and set(value) in (
                    frozenset(("eq", "skills")), frozenset(("eq", "skill_kind")))
                    and isinstance(value["eq"], int) and not isinstance(value["eq"], bool)
                    and value["eq"] >= 0
                    and (("skills" in value and isinstance(value["skills"], list) and value["skills"]
                          and all(isinstance(s, int) and not isinstance(s, bool) and s >= 1
                                  for s in value["skills"]))
                         or ("skill_kind" in value and value["skill_kind"] in ("normal", "ultimate"))))):
            raise PluginError("%s：条件 owner.actions_round_eq 应为非负整数或 {eq, skills/skill_kind}" % where)
        if key == "owner.actions_turn_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 owner.actions_turn_gte 应为正整数" % where)
        if key == "event.target_count_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 event.target_count_gte 应为正整数" % where)
        if key == "owner.is_contract_of_caster" and value is not True:
            raise PluginError("%s：条件 owner.is_contract_of_caster 只能写 true" % where)
        if key == "owner.psychic_nth" and not (
                (isinstance(value, int) and not isinstance(value, bool) and value >= 1)
                or (isinstance(value, dict) and len(value) == 1
                    and next(iter(value)) in ("gte", "eq")
                    and isinstance(next(iter(value.values())), int)
                    and not isinstance(next(iter(value.values())), bool)
                    and next(iter(value.values())) >= 1)):
            raise PluginError("%s：条件 owner.psychic_nth 应为正整数、{gte: 正整数} 或 {eq: 正整数}" % where)
        if key == "event.team_turns_mod" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 event.team_turns_mod 应为正整数" % where)
        if key in ("event.psychic_consumed_gte", "owner.psychic_total_gte") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key == "owner.hp_rate_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and 0 <= value <= 1):
            raise PluginError("%s：条件 owner.hp_rate_gte 应为0到1之间的比例" % where)
        if key == "owner.slot_in" and (not isinstance(value, list) or not value or any(
                not isinstance(slot, int) or isinstance(slot, bool) or not 0 <= slot <= 8 for slot in value)):
            raise PluginError("%s：条件 owner.slot_in 应为0到8之间的站位列表" % where)
        if key == "enemy.same_row_count_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 enemy.same_row_count_gte 应为正整数" % where)
        if key in ("actor.sex", "target.sex", "owner.sex") and value not in ("女", "男"):
            raise PluginError("%s：条件 %s 应为女或男" % (where, key))
        if key == "owner.team_sex_count_gte" and not (
                isinstance(value, dict) and set(value) == {"sex", "count"}
                and value["sex"] in ("女", "男")
                and isinstance(value["count"], int) and not isinstance(value["count"], bool)
                and value["count"] >= 1):
            raise PluginError("%s：条件 owner.team_sex_count_gte 应为 {sex: 女或男, count: 正整数}" % where)
        if key == "event.damage_positive" and value is not True:
            raise PluginError("%s：条件 event.damage_positive 只能写 true" % where)
        if key in ("event.immune", "event.dodged", "event.hp_unchanged", "owner.shield_gt0") and value is not True:
            raise PluginError("%s：条件 %s 只能写 true" % (where, key))
        if key in ("event.restraint_lt", "event.restraint_lte") and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 %s 应为正数" % (where, key))
        if key == "target.power_gte_owner_plus" and not (
                isinstance(value, int) and not isinstance(value, bool)):
            raise PluginError("%s：条件 target.power_gte_owner_plus 应为整数" % where)
        if key in ("target.restrained", "target.not_restrained", "owner_vs_actor.restrained",
                   "owner_vs_actor.not_restrained", "actor.is_owner_or_servant") and value is not True:
            raise PluginError("%s：条件 %s 只能写 true" % (where, key))
        if key == "actor.is_servant" and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 只能写 true" % (where, key))
        if key == "event.multiplier_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 event.multiplier_gte 应为正数" % where)
        if key == "skill.kind" and value not in ("normal", "ultimate"):
            raise PluginError("%s：条件 skill.kind 应为 normal 或 ultimate" % where)
        if key.endswith(".side") and value not in ("己阵", "敌阵"):
            raise PluginError("%s：条件 %s 应为己阵或敌阵" % (where, key))
        if key.endswith(".is_owner") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key.endswith(".tag") and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 %s 应为标签名" % (where, key))
        if key == "actor.hp_full" and not isinstance(value, bool):
            raise PluginError("%s：条件 actor.hp_full 应为 true/false（自身生命是否等于生命上限）" % where)
        if key == "scene.pvp" and not isinstance(value, bool):
            raise PluginError("%s：条件 scene.pvp 应为 true/false" % where)
        if key in ("target.base_job_in", "target.base_job_not_in"):
            if (not isinstance(value, list) or not value
                    or not all(isinstance(job, str) and job in BASE_JOBS for job in value)):
                raise PluginError("%s：条件 %s 应为基础职业名列表（%s）" %
                                  (where, key, "、".join(BASE_JOBS)))
        if key == "actor.base_job_in" and (
                not isinstance(value, list) or not value
                or not all(isinstance(job, str) and job in BASE_JOBS for job in value)):
            raise PluginError("%s：条件 actor.base_job_in 应为基础职业名列表（%s）" %
                              (where, "、".join(BASE_JOBS)))
        if key in ("owner.status", "owner.no_status", "target.status", "actor.status",
                   "owner.status_unshared"):
            if not isinstance(value, str) or not value:
                raise PluginError("%s：条件 %s 应为非空状态名" % (where, key))
        if key == "owner.team_sex_count_lte" and not (
                isinstance(value, dict) and set(value) == {"sex", "count"}
                and value.get("sex") in ("男", "女")
                and isinstance(value.get("count"), int) and not isinstance(value["count"], bool)
                and value["count"] >= 0):
            raise PluginError("%s：条件 owner.team_sex_count_lte 应为 {sex: 男/女, count: 非负整数}" % where)
        if key == "owner.team_same_element_count_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 owner.team_same_element_count_gte 应为正整数" % where)
        if key == "team.actions_gte" and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 team.actions_gte 应为正整数" % where)
        if key == "target.status_in" and (not isinstance(value, list) or not value
                                           or not all(isinstance(status, str) and status for status in value)):
            raise PluginError("%s：条件 target.status_in 应为非空状态名列表" % where)
        if key == "target.status_tags" and (not isinstance(value, list) or not value
                                             or not all(isinstance(tag, str) and tag for tag in value)):
            raise PluginError("%s：条件 target.status_tags 应为非空标签名列表" % where)
        if key == "owner.status_stacks_gte" and not (
                isinstance(value, dict) and set(value) == {"name", "stacks"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["stacks"], int) and not isinstance(value["stacks"], bool)
                and value["stacks"] >= 1):
            raise PluginError("%s：条件 owner.status_stacks_gte 应为 {name: 状态名, stacks: 正整数}" % where)
        if key == "owner.has_contract" and not isinstance(value, bool):
            raise PluginError("%s：条件 owner.has_contract 应为 true/false" % where)
        if key in ("team.dead_count_gte", "team.dead_count_lt") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key in ("enemy.dead_count_lte", "enemy.dead_count_gt") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 %s 应为非负整数" % (where, key))
        if key in ("team.god_element_kinds_gte", "enemy.no_action_count_gte") and not (
                isinstance(value, int) and not isinstance(value, bool) and value >= 1):
            raise PluginError("%s：条件 %s 应为正整数" % (where, key))
        if key in ("team.same_god_element_gte", "team.alive_god_element_kinds_gte") and not (
                isinstance(value, dict) and set(value) == {"elements", "value"}
                and _valid_god_element_list(value["elements"])
                and isinstance(value["value"], int) and not isinstance(value["value"], bool)
                and value["value"] >= 1):
            raise PluginError("%s：条件 %s 应为 {elements: 神属性编号列表, value: 正整数}" % (where, key))
        if key == "team.god_elements_each_and_max_lte" and not (
                isinstance(value, dict) and set(value) == {"elements", "max"}
                and _valid_god_element_list(value["elements"])
                and isinstance(value["max"], int) and not isinstance(value["max"], bool)
                and value["max"] >= 1):
            raise PluginError("%s：条件 team.god_elements_each_and_max_lte 应为 {elements: 神属性编号列表, max: 正整数}" % where)
        if key == "event.vigour_before_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 event.vigour_before_gte 应为非负数" % where)
        if key == "event.status" and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 event.status 应为非空状态名" % where)
        if key in ("owner.tag", "owner.not_tag") and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 %s 应为非空标签名" % (where, key))
        if key == "team.tagged_status_all" and not (
                isinstance(value, dict) and set(value) == {"tag", "status"}
                and all(isinstance(value.get(part), str) and value[part] for part in ("tag", "status"))):
            raise PluginError("%s：条件 team.tagged_status_all 应为 {tag: 标签名, status: 状态名}" % where)
        if key == "owner.status_duration_left" and not (
                isinstance(value, dict) and set(value) == {"name", "unit", "left"}
                and isinstance(value.get("name"), str) and value["name"]
                and value.get("unit") in DURATION_UNITS
                and isinstance(value.get("left"), int) and not isinstance(value["left"], bool)
                and value["left"] >= 1):
            raise PluginError("%s：条件 owner.status_duration_left 应为 {name, unit, left}" % where)
        if key == "enemy.any_status" and not (isinstance(value, str) and value):
            raise PluginError("%s：条件 enemy.any_status 应为非空状态名" % where)
        if key in ("enemy.same_row_all_dead", "owner.front_adjacent_female", "owner.hp_full",
                   "owner.is_servant", "targets.any_shield", "owner.element_target_alive",
                   "owner.first_action_battle") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "owner.resist_power_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 owner.resist_power_gte 应为非负数" % where)
        if key == "owner.counter_eq" and not (
                isinstance(value, dict) and set(value) == {"name", "value"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["value"], int) and not isinstance(value["value"], bool) and value["value"] >= 0):
            raise PluginError("%s：条件 owner.counter_eq 应为 {name: 计数名, value: 非负整数}" % where)
        if key in ("team.has_other_race", "owner.contract_race_in", "target.race_in") and (
                not isinstance(value, list) or not value
                or not all(isinstance(r, int) and not isinstance(r, bool) and r >= 1 for r in value)):
            raise PluginError("%s：条件 %s 应为 raceId 列表" % (where, key))
        if key == "team.psychic_count_lte_enemy" and value is not True:
            raise PluginError("%s：条件 team.psychic_count_lte_enemy 只能写 true" % where)
        if key == "actor.first_element_ult_round" and value is not True:
            raise PluginError("%s：条件 actor.first_element_ult_round 只能写 true" % where)
        if key in ("owner.counter_gte", "owner.counter_lt") and not (
                isinstance(value, dict) and set(value) == {"name", "value"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["value"], int) and not isinstance(value["value"], bool) and value["value"] >= 1):
            raise PluginError("%s：条件 %s 应为 {name: 计数名, value: 正整数}" % (where, key))
        if key == "target.alive" and not isinstance(value, bool):
            raise PluginError("%s：条件 target.alive 应为 true/false" % where)
        if key == "owner.hp_shield_base_gte" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 owner.hp_shield_base_gte 应为正数比例" % where)
        if key == "owner.hp_shield_base_lt" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0):
            raise PluginError("%s：条件 owner.hp_shield_base_lt 应为正数比例" % where)
        if key == "actor.first_action_round" and value is not True:
            raise PluginError("%s：条件 actor.first_action_round 只能写 true" % where)
        if key == "team.resource_between" and not (
                isinstance(value, dict) and set(value) == {"name", "min", "max"}
                and isinstance(value["name"], str) and value["name"]
                and isinstance(value["min"], int) and not isinstance(value["min"], bool) and value["min"] >= 0
                and isinstance(value["max"], int) and not isinstance(value["max"], bool)
                and value["max"] >= value["min"]):
            raise PluginError("%s：条件 team.resource_between 应为 {name: 资源名, min/max: 非负整数且 min≤max}" % where)
        if key == "owner.transformed" and not isinstance(value, bool):
            raise PluginError("%s：条件 owner.transformed 应为 true/false" % where)
        if key == "team.active_psychic_in" and (
                not isinstance(value, list) or not value
                or not all(isinstance(skill_id, int) and not isinstance(skill_id, bool) and skill_id >= 1
                           for skill_id in value)):
            raise PluginError("%s：条件 team.active_psychic_in 应为正整数技能号列表" % where)
        if key in ("team.alive_lt_enemy", "enemy.has_dead") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "team.job_count_cmp" and not (
                isinstance(value, dict) and set(value) == {"left", "op", "right"}
                and value["op"] in ("gte", "lte", "lt")
                and isinstance(value["left"], list) and value["left"]
                and all(isinstance(job, str) and job in BASE_JOBS for job in value["left"])
                and len(set(value["left"])) == len(value["left"])
                and ((isinstance(value["right"], list) and value["right"]
                      and all(isinstance(job, str) and job in BASE_JOBS for job in value["right"])
                      and len(set(value["right"])) == len(value["right"]))
                     or (isinstance(value["right"], int) and not isinstance(value["right"], bool)
                         and value["right"] >= 0))):
            raise PluginError("%s：条件 team.job_count_cmp 应为 "
                              "{left: 职业列表, op: gte/lte/lt, right: 职业列表或非负整数}" % where)
        if key in ("event.blocked", "event.crit", "owner.target_same_row") and not isinstance(value, bool):
            raise PluginError("%s：条件 %s 应为 true/false" % (where, key))
        if key == "owner.hp_gt" and not (
                isinstance(value, (int, float)) and not isinstance(value, bool) and value >= 0):
            raise PluginError("%s：条件 owner.hp_gt 应为非负数" % where)
    if "allow_dead_owner" in t and not isinstance(t["allow_dead_owner"], bool):
        raise PluginError("%s：allow_dead_owner 应为 true/false" % where)
    pay = t.get("pay")
    if pay is not None and not (
            isinstance(pay, dict) and set(pay) == {"kind", "value"}
            and pay.get("kind") == "强化之力"
            and isinstance(pay.get("value"), int) and not isinstance(pay["value"], bool)
            and pay["value"] >= 1):
        raise PluginError("%s：pay 应为 {kind: 强化之力, value: 正整数}" % where)
    target = t.get("target")
    if target is not None and not is_registered_selector(target):
        raise PluginError("%s：未知选择器 %r" % (where, target))
    filt = t.get("filter", {})
    for key, value in filt.items():
        ok = key in FILTERS and ((isinstance(value, str) and value)
                                 or (key in ("hp_rate_lte", "hp_rate_gt")
                                     and isinstance(value, (int, float)) and not isinstance(value, bool)
                                     and 0 <= value <= 1))
        if key == "target.base_job":
            ok = value in ("神速", "神攻", "神平衡", "神盾")
        if key == "sex":
            ok = value in ("女", "男")
        if key == "race_in":
            ok = (isinstance(value, list) and value
                  and all(isinstance(r, int) and not isinstance(r, bool) and r >= 1 for r in value))
        if not ok:
            raise PluginError("%s：未知筛选 %s" % (where, key))
    do = t.get("do")
    if not isinstance(do, list) or not do:
        raise PluginError("%s：do 应为非空积木列表" % where)
    effects = [validate_effect(e, "%s.do[%d]" % (where, n), declared) for n, e in enumerate(do)]
    for e in effects:
        if e["effect"] in NEEDS_TARGET and target is None:
            raise PluginError("%s：积木 %s 需要 target" % (where, e["effect"]))
    limit = t.get("limit")
    if limit is not None:
        # per_battle、per_round、per_turn 至少一项；
        # group 让同一插件里的多个触发器共用计数（「上述所有效果可触发6次」跨条件分支）
        caps = {k: v for k, v in limit.items()
                if k in ("per_battle", "per_round", "per_turn")} if isinstance(limit, dict) else {}
        ok = (isinstance(limit, dict) and caps and set(limit) <= {
                  "per_battle", "per_round", "per_turn", "group", "per_actor", "per_target", "group_mode"}
              and all(isinstance(v, int) and not isinstance(v, bool) and v >= 1 for v in caps.values())
              and ("per_actor" not in limit or limit["per_actor"] is True)
              and ("per_target" not in limit or limit["per_target"] is True)
              and ("group_mode" not in limit or
                   (limit.get("group_mode") == "same_event" and isinstance(limit.get("group"), str)
                    and bool(limit.get("group"))))
              and (isinstance(limit.get("group"), str) and limit["group"] if "group" in limit else True))
        if not ok:
            raise PluginError("%s：limit 应为 per_battle/per_round/per_turn 正整数，"
                              "per_actor/per_target 只能与次数上限同写且为 true" % where)
    result = {"when": t["when"], "if": dict(cond), "target": target, "filter": dict(filt), "do": effects,
              "limit": dict(limit) if limit else None}
    if pay is not None:
        result["pay"] = dict(pay)
    if t.get("allow_dead_owner"):
        result["allow_dead_owner"] = True
    return result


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


def _valid_god_element_list(elements):
    return (isinstance(elements, list) and bool(elements)
            and all(isinstance(element, str) and element in GOD_ELEMENTS for element in elements)
            and len(set(elements)) == len(elements))


def _race_ids(unit):
    """单位的 raceId 与本体 raceId（皮肤按本体也能匹配）。"""
    spec = getattr(unit, "spec", None) or {}
    return {r for r in (spec.get("race_id"), spec.get("base_race_id")) if r is not None}


def matches(cond, ctx, report_unsupported=None):
    for key, want in cond.items():
        if key == "event.status":
            if ctx.get("event_status") != want:
                return False
            continue
        if key == "event.immune":
            if not (ctx.get("event_hit") or {}).get("immune"):
                return False
            continue
        if key == "event.blocked":
            if bool((ctx.get("event_hit") or {}).get("block")) != want:
                return False
            continue
        if key == "event.crit":
            if bool((ctx.get("event_hit") or {}).get("critical")) != want:
                return False
            continue
        if key == "event.dodged":
            if not (ctx.get("event_hit") or {}).get("dodged"):
                return False
            continue
        if key in ("event.restraint_lt", "event.restraint_lte"):
            restraint = (ctx.get("event_hit") or {}).get("restraint")
            if restraint is None or not (restraint < want if key == "event.restraint_lt" else restraint <= want):
                return False
            continue
        if key == "event.hp_unchanged":
            if ctx.get("event_hp_loss") != 0:
                return False
            continue
        if key == "event.target_count_gte":
            if ctx.get("event_target_count", 0) < want:
                return False
            continue
        if key == "targets.any_shield":
            units = ctx.get("units") or {}
            targets = ctx.get("targets") or ([ctx.get("target")] if ctx.get("target") is not None else [])
            found = any((units.get(uid) if isinstance(uid, str) else uid) is not None
                        and (units.get(uid) if isinstance(uid, str) else uid).shield > 0
                        for uid in targets)
            if found != want:
                return False
            continue
        if key == "owner.actions_turn_gte":
            owner, engine = ctx.get("owner"), ctx.get("engine")
            if owner is None or engine is None or engine.turn_actors[owner.team].count(owner.uid) < want:
                return False
            continue
        if key == "owner.is_contract_of_caster":
            owner = ctx.get("owner")
            relation = (owner.spec.get("relation") or {}) if owner is not None else {}
            if (owner is None or relation.get("owner") != (ctx.get("params") or {}).get("caster")
                    or relation.get("kind") not in CONTRACT_KINDS):
                return False
            continue
        if key == "owner.shield_gt0":
            owner = ctx.get("owner")
            if owner is None or owner.shield <= 0:
                return False
            continue
        if key == "target.power_gte_owner_plus":
            owner, target = ctx.get("owner"), ctx.get("target")
            owner_power = owner.spec.get("power_max") if owner is not None else None
            target_power = target.spec.get("power_max") if target is not None else None
            if owner_power is None or target_power is None or target_power < owner_power + want:
                return False
            continue
        if key == "team.active_psychic_in":
            active = (ctx.get("scene") or {}).get("active_psychic") or {}
            if active.get(str(ctx.get("team"))) not in want:
                return False
            continue
        if key == "team.alive_lt_enemy":
            units = ctx.get("units") or {}
            alive = sum(1 for unit in units.values() if unit.alive and unit.team == ctx.get("team"))
            enemy_alive = sum(1 for unit in units.values() if unit.alive and unit.team != ctx.get("team"))
            if (alive < enemy_alive) != want:
                return False
            continue
        if key == "enemy.has_dead":
            units = ctx.get("units") or {}
            has_dead = any(not unit.alive and unit.team != ctx.get("team") for unit in units.values())
            if has_dead != want:
                return False
            continue
        if key in ("team.dead_count_gte", "team.dead_count_lt"):   # 己阵（插件绑定阵营）已死亡单位数，含契约/神使
            units = ctx.get("units") or {}
            dead = sum(1 for u in units.values() if u.team == ctx["team"] and not u.alive)
            if (dead >= want) != (key == "team.dead_count_gte"):
                return False
            continue
        if key in ("enemy.dead_count_lte", "enemy.dead_count_gt"):
            units = ctx.get("units") or {}
            dead = sum(1 for unit in units.values() if unit.team != ctx["team"] and not unit.alive)
            if (dead <= want) != (key == "enemy.dead_count_lte"):
                return False
            continue
        if key == "team.god_element_kinds_gte":
            units = ctx.get("units") or {}
            elements = {str(unit.spec.get("element")) for unit in units.values()
                        if unit.team == ctx["team"] and unit.spec.get("relation") is None
                        and str(unit.spec.get("element")) in GOD_ELEMENTS}
            if len(elements) < want:
                return False
            continue
        if key == "team.same_god_element_gte":
            counts = {}
            wanted = set(want["elements"])
            for unit in (ctx.get("units") or {}).values():
                element = str(unit.spec.get("element"))
                if (unit.team == ctx["team"] and unit.spec.get("relation") is None and element in wanted):
                    counts[element] = counts.get(element, 0) + 1
            if max(counts.values() or [0]) < want["value"]:
                return False
            continue
        if key == "team.god_elements_each_and_max_lte":
            counts = {}
            wanted = set(want["elements"])
            for unit in (ctx.get("units") or {}).values():
                element = str(unit.spec.get("element"))
                if (unit.team == ctx["team"] and unit.spec.get("relation") is None and element in wanted):
                    counts[element] = counts.get(element, 0) + 1
            if len(counts) != len(wanted) or max(counts.values() or [0]) > want["max"]:
                return False
            continue
        if key == "team.alive_god_element_kinds_gte":
            wanted = set(want["elements"])
            elements = {str(unit.spec.get("element")) for unit in (ctx.get("units") or {}).values()
                        if unit.team == ctx["team"] and unit.alive
                        and str(unit.spec.get("element")) in wanted}
            if len(elements) < want["value"]:
                return False
            continue
        if key == "enemy.any_status":
            units, statuses = ctx.get("units") or {}, ctx.get("statuses")
            if statuses is None or not any(unit.team != ctx["team"] and unit.alive
                                           and statuses.has(unit.uid, want)
                                           for unit in units.values()):
                return False
            continue
        if key == "enemy.same_row_all_dead":
            owner, dead_target, units = ctx.get("owner"), ctx.get("target"), ctx.get("units") or {}
            if (owner is None or dead_target is None or dead_target.team == owner.team
                    or dead_target.slot % 3 != owner.slot % 3 or dead_target.alive
                    or any(unit.team != owner.team and unit.alive
                           and unit.slot % 3 == owner.slot % 3 for unit in units.values())):
                return False
            continue
        if key == "enemy.no_action_count_gte":
            units, statuses = ctx.get("units") or {}, ctx.get("statuses")
            if statuses is None:
                return False
            count = sum(1 for unit in units.values() if unit.team != ctx["team"] and unit.alive
                        and any(is_no_action_status(status) for status in statuses.all(unit.uid)))
            if count < want:
                return False
            continue
        if key == "owner.front_adjacent_female":
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if owner is None:
                return False
            found = any(unit.team == owner.team and unit.slot % 3 == owner.slot % 3
                        and unit.slot // 3 == owner.slot // 3 - 1 and unit.spec.get("sex") == "女"
                        for unit in units.values())
            if found != want:
                return False
            continue
        if key == "owner.hp_full":
            owner = ctx.get("owner")
            if owner is None or (owner.alive and owner.hp >= owner.max_hp) != want:
                return False
            continue
        if key == "owner.is_servant":
            owner = ctx.get("owner")
            if owner is None:
                return False
            relation = (owner.spec.get("relation") or {}) if owner is not None else {}
            if (relation.get("kind") == "神使") != want:
                return False
            continue
        if key == "owner.element_target_alive":
            owner, engine = ctx.get("owner"), ctx.get("engine")
            sources = engine.input.get("sources", {}) if engine is not None else {}
            code = sources.get("formation_code") or {}
            rows = code.get("element_skills") or []
            found = False
            if owner is not None:
                found = any(row.get("caster_uid") == owner.uid
                            and row.get("target_uid") in (engine.units if engine is not None else {})
                            and engine.units[row["target_uid"]].alive for row in rows)
            if found != want:
                return False
            continue
        if key == "owner.first_action_battle":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None:
                return False
            if (counters.get((owner.uid, "本场出手次数"), 0) == 1) != want:
                return False
            continue
        if key == "owner.alive":
            owner = ctx.get("owner")
            if owner is None or bool(owner.alive) != want:
                return False
            continue
        if key == "owner.hp_gt":
            owner = ctx.get("owner")
            if owner is None or owner.hp <= want:
                return False
            continue
        if key == "team.job_count_cmp":
            units = ctx.get("units") or {}
            roster = [u for u in units.values()
                      if u.team == ctx.get("team") and u.spec.get("relation") is None]
            counts = {job: sum(1 for u in roster if base_job(u.spec.get("job")) == job)
                      for job in BASE_JOBS}
            left = sum(counts[job] for job in want["left"])
            right = (sum(counts[job] for job in want["right"])
                     if isinstance(want["right"], list) else want["right"])
            op = want["op"]
            ok = {"gte": left >= right, "lte": left <= right, "lt": left < right}[op]
            if not ok:
                return False
            continue
        if key == "owner.target_same_row":
            owner, target = ctx.get("owner"), ctx.get("target")
            same_row = owner is not None and target is not None and owner.slot % 3 == target.slot % 3
            if same_row != want:
                return False
            continue
        if key == "team.resource_between":
            engine = ctx.get("engine")
            if engine is None:
                return False
            resource = engine.resources.get(ctx["team"], {}).get(want["name"], {})
            value = resource.get("value", 0)
            if not want["min"] <= value <= want["max"]:
                return False
            continue
        if key == "owner.resist_power_gte":      # 当前剩余的抵抗之力（开战时即面板值）
            owner, engine = ctx.get("owner"), ctx.get("engine")
            if owner is None or engine is None or engine.powers.get((owner.uid, "抵抗之力"), 0) < want:
                return False
            continue
        if key == "owner.counter_eq":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None or counters.get((owner.uid, want["name"]), 0) != want["value"]:
                return False
            continue
        if key == "team.has_other_race":         # 「己阵使用了X」：开战阵容（含已死亡）里除自身外有指定精灵
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if not any(u.team == ctx["team"] and (owner is None or u.uid != owner.uid)
                       and _race_ids(u) & set(want) for u in units.values()):
                return False
            continue
        if key == "target.race_in":              # 事件目标的本体在指定精灵之列（含皮肤，按本体归一对齐）
            target = ctx.get("target")
            if target is None or not (_race_ids(target) & set(want)):
                return False
            continue
        if key == "team.psychic_count_lte_enemy":    # 0 < 己阵累计通灵次数 ≤ 敌阵累计通灵次数
            engine = ctx.get("engine")
            team = ctx.get("team")
            if engine is None or team is None:
                return False
            mine, theirs = engine.team_psychic_count(team), engine.team_psychic_count(1 - team)
            if not 0 < mine <= theirs:
                return False
            continue
        if key == "owner.contract_race_in":      # 自身的契约精灵（召唤）是指定精灵之一
            owner, units = ctx.get("owner"), ctx.get("units") or {}
            if owner is None or not any(
                    (u.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                    and u.spec["relation"].get("owner") == owner.uid and _race_ids(u) & set(want)
                    for u in units.values()):
                return False
            continue
        if key == "owner.counter_gte":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None or counters.get((owner.uid, want["name"]), 0) < want["value"]:
                return False
            continue
        if key == "owner.counter_lt":             # 计数小于给定值（点数有上限的「之力」用它判断能否再获得）
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None or counters.get((owner.uid, want["name"]), 0) >= want["value"]:
                return False
            continue
        if key == "owner.hp_shield_base_gte":     # 持有者存活且 生命 + 灵盾 ≥ 比例 × 基础生命上限（面板生命）
            owner, engine = ctx.get("owner"), ctx.get("engine")
            base = engine.known_base_hp(owner.uid) if owner is not None and engine is not None else None
            if owner is None or not owner.alive or base is None or owner.hp + owner.shield < want * base:
                return False
            continue
        if key == "owner.hp_shield_base_lt":
            owner, engine = ctx.get("owner"), ctx.get("engine")
            base = engine.known_base_hp(owner.uid) if owner is not None and engine is not None else None
            if owner is None or not owner.alive or base is None or owner.hp + owner.shield >= want * base:
                return False
            continue
        if key == "target.alive":                # 事件目标此刻是否存活（「攻击后，若目标存活」）
            target = ctx.get("target")
            if target is None or bool(target.alive) != want:
                return False
            continue
        if key == "owner.transformed":           # 持有者正处于「变身为契约精灵」的那次出手
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None or statuses.has(owner.uid, TRANSFORM_STATUS) != want:
                return False
            continue
        if key == "actor.first_element_ult_round":   # 行动者是该阵营本大回合第一个放超杀的同种神属性精灵
            actor, engine = ctx.get("actor"), ctx.get("engine")
            if actor is None or engine is None or ctx.get("kind") != "ultimate":
                return False
            element = actor.element
            if element not in GOD_ELEMENTS or engine.round_element_ults.get((actor.team, element), 0) != 1:
                return False
            continue
        if key == "actor.first_action_round":
            actor, counters = ctx.get("actor"), ctx.get("unit_counters")
            if actor is None or counters is None or counters.get((actor.uid, "本大回合出手次数"), 0) != 1:
                return False
            continue
        if key in ("actor.is_owner_or_servant", "actor.is_servant"):
            actor, owner = ctx.get("actor"), ctx.get("owner")
            if actor is None or owner is None:
                return False
            servant = actor.spec.get("relation") == {"kind": "神使", "owner": owner.uid}
            if key == "actor.is_servant":
                if servant != want:
                    return False
            elif not (servant or actor.uid == owner.uid):
                return False
            continue
        if key == "event.multiplier_gte":
            multiplier = (ctx.get("event_hit") or {}).get("multiplier")
            if multiplier is None or multiplier < want:
                return False
            continue
        if key in ("target.restrained", "target.not_restrained", "owner_vs_actor.restrained",
                   "owner_vs_actor.not_restrained"):
            actor, target, engine = ctx.get("actor"), ctx.get("target"), ctx.get("engine")
            if key.startswith("owner_vs_actor."):
                actor, target = ctx.get("owner"), actor
            if actor is None or target is None or engine is None:
                return False
            restrained = engine.restraint_coef(actor, target, report=False, raw=True) > 1
            if restrained != key.endswith(".restrained"):
                return False
            continue
        if key == "owner.actions_round_gte":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None:
                return False
            if isinstance(want, dict) and "skills" in want:  # 只数本大回合用指定技能的出手
                done = sum(counters.get((owner.uid, ROUND_SKILL_COUNTER % sid), 0) for sid in want["skills"])
                if done < want["gte"]:
                    return False
            elif isinstance(want, dict):
                kind = want["skill_kind"]
                total = counters.get((owner.uid, "本大回合出手次数"), 0)
                ultimates = counters.get((owner.uid, "本大回合超杀次数"), 0)
                done = total if kind == "all" else (ultimates if kind == "ultimate" else total - ultimates)
                if (kind != "ultimate" and ctx.get("timing") == "出手前"
                        and ctx.get("actor") is owner
                        and (kind == "all" or ctx.get("kind") == "normal")):
                    done += 1
                if done < want["gte"]:
                    return False
            elif counters.get((owner.uid, "本大回合出手次数"), 0) < want:
                return False
            continue
        if key == "owner.actions_round_eq":
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            if owner is None or counters is None:
                return False
            if isinstance(want, dict):
                expected = want["eq"]
                if "skills" in want:
                    done = sum(counters.get((owner.uid, ROUND_SKILL_COUNTER % sid), 0)
                               for sid in want["skills"])
                    if (ctx.get("timing") == "出手前" and ctx.get("actor") is owner
                            and ctx.get("skill_id") in want["skills"]):
                        done += 1
                else:
                    kind = want["skill_kind"]
                    if kind == "ultimate":
                        done = counters.get((owner.uid, "本大回合超杀次数"), 0)
                    else:
                        done = (counters.get((owner.uid, "本大回合出手次数"), 0)
                                - counters.get((owner.uid, "本大回合超杀次数"), 0))
                        if (ctx.get("timing") == "出手前" and ctx.get("actor") is owner
                                and ctx.get("kind") == "normal"):
                            done += 1
            else:
                expected = want
                done = counters.get((owner.uid, "本大回合出手次数"), 0)
                if ctx.get("timing") == "出手前" and ctx.get("actor") is owner:
                    done += 1
            if done != expected:
                return False
            continue
        if key == "owner.psychic_nth":           # 本队第几次通灵；本次「通灵」时机里已包含本次
            owner, counters = ctx.get("owner"), ctx.get("unit_counters")
            nth = counters.get((owner.uid, "通灵次数"), 0) if owner is not None and counters else 0
            if isinstance(want, dict):
                if "eq" in want:
                    if nth != want["eq"]:
                        return False
                elif nth < want["gte"]:
                    return False
            elif nth < want:
                return False
            continue
        if key == "event.team_turns_mod":
            engine, event_team = ctx.get("engine"), ctx.get("event_team")
            if engine is None or event_team is None:
                return False
            if engine.team_turns.get(event_team, 0) % want != 0:
                return False
            continue
        if key == "event.psychic_consumed_gte":
            consumed = ctx.get("psychic_consumed")
            if consumed is None or consumed < want:
                return False
            continue
        if key == "team.tagged_status_all":
            units, statuses = ctx.get("units") or {}, ctx.get("statuses")
            tagged = [unit for unit in units.values()
                      if unit.team == ctx.get("team") and want["tag"] in unit.tags]
            if not tagged or statuses is None or any(
                    not statuses.has(unit.uid, want["status"]) for unit in tagged):
                return False
            continue
        if key == "event.vigour_before_gte":
            engine = ctx.get("engine")
            if engine is None or engine.current_vigour_before is None or engine.current_vigour_before < want:
                return False
            continue
        if key == "owner.psychic_total_gte":
            owner, total = ctx.get("owner"), ctx.get("psychic_total")
            if owner is None or total is None:
                return False
            if isinstance(total, dict):
                total = total.get(owner.team, 0)
            if total < want:
                return False
            continue
        if key == "scene.pvp":
            if bool((ctx.get("scene") or {}).get("pvp", False)) != want:
                return False
            continue
        if key == "owner.crit_rate_gte":
            owner = ctx.get("owner")
            if owner is None or (owner.panel.get("暴击率") or 0) < want:
                return False
            continue
        if key == "owner.base_crit_gte":
            owner = ctx.get("owner")
            if owner is None or (owner.panel.get("暴击率") or 0) < want:
                return False
            continue
        if key == "owner.hp_rate_gte":
            owner = ctx.get("owner")
            if owner is None or not owner.alive or owner.max_hp <= 0 or owner.hp / float(owner.max_hp) < want:
                return False
            continue
        if key == "owner.slot_in":
            owner = ctx.get("owner")
            if owner is None or owner.slot not in want:
                return False
            continue
        if key == "owner.team_sex_count_gte":
            owner, units = ctx.get("owner"), ctx.get("units")
            if owner is None or units is None:
                return False
            members = list(units.values()) if isinstance(units, dict) else list(units or ())
            teammates = [unit for unit in members if unit.team == owner.team]
            for unit in teammates:
                spec = getattr(unit, "spec", None)
                if not isinstance(spec, dict) or "sex" not in spec:
                    if report_unsupported is not None:
                        report_unsupported("owner.team_sex_count_gte", unit, "单位缺少性别数据，无法统计队伍性别数量")
                    return False
            # 是否计入契约/召唤/神使单位待验证；按开战输入阵容统计，包含已阵亡单位。
            count = sum(1 for unit in teammates if unit.spec.get("sex") == want["sex"])
            if count < want["count"]:
                return False
            continue
        if key == "enemy.same_row_count_gte":
            owner, units = ctx.get("owner"), ctx.get("units")
            if owner is None or units is None:
                return False
            count = sum(1 for unit in units.values() if unit.alive and unit.team != owner.team
                        and unit.slot % 3 == owner.slot % 3)   # 横排 = slot % 3（格子编号 (2-c)*3+r）
            if count < want:
                return False
            continue
        if key == "event.damage_positive":
            if (ctx.get("event_damage") or 0) <= 0:
                return False
            continue
        if key == "skill.id":
            if ctx.get("skill_id") != want:
                return False
            continue
        if key == "round.gte":
            if ctx.get("round", 0) < want:
                return False
            continue
        if key == "round.lte":
            if ctx.get("round", 0) > want:
                return False
            continue
        if key == "skill.kind":                  # 当前（最近一次）出手的技能类别
            if ctx.get("kind") != want:
                return False
            continue
        if key == "actor.hp_full":               # 自身生命等于生命上限（满血时类效果）
            who = ctx.get("actor") or ctx.get("owner")
            if who is None or want != (who.alive and who.hp >= who.max_hp):
                return False
            continue
        if key in ("target.base_job_in", "target.base_job_not_in", "actor.base_job_in"):
            target = ctx.get("actor") if key == "actor.base_job_in" else ctx.get("target")
            job = base_job(target.spec.get("job")) if target is not None else None
            if job is None:
                if report_unsupported is not None:
                    condition = "actor.base_job_in" if key == "actor.base_job_in" else "target.base_job"
                    subject = "事件行动者" if key == "actor.base_job_in" else "事件目标"
                    report_unsupported(condition, target, "%s的基础职业无法识别" % subject)
                return False
            if (job in want) != (key != "target.base_job_not_in"):
                return False
            continue
        if key in ("owner.status", "owner.no_status", "target.status", "actor.status"):
            who = ctx.get(key.split(".", 1)[0])
            statuses = ctx.get("statuses")
            if who is None or statuses is None:
                return False
            has_status = statuses.has(who.uid, want)
            if (key == "owner.no_status" and has_status) or (key != "owner.no_status" and not has_status):
                return False
            continue
        if key == "owner.status_unshared":       # 有该状态，且不是全阵共享次数池发放的那份
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None or not any(
                    status.shared_key is None for status in statuses.get_all(owner.uid, want)):
                return False
            continue
        if key == "owner.team_sex_count_lte":    # 己阵上阵单位中该性别数量小于等于 count
            owner, units = ctx.get("owner"), ctx.get("units")
            if owner is None or units is None:
                return False
            count = sum(1 for unit in units.values() if unit.team == owner.team
                        and unit.spec.get("relation") is None
                        and unit.spec.get("sex") == want["sex"])
            if count > want["count"]:
                return False
            continue
        if key == "owner.team_same_element_count_gte":   # 己阵与持有者同神属性的其他上阵单位数
            owner, units = ctx.get("owner"), ctx.get("units")
            element = str(owner.spec.get("element")) if owner is not None else None
            if owner is None or units is None:
                return False
            count = sum(1 for unit in units.values() if unit.team == owner.team and unit.uid != owner.uid
                        and unit.spec.get("relation") is None
                        and str(unit.spec.get("element")) == element)
            if count < want:
                return False
            continue
        if key == "team.actions_gte":            # 己阵整场累计出手次数（含额外出手）
            engine = ctx.get("engine")
            if engine is None or engine.team_action_count(ctx["team"]) < want:
                return False
            continue
        if key == "target.status_in":
            target, statuses = ctx.get("target"), ctx.get("statuses")
            if target is None or statuses is None or not any(
                    statuses.has(target.uid, name) for name in want):
                return False
            continue
        if key == "target.status_tags":
            target, statuses = ctx.get("target"), ctx.get("statuses")
            if target is None or statuses is None or not any(
                    set(want) <= status.tags for status in statuses.all(target.uid)):
                return False
            continue
        if key == "owner.status_stacks_gte":
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None or statuses.stacks(owner.uid, want["name"]) < want["stacks"]:
                return False
            continue
        if key == "owner.status_duration_left":
            owner, statuses = ctx.get("owner"), ctx.get("statuses")
            if owner is None or statuses is None or not any(
                    status.name == want["name"] and status.duration is not None
                    and status.duration.get("unit") == want["unit"]
                    and status.duration.get("left") == want["left"]
                    for status in statuses.all(owner.uid)):
                return False
            continue
        if key == "owner.has_contract":
            owner = ctx.get("owner")
            units = ctx.get("units")
            if owner is None:
                return False
            members = list(units.values()) if isinstance(units, dict) else list(units or ())
            if not members or all(unit.spec.get("relation") is None for unit in members):
                if report_unsupported is not None:
                    report_unsupported("owner.has_contract", None, "缺少单位关系数据，无法判断契约精灵")
                return False
            has_contract = owner.alive and any(
                unit.alive and (unit.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                and unit.spec["relation"].get("owner") == owner.uid for unit in members)
            if has_contract != want:
                return False
            continue
        if key in ("actor.sex", "target.sex", "owner.sex"):
            unit = ctx.get(key.split(".", 1)[0])
            if unit is None:
                return False
            spec = getattr(unit, "spec", None)
            if not isinstance(spec, dict) or "sex" not in spec:
                if report_unsupported is not None:
                    report_unsupported(key, unit, "单位缺少性别数据，无法判断性别条件")
                return False
            if spec.get("sex") != want:
                return False
            continue
        who, attr = key.split(".")
        if who == "event":
            team = ctx.get("event_team")
            if team is None or side_of(team, ctx["team"]) != want:
                return False
            continue
        if key == "owner.not_tag":
            owner = ctx.get("owner")
            if owner is None or want in owner.tags:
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


def select(selector, filt, ctx, units, allow_dead=()):
    """返回事件可用单位的 uid 列表；全体选择按 (格子, uid) 排序。

    默认只选存活单位。uid 出现在 allow_dead 里时，明确选择器（自身/行动者/目标）可以选中已死亡的单位
    （用于「击杀」「首次死亡」这类目标就是刚死亡单位的事件）；全体选择始终只含存活单位。
    """
    if selector is None:
        return []
    explicit = selector in ("自身", "行动者", "目标", "目标神攻", "目标非神攻")
    lowest_health = _LOWEST_HEALTH_SELECTOR.match(selector) if isinstance(selector, str) else None
    if selector == "自身":
        picked = [ctx.get("owner")]
    elif selector == "行动者":
        picked = [ctx.get("actor")]
    elif selector == "目标":
        picked = [ctx.get("target")]
    elif selector in ("目标神攻", "目标非神攻"):
        target = ctx.get("target")
        job = base_job(target.spec.get("job")) if target is not None else None
        if job is None:
            picked = []
        elif (selector == "目标神攻") == (job == "神攻"):
            picked = [target]
        else:
            picked = []
    elif selector == "攻击目标全体":
        targets = ctx.get("targets") or ([ctx.get("target")] if ctx.get("target") is not None else [])
        picked = [units.get(uid) if isinstance(uid, str) else uid for uid in targets]
    elif selector == "自身神使":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.spec.get("relation") == {"kind": "神使", "owner": owner.uid}),
            key=lambda u: (u.slot, u.uid))
    elif selector == "己阵同神属性":
        owner = ctx.get("owner")
        element = str(owner.spec.get("element")) if owner is not None else None
        picked = [] if element not in GOD_ELEMENTS else sorted(
            (u for u in units.values() if owner is not None and u.team == owner.team and u.alive
             and str(u.spec.get("element")) == element), key=lambda u: (u.slot, u.uid))
    elif selector == "己阵站位最前":
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive),
                        key=lambda u: (u.slot // 3, u.slot % 3, u.uid))
    elif selector == "己阵事件目标以外随机3位":
        target = ctx.get("target")
        # 原文未限定存活状态；只排除刚获得标记的单位，随机范围包含阵亡队员。
        candidates = sorted((u for u in units.values() if u.team == ctx["team"]
                             and (target is None or u.uid != target.uid)), key=lambda u: (u.slot, u.uid))
        engine = ctx.get("engine")
        picked = engine.judge.rng.sample(candidates, min(3, len(candidates))) if engine is not None else []
    elif selector == "敌阵随机4位":
        candidates = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                            key=lambda u: (u.slot, u.uid))
        engine = ctx.get("engine")
        picked = engine.judge.rng.sample(candidates, min(4, len(candidates))) if engine is not None else []
    elif selector in ("敌阵站位最前1位", "敌阵站位最前1位所在横排"):
        enemies = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                         key=lambda u: (u.slot // 3, u.slot % 3, u.uid))
        picked = enemies[:1]
        if picked and selector.endswith("所在横排"):
            row = picked[0].slot % 3
            picked = sorted((u for u in enemies if u.slot % 3 == row), key=lambda u: (u.slot, u.uid))
    elif selector == "敌阵首位":
        enemies = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        picked = sorted(enemies, key=lambda u: (u.slot, u.uid))[:1]
    elif selector == "敌阵与自身同站位":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team != owner.team and u.alive and u.slot == owner.slot),
            key=lambda u: (u.slot, u.uid))
    elif selector == "目标同横排存活单位" or selector == "攻击目标所在横排存活单位":
        target = ctx.get("target")
        picked = [] if target is None else sorted(
            (u for u in units.values() if u.team != ctx["team"] and u.alive
             and u.slot % 3 == target.slot % 3), key=lambda u: (u.slot, u.uid))
    elif selector == "目标与身后相邻1位":
        target = ctx.get("target")
        picked = []
        if target is not None:
            picked = [target] + sorted(
                (u for u in units.values() if u.team == target.team and u.alive
                 and u.slot % 3 == target.slot % 3 and u.slot // 3 == target.slot // 3 + 1),
                key=lambda u: (u.slot, u.uid))[:1]
    elif selector == "敌阵同横排站位靠前2位":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team != owner.team and u.alive
             and u.slot % 3 == owner.slot % 3), key=lambda u: (u.slot // 3, u.slot, u.uid))[:2]
    elif selector == "身前相邻女性":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive and u.spec.get("sex") == "女"
             and u.slot % 3 == owner.slot % 3 and u.slot // 3 == owner.slot // 3 - 1),
            key=lambda u: (u.slot, u.uid))
    elif selector == "敌阵同横排双攻最高":
        owner = ctx.get("owner")
        candidates = [] if owner is None else [u for u in units.values()
                                               if u.team != owner.team and u.alive
                                               and u.slot % 3 == owner.slot % 3]
        picked = sorted(candidates,
                        key=lambda u: (-max((u.stat("超物攻") or 0, u.stat("超魔攻") or 0)), u.slot, u.uid))[:1]
    elif selector.startswith("目标同横排生命上限最低"):
        target = ctx.get("target")
        count = int(selector[len("目标同横排生命上限最低"):-1])
        candidates = [] if target is None else [u for u in units.values() if u.team == target.team and u.alive
                                                and u.slot % 3 == target.slot % 3]
        picked = sorted(candidates, key=lambda u: (u.max_hp, u.slot, u.uid))[:count]
    elif selector == "自身同横排生命值上限最高1位":
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive
             and u.slot % 3 == owner.slot % 3), key=lambda u: (-u.max_hp, u.slot, u.uid))[:1]
    elif selector == "赋能目标":
        owner, engine = ctx.get("owner"), ctx.get("engine")
        sources = engine.input.get("sources", {}) if engine is not None else {}
        rows = ((sources.get("formation_code") or {}).get("element_skills") or [])
        row = next((item for item in rows if owner is not None and item.get("caster_uid") == owner.uid), None)
        target = units.get(row.get("target_uid")) if row is not None else None
        picked = [target] if target is not None else []
    elif selector == "敌阵下1位出手":
        owner, engine = ctx.get("owner"), ctx.get("engine")
        side = 1 - owner.team if owner is not None else 1 - ctx["team"]
        queue = engine.queue.queues[side] if engine is not None else []
        picked = [units[uid] for uid in queue if uid in units and units[uid].alive][:1]
    elif selector == "目标所在横排双攻最高1位":
        target = ctx.get("target")
        candidates = [] if target is None else [
            u for u in units.values() if u.team != ctx["team"] and u.alive
            and u.slot % 3 == target.slot % 3]

        def row_attack(unit):
            values = [unit.stat(name) for name in ("超物攻", "超魔攻")]
            return max((value for value in values if value is not None), default=0)
        picked = sorted(candidates, key=lambda u: (-row_attack(u), u.slot, u.uid))[:1]
    elif selector == "自身与己阵同行生命值最低其他1位":
        owner = ctx.get("owner")
        picked = [] if owner is None else [owner] + sorted(
            (u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid
             and u.slot % 3 == owner.slot % 3), key=lambda u: (u.hp, u.slot, u.uid))[:1]
    elif selector.startswith("敌阵生命值最低"):
        count = int(selector[len("敌阵生命值最低"):-1])
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                        key=lambda u: (u.hp, u.slot, u.uid))[:count]
    elif _ENEMY_BLOCK_POWER_SELECTOR.fullmatch(selector):
        count = int(_ENEMY_BLOCK_POWER_SELECTOR.fullmatch(selector).group(1))
        engine = ctx.get("engine")
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive),
                        key=lambda u: (-(engine.counter(u.uid, "格挡之力") if engine is not None else 0),
                                       u.slot, u.uid))[:count]
    elif selector.startswith("己阵生命值上限最高"):
        count = int(selector[len("己阵生命值上限最高"):-1])
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive),
                        key=lambda u: (-u.max_hp, u.slot, u.uid))[:count]
    elif selector == "敌阵与目标同属性生命上限最高2位其他":
        target = ctx.get("target")
        picked = [] if target is None else sorted(
            (u for u in units.values() if u.team != ctx["team"] and u.alive
             and u.uid != target.uid and u.element == target.element),
            key=lambda u: (-u.max_hp, u.slot, u.uid))[:2]
    elif selector in ("目标同阵营其他元素环链", "全场元素环链"):
        target, statuses = ctx.get("target"), ctx.get("statuses")
        picked = sorted((u for u in units.values() if u.alive and statuses is not None
                         and statuses.has(u.uid, "元素环链")
                         and (selector == "全场元素环链" or (target is not None
                              and u.team == target.team and u.uid != target.uid))),
                        key=lambda u: (u.slot, u.uid))
    elif selector in ("自身契约精灵", "自身神平衡或神盾契约精灵",
                      "自身神速或神攻契约精灵", "自身及神平衡或神盾契约精灵"):
        owner = ctx.get("owner")
        allowed_jobs = None
        include_owner = selector == "自身及神平衡或神盾契约精灵"
        if selector in ("自身神平衡或神盾契约精灵", "自身及神平衡或神盾契约精灵"):
            allowed_jobs = ("神平衡", "神盾")
        elif selector == "自身神速或神攻契约精灵":
            allowed_jobs = ("神速", "神攻")
        picked = [owner] if include_owner else []
        if owner is not None:
            picked.extend(unit for unit in units.values()
                          if (unit.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                          and (unit.spec.get("relation") or {}).get("owner") == owner.uid
                          and (allowed_jobs is None or base_job(unit.spec.get("job")) in allowed_jobs))
    elif selector == "自身身后存活精灵":
        # 同一横排（slot % 3）里纵深（slot // 3）更大的己阵单位；「身后且相邻1位」另有写法，这里不限相邻
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.slot % 3 == owner.slot % 3
             and u.slot // 3 > owner.slot // 3), key=lambda u: (u.slot, u.uid))
    elif selector == "自身身后随机1位存活精灵":
        owner = ctx.get("owner")
        candidates = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive
             and u.slot % 3 == owner.slot % 3 and u.slot // 3 > owner.slot // 3),
            key=lambda u: (u.slot, u.uid))
        engine = ctx.get("engine")
        picked = [engine.judge.rng.choice(candidates)] if candidates and engine is not None else []
    elif selector == "己阵存活终湮神":
        picked = sorted((u for u in units.values() if u.team == ctx["team"] and u.alive
                         and _race_ids(u) & TERMINAL_GOD_RACES), key=lambda u: (u.slot, u.uid))
    elif selector == "目标同纵列所有存活":
        target = ctx.get("target")
        picked = [] if target is None else sorted(
            (u for u in units.values() if u.team != ctx["team"] and u.alive
             and u.slot % 3 == target.slot % 3), key=lambda u: (u.slot, u.uid))
    elif _ROW_VIGOUR_SELECTOR.fullmatch(selector):
        target = ctx.get("target")
        count = int(_ROW_VIGOUR_SELECTOR.fullmatch(selector).group(1))
        candidates = [] if target is None else [u for u in units.values()
                                                if u.team == target.team and u.alive
                                                and u.slot % 3 == target.slot % 3]
        picked = sorted(candidates, key=lambda u: (-u.vigour, u.slot, u.uid))[:count]
    elif _ROW_DEFENSE_SELECTOR.fullmatch(selector):
        owner = ctx.get("owner")
        count = int(_ROW_DEFENSE_SELECTOR.fullmatch(selector).group(1))
        candidates = [] if owner is None else [u for u in units.values()
                                               if u.team == owner.team and u.alive and u.uid != owner.uid
                                               and u.slot % 3 == owner.slot % 3]
        def double_defense(unit):
            return max(unit.stat("超物防") or 0, unit.stat("超魔防") or 0)
        picked = sorted(candidates, key=lambda u: (double_defense(u), u.slot, u.uid))[:count]
    elif selector == "己阵存活持有者":
        # 「存活的<名字>获得…」：效果对象就是持有者自己（存活时生效），与插件条件 owner.alive 配合
        owner = ctx.get("owner")
        picked = [owner] if owner is not None and owner.alive else []
    elif selector == "自身横排最前神速":
        # 「自身所在横排站位最前的神速精灵」：己方、同横排（slot % 3）、神速职业、存活、纵深最小；可以是自身
        owner = ctx.get("owner")
        candidates = [] if owner is None else [u for u in units.values()
                                               if u.team == owner.team and u.alive
                                               and u.slot % 3 == owner.slot % 3
                                               and base_job(u.spec.get("job")) == "神速"]
        chosen = min(candidates, key=lambda u: (u.slot // 3, u.slot, u.uid)) if candidates else None
        picked = [] if chosen is None else [chosen]
    elif selector == "己阵生命比例不高于自身随机1位其他存活精灵":
        # 「己阵生命值比例少于等于持有者的随机1位其他精灵」：按 当前生命/上限 比较，随机取 1 位
        owner = ctx.get("owner")
        engine = ctx.get("engine")
        ratio = (owner.hp / float(owner.max_hp)
                 if owner is not None and owner.alive and owner.max_hp > 0 else None)
        candidates = [] if ratio is None else sorted(
            (u for u in units.values() if u.team == owner.team and u.alive and u.uid != owner.uid
             and u.max_hp > 0 and u.hp / float(u.max_hp) <= ratio), key=lambda u: (u.slot, u.uid))
        picked = [engine.judge.rng.choice(candidates)] if candidates and engine is not None else []
    elif selector == "目标同格子编号":
        # 「敌阵与自身相同格子编号（slot）的存活精灵」，用于[危机信号]
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team != owner.team and u.alive and u.slot == owner.slot),
            key=lambda u: (u.slot, u.uid))
    elif selector in ("己阵生效通灵师", "敌阵生效通灵师"):
        # 「己阵/敌阵生效通灵师」：引擎实际绑定通灵管理器的那一位（scene.active_psychic 选中的）；
        # 没有生效通灵师时不选任何人（四只我自不休的[命运领域]按它发放控制状态）
        engine = ctx.get("engine")
        team = ctx["team"] if selector == "己阵生效通灵师" else 1 - ctx["team"]
        bound = getattr(engine, "bound_psychics", {}).get(team, ()) if engine is not None else ()
        picked = [units[uid] for uid in bound if uid in units and units[uid].alive]
    elif selector == "己阵已受到攻击的存活单位":
        # 「己阵所有已受到攻击的精灵」：引擎在每段直接攻击结算前记一次标记（含被闪避、被免疫的段）
        engine = ctx.get("engine")
        picked = sorted(
            (u for u in units.values() if u.team == ctx["team"] and u.alive
             and engine is not None and engine.counter(u.uid, ATTACKED_COUNTER) > 0),
            key=lambda u: (u.slot, u.uid))
    elif selector == "敌阵存活极限战斗力最低1位":
        candidates = [u for u in units.values() if u.team != ctx["team"] and u.alive
                      and isinstance(u.spec.get("power_max"), (int, float))
                      and not isinstance(u.spec.get("power_max"), bool)]
        picked = sorted(candidates, key=lambda u: (u.spec["power_max"], u.slot, u.uid))[:1]
    elif selector in ("己阵各横排首位", "己阵各横排末位"):
        owner = ctx.get("owner")
        picked = []
        if owner is not None:
            teammates = [u for u in units.values() if u.team == owner.team and u.alive]
            for row in range(3):
                in_row = [u for u in teammates if u.slot % 3 == row]
                chosen = _row_position(in_row, selector == "己阵各横排首位")
                if chosen is not None:
                    picked.append(chosen)
    elif selector in ("敌阵同横排首位", "敌阵同横排末位"):
        owner = ctx.get("owner")
        if owner is None:
            picked = []
        else:
            in_row = [u for u in units.values() if u.team != owner.team and u.alive
                      and u.slot % 3 == owner.slot % 3]
            chosen = _row_position(in_row, selector == "敌阵同横排首位")
            picked = [] if chosen is None else [chosen]
    elif selector == "己阵同横排和同纵列":
        # 与自身同横排（slot % 3）或同纵列（slot // 3）的己阵单位，含自身。精灵试用 ledi-vs-vspl：乐蒂两次超杀
        # 后自己复活两次、同横排尼莫妮也复活两次，都回乐蒂生命 × 40%；给自己的那份不出现在超杀 trl 里（trial-27 C1 因此误判过）
        owner = ctx.get("owner")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == owner.team
             and (u.slot % 3 == owner.slot % 3 or u.slot // 3 == owner.slot // 3)), key=lambda u: (u.slot, u.uid))
    elif selector == "己阵气势最高且站位最后1位":
        allies = [u for u in units.values() if u.team == ctx["team"] and u.alive]
        picked = sorted(allies, key=lambda u: (u.vigour, u.slot // 3, u.slot, u.uid), reverse=True)[:1]
    elif selector == "敌阵气势最高1位":           # 并列按格子、uid
        alive = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        picked = sorted(alive, key=lambda u: (-u.vigour, u.slot, u.uid))[:1]
    elif selector == "敌阵双攻最高":
        alive = [u for u in units.values() if u.team != ctx["team"] and u.alive]
        def double_attack(unit):
            values = [unit.stat(name) for name in ("超物攻", "超魔攻")]
            return max((value for value in values if value is not None), default=0)
        picked = sorted(alive, key=lambda u: (-double_attack(u), u.slot, u.uid))[:1]
    elif selector == "攻击者同横排首位":
        actor = ctx.get("actor")
        row = actor.slot % 3 if actor is not None else None
        in_row = [u for u in units.values() if row is not None and u.team == actor.team
                  and u.alive and u.slot % 3 == row]
        chosen = _row_position(in_row, True)
        picked = [] if chosen is None else [chosen]
    elif selector == "敌阵神通灵师":
        picked = sorted((u for u in units.values() if u.team != ctx["team"] and u.alive
                         and isinstance(u.spec.get("psychic"), dict) and bool(u.spec["psychic"])
                         and u.element in GOD_ELEMENTS), key=lambda u: (u.slot, u.uid))
    elif selector in ("己阵神平衡或神盾通灵师", "己阵神攻或神速通灵师"):
        owner = ctx.get("owner")
        allowed = ("神平衡", "神盾") if selector == "己阵神平衡或神盾通灵师" else ("神攻", "神速")
        picked = [] if owner is None else sorted(
            (u for u in units.values() if u.team == ctx["team"] and u.alive
             and isinstance(u.spec.get("psychic"), dict) and bool(u.spec["psychic"])
             and base_job(u.spec.get("job")) in allowed), key=lambda u: (u.slot, u.uid))
    elif selector in ("己阵其他存活极限战斗力最低1位", "己阵其他存活极限战斗力最高1位"):
        actor = ctx.get("actor")
        excluded = actor.uid if actor is not None else getattr(ctx.get("owner"), "uid", None)
        candidates = [u for u in units.values() if u.team == ctx["team"] and u.alive and u.uid != excluded]

        def power(u):
            value = u.spec.get("power_max")
            return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0
        reverse = selector.endswith("最高1位")
        picked = sorted(candidates, key=lambda u: ((-power(u) if reverse else power(u)), u.slot, u.uid))[:1]
    elif selector == "敌阵极限战斗力最高神攻或神速优先":
        if ctx.get("owner") is None:
            picked = []
        else:
            candidates = [u for u in units.values() if u.team != ctx["team"] and u.alive]
            preferred = [u for u in candidates if base_job(u.spec.get("job")) in ("神攻", "神速")]
            pool = preferred or candidates

            def power(u):
                value = u.spec.get("power_max")
                return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0
            picked = sorted(pool, key=lambda u: (-power(u), u.slot, u.uid))[:1]
    elif selector == "己阵气势最高神攻":
        alive = [u for u in units.values() if u.team == ctx["team"] and u.alive
                 and base_job(u.spec.get("job")) == "神攻"]
        picked = sorted(alive, key=lambda u: (-u.vigour, u.slot, u.uid))[:1]
    elif selector == "施放者":
        caster_uid = (ctx.get("params") or {}).get("caster")
        picked = [units.get(caster_uid)]
    elif selector == "敌阵与施放者同格":
        caster_uid = (ctx.get("params") or {}).get("caster")
        caster = units.get(caster_uid)
        picked = [] if caster is None else sorted(
            (u for u in units.values() if u.team != ctx["team"] and u.alive and u.slot == caster.slot),
            key=lambda u: (u.slot, u.uid))
    elif selector == "己阵随机2位神攻":
        candidates = sorted(
            (u for u in units.values() if u.team == ctx["team"] and u.alive
             and base_job(u.spec.get("job")) == "神攻"), key=lambda u: (u.slot, u.uid))
        engine = ctx.get("engine")
        picked = engine.judge.rng.sample(candidates, min(2, len(candidates))) if engine else []
    elif selector == "己阵优先神攻极限战斗力最高1位":
        # 只在存活神攻里选；没有神攻时不选任何人（精灵试用 trial-27 B1：极与阿瑞斯都不是神攻，
        # 阿瑞斯超杀后谁也没获得[连携储备]）。缺极限战斗力的按 0 计、再按格子（待验证）
        attackers = [u for u in units.values() if u.team == ctx["team"] and u.alive
                     and base_job(u.spec.get("job")) == "神攻"]

        def power(u):
            value = u.spec.get("power_max")
            return value if isinstance(value, (int, float)) and not isinstance(value, bool) else 0
        picked = sorted(attackers, key=lambda u: (-power(u), u.slot, u.uid))[:1]
    elif selector == "自身及契约精灵":
        owner = ctx.get("owner")
        picked = [] if owner is None else [owner] + sorted(
            (u for u in units.values() if (u.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
             and u.spec["relation"].get("owner") == owner.uid), key=lambda u: (u.slot, u.uid))
    elif lowest_health is not None:
        living_only = lowest_health.group(1) is not None
        count = int(lowest_health.group(2))
        candidates = (u for u in units.values() if u.team == ctx["team"] and (u.alive or not living_only))
        picked = sorted(candidates, key=lambda u: (u.hp if u.alive else 0, u.slot, u.uid))[:count]
    else:
        mine = selector.startswith("己阵")
        picked = sorted((u for u in units.values() if (u.team == ctx["team"]) == mine),
                        key=lambda u: (u.slot, u.uid))
    include_dead = (selector in ("自身神使", "己阵事件目标以外随机3位")
                    or (lowest_health is not None and lowest_health.group(1) is None))
    picked = [u for u in picked if u is not None and
              (u.alive or (explicit and u.uid in allow_dead) or include_dead)]
    if "tag" in filt:
        picked = [u for u in picked if filt["tag"] in u.tags]
    if "not_tag" in filt:
        picked = [u for u in picked if filt["not_tag"] not in u.tags]
    if "target.base_job" in filt:                # 官方基础职业（job 编号个位 1-4），见 jobs.base_job
        picked = [u for u in picked if base_job(u.spec.get("job")) == filt["target.base_job"]]
    if "sex" in filt:
        picked = [u for u in picked if u.spec.get("sex") == filt["sex"]]
    if "race_in" in filt:
        picked = [u for u in picked if _race_ids(u) & set(filt["race_in"])]
    if "no_status" in filt:
        statuses = ctx.get("statuses")
        picked = [u for u in picked if statuses is not None and not statuses.has(u.uid, filt["no_status"])]
    if "status_from_owner" in filt:
        owner, statuses = ctx.get("owner"), ctx.get("statuses")
        picked = [u for u in picked if owner is not None and statuses is not None and any(
            status.name == filt["status_from_owner"]
            and status.params.get("source_uid") == owner.uid for status in statuses.all(u.uid))]
    if "hp_rate_lte" in filt:
        picked = [u for u in picked if u.max_hp > 0 and u.hp / float(u.max_hp) <= filt["hp_rate_lte"]]
    if "hp_rate_gt" in filt:
        picked = [u for u in picked if u.max_hp > 0 and u.hp / float(u.max_hp) > filt["hp_rate_gt"]]
    team_job = {"己阵神速": "神速", "己阵神攻": "神攻", "己阵神平衡": "神平衡", "己阵神盾": "神盾"}.get(selector)
    if team_job is not None:
        picked = [u for u in picked if base_job(u.spec.get("job")) == team_job]
    if selector == "己阵站位最前":
        picked = picked[:1]
    return [u.uid for u in picked]


def _row_position(units, first):
    """取同一横排最前或最后的存活单位；同格时按 uid 升序取第一个。"""
    if not units:
        return None
    if first:
        return min(units, key=lambda unit: (unit.slot // 3, unit.uid))
    deepest = max(unit.slot // 3 for unit in units)
    return min((unit for unit in units if unit.slot // 3 == deepest), key=lambda unit: unit.uid)
