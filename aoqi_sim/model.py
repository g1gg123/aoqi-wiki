"""对战输入 BattleInput 的结构与校验。

BattleInput 是纯 dict（便于 JSON 往返）：
{
  "version": 1,
  "units": [单位, ...],
  "heroes": {"0": 英雄技或 None, "1": 英雄技或 None},
  "scene": {"seed", "max_rounds", "challenger", "restraint", "formation_affix": {"0": 0–9 或 null, "1": 0–9 或 null},
            "plugins": {"0": [插件ID], "1": [...]},
            "handlers": {"0": ["scene:<名>"], "1": [...]},
            "rules": {规则覆盖}, "lineup": "6+1" 等或 None, "resources": {"0": {名称: {"value", "max"}}},
            "stop_on_unsupported": 遇到未实现的机制是否立即中止（默认 false：记录并继续）},
  "era": "lingchu"（可选，时代包 ID；缺省回退 aoqi_sim.era.default_era_id()，见 aoqi_sim/era.py）,
  "sources": {来源说明，引擎不读取}
}
单位：{"uid", "team", "fighter_id", "race_id", "element", "name", "slot", "panel", "skills", "skill_book",
       "relation", "plugins", "handlers", "tags", "initial", "job"（整数、字符串或 None）, "base_hp",
       "base_race_id"（图鉴 groupRaceId 链的根 raceId）, "sex"（女、男、无或 None；取单位自身 raceId）,
       "psychic"（可选，通灵技规则：{"skill_id", "spec"（psychic.parse_psychic 的结果）, "form"（通灵形态
       {"race_id", "normal", "ultimate"} 或 None）}）}
base_hp：可选，手填的基础生命值上限（没有面板的单位用；面板生命优先）。
skill_book：可选，默认 {}；以技能 ID 的十进制字符串为键，记录实际技能及倍率、次数、子句和 kind_hint。
initial：战报中的开战快照（生命、灵盾、气势已包含开战时机的效果，引擎不再重复叠加这些数值）。
单位插件项：插件 ID，或 {"id", "params"?, "plugin"?}；带 plugin 时是内联插件（子句翻译结果），不查插件目录。
英雄技：{"skill_id", "stats"（四项超属性定值）, "hp"（生命定值）, "damage_up", "damage_taken_down", "parsed"}
"""
import copy
import re

PANEL_KEYS = ("生命", "速度", "超物攻", "超魔攻", "超物防", "超魔防", "暴击率", "防暴率", "命中率",
              "闪避率", "破击率", "格挡率", "强化之力", "抵抗之力", "起始气势")
STATS = ("超物攻", "超魔攻", "超物防", "超魔防")
SKILL_KINDS = ("normal", "ultimate")
# 关联单位：契约/召唤（契约精灵）、神使（同格）、克隆（以撒的克隆体）、异灵（秩序的异灵，同格）
RELATIONS = ("契约", "召唤", "神使", "克隆", "异灵", "天觉契约")
# 契约精灵：战报路径记作「契约」，阵型代码路径记作「召唤」（背包 sppl 召唤契约精灵），两者同指
CONTRACT_KINDS = ("契约", "召唤", "天觉契约")
# 「己阵使用…精灵」计数对象（F 系列 S1，2026-10-21；用户对 E12 的回答）：
#   计入：上阵主精灵 + 独立占格的契约/召唤精灵（战报「契约」与阵型代码「召唤」同指）；
#   不计：神使、书灵（不产生战斗单位）、异灵、克隆体、天觉（type=8 召唤，关系种类是「天觉契约」）。
# 2026-12-02 Wave4：原本只有英雄技开战条件（heroes.counted_units）按这个口径计数，
# 词条/技能的「己阵使用神X精灵 N 位」谓词（plugins 的 team.god_element*）却把契约精灵排除在外，
# 导致 bi_44723076993 / bi_44723024834 敌阵 5 只神光只数到 4 只、天命 [造化归一] 不触发
# （战报铁证：敌方 7662 第 2 次及以后的通灵各自「-18 后 +6」，+6 只可能来自造化归一的
# 「后续通灵时，获得6点通灵之魂」）。这里把口径提到 model，两处共用同一个常量。
COUNTED_CONTRACT_KINDS = tuple(kind for kind in CONTRACT_KINDS if kind != "天觉契约")


def counted_relation(relation):
    """「己阵使用…精灵」计数对象：上阵主精灵 + 独立占格的契约/召唤精灵。

    relation 为 None（上阵主精灵）或 kind 属于 COUNTED_CONTRACT_KINDS 时计入；
    神使（同格）、书灵（不产生战斗单位）、异灵、克隆体、天觉契约都不计。
    2026-12-02 Wave6：该判断原先在 plugins.counted_lineup_unit 与 heroes.counted_units
    各写一份，inputs 的女娲英雄技（306643）仍按 `relation is None` 只数主精灵；
    现在统一走这里，dict 与 Unit 两种调用方共用同一口径。
    """
    kind = (relation or {}).get("kind")
    return kind is None or kind in COUNTED_CONTRACT_KINDS


# 技能选目标规则的 kind 白名单（第 2 批 E1）。rules/target.py 实现的规则由
# `rules.target.IMPLEMENTED_KINDS` 反查这份白名单（见 tests/sim/test_generic_gaps_2.py），
# 新增 kind 时两处都要登记：这里的输入校验与 rules 里的选目标实现。
TARGET_RULE_KINDS = (
    # rules/target.py 的 pick_by_rule 实现（IMPLEMENTED_KINDS）
    "横排最后", "敌阵最后", "身后相邻", "纵列", "横排", "各横排首位",
    "战力最高", "战力最低", "优先隐身", "优先克制", "生命值最少", "可行动优先",
    # 第 4 批 G1-4：「攻击目标与敌阵最后1位精灵」（诺雅通灵形态）：默认目标 + 敌阵最后 1 位，
    # 同一位时不重复；第二目标由 Engine.pick_targets 一次算好
    "目标与敌阵最后",
    # 「攻击目标及目标相邻的2位精灵」（潘多拉 7618）：默认目标 + 上下左右相邻、多于 N 位随机取 N 位，
    # 相邻目标由 Engine.pick_targets 一次算好
    "目标及相邻",
    # 不在 rules/target.py 里实现：辅助己阵所有（引擎 no_attack 骨架）、优先状态（装配时写进 target_rule）
    "辅助己阵所有", "优先状态",
)
DEFAULT_SCENE = {"seed": 0, "max_rounds": 20, "challenger": 0, "pvp": False, "arena_adjust": False,
                 "elite_hunt": False,
                 "plugins": {"0": [], "1": []},
                 "handlers": {"0": [], "1": []},
                 "active_psychic": {"0": None, "1": None},
                 "rules": {}, "lineup": None, "resources": {"0": {}, "1": {}},
                 "restraint": None, "formation_affix": {"0": None, "1": None}, "stop_on_unsupported": False}
_LINEUP = re.compile(r"^(\d)\+(\d)$")
_HANDLER = re.compile(r"^handler:\d+$")


class InputError(ValueError):
    pass


def uid_of(team, fighter_id):
    return "%d:%s" % (team, fighter_id)


def _num(v):
    """有限数值：拒绝 bool、NaN 与无穷。"""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return False
    return v == v and abs(v) != float("inf")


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
    _check_relation_cycles(units, seen)
    _check_slots(units)
    for team in (0, 1):
        if not any(u["team"] == team for u in units):
            raise InputError("阵营 %d 没有单位" % team)
    out["heroes"] = _check_heroes(out.get("heroes"))
    out["scene"] = _check_scene(out.get("scene"))
    _check_era(out)
    out.setdefault("sources", {})
    return out, _lineup_warnings(units, out["scene"])


def _check_unit(u, where, pending=False):
    if not isinstance(u, dict):
        raise InputError("%s 应为对象" % where)
    for key in ("uid", "team", "fighter_id", "race_id", "name", "slot", "skills"):
        if key not in u:
            raise InputError("%s 缺少 %s" % (where, key))
    if not (isinstance(u["uid"], str) and u["uid"]):
        raise InputError("%s：uid 应为非空字符串" % where)
    if u["team"] not in (0, 1):
        raise InputError("%s：team 应为 0 或 1" % where)
    slot = u["slot"]
    if not (pending and slot is None) and (not isinstance(slot, int) or isinstance(slot, bool) or not 0 <= slot <= 8):
        raise InputError("%s：slot 应为 0–8" % where)
    for key, default in (("panel", None), ("relation", None), ("plugins", []), ("tags", []), ("initial", None),
                         ("handlers", []), ("job", None), ("base_hp", None), ("skill_book", {}),
                         ("psychic", None)):
        u.setdefault(key, copy.deepcopy(default))
    if "sex" in u and not (u["sex"] is None or (isinstance(u["sex"], str) and u["sex"] in ("女", "男", "无"))):
        raise InputError("%s.sex 应为女、男、无或 null" % where)
    u.setdefault("element", None)
    if u["element"] is not None:
        if isinstance(u["element"], bool) or not isinstance(u["element"], (int, str)) or u["element"] == "":
            raise InputError("%s.element 应为整数、非空字符串或 null" % where)
        u["element"] = str(u["element"])
    psychic = u["psychic"]
    if psychic is not None and not (isinstance(psychic, dict) and isinstance(psychic.get("spec"), dict)
                                    and {"trigger", "effect", "rules"} <= set(psychic["spec"])
                                    and (psychic.get("form") is None or isinstance(psychic["form"], dict))):
        raise InputError("%s.psychic 应为 {skill_id, spec{trigger, effect, rules}, form} 或 null" % where)
    if u["base_hp"] is not None and not (_num(u["base_hp"]) and u["base_hp"] > 0):
        raise InputError("%s.base_hp 应为正数或 null" % where)
    if u["job"] is not None and (isinstance(u["job"], bool) or not isinstance(u["job"], (int, str))):
        raise InputError("%s.job 应为整数、字符串或 null" % where)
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
        if initial["max_hp"] <= 0:
            raise InputError("%s.initial.max_hp 应为正数" % where)
        if not 0 <= initial["hp"] <= initial["max_hp"]:
            raise InputError("%s.initial.hp 应在 0 到 max_hp 之间" % where)
        if initial["vigour"] < 0:
            raise InputError("%s.initial.vigour 不能为负数" % where)
        initial.setdefault("shield", 0)
        if not _num(initial["shield"]) or initial["shield"] < 0:
            raise InputError("%s.initial.shield 应为不小于 0 的有限数值" % where)
        for key in ("computed", "defer_hp"):
            if key in initial and not isinstance(initial[key], bool):
                raise InputError("%s.initial.%s 应为 true/false" % (where, key))
        for key in ("runtime_max_hp", "runtime_hp", "hero_hp", "anti_crit_hp_rate"):
            if key in initial and (not _num(initial[key]) or initial[key] < 0):
                raise InputError("%s.initial.%s 应为有限非负数" % (where, key))
        if "runtime_max_hp" in initial and initial["runtime_max_hp"] <= 0:
            raise InputError("%s.initial.runtime_max_hp 应为正数" % where)
        if "runtime_hp" in initial and initial["runtime_hp"] > initial.get("runtime_max_hp", initial["max_hp"]):
            raise InputError("%s.initial.runtime_hp 不能高于运行初始生命上限" % where)
    has_hp = panel is not None and _num(panel.get("生命")) and panel["生命"] > 0
    if not has_hp and initial is None:
        raise InputError("%s：需要面板生命或开战值 initial" % where)
    skills = u["skills"]
    for kind in SKILL_KINDS:
        s = skills.get(kind) if isinstance(skills, dict) else None
        _check_skill(s, "%s.skills.%s" % (where, kind))
    book = u["skill_book"]
    if not isinstance(book, dict):
        raise InputError("%s.skill_book 应为对象" % where)
    for key, entry in book.items():
        location = "%s.skill_book.%s" % (where, key)
        if not isinstance(key, str) or re.fullmatch(r"[0-9]+", key) is None:
            raise InputError("%s：键应为技能 ID 的十进制字符串" % location)
        _check_skill(entry, location)
        if (not isinstance(entry["id"], int) or isinstance(entry["id"], bool)
                or str(entry["id"]) != key):
            raise InputError("%s.id 应为与键一致的整数" % location)
        entry.setdefault("kind_hint", None)
        if entry["kind_hint"] not in ("normal", "ultimate", None):
            raise InputError("%s.kind_hint 应为 normal、ultimate 或 null" % location)
    rel = u["relation"]
    if rel is not None:
        if (not isinstance(rel, dict) or rel.get("kind") not in RELATIONS
                or not isinstance(rel.get("owner"), str) or not rel["owner"]):
            raise InputError("%s.relation 应为 {kind: 契约/召唤/天觉契约/神使/克隆/异灵, owner: uid}" % where)
        if rel["owner"] == u["uid"]:
            raise InputError("%s.relation 不能指向自身" % where)
    if not isinstance(u["tags"], list) or not all(isinstance(x, str) for x in u["tags"]):
        raise InputError("%s.tags 应为字符串列表" % where)
    if not isinstance(u["plugins"], list):
        raise InputError("%s.plugins 应为列表" % where)
    for n, p in enumerate(u["plugins"]):
        ok = (isinstance(p, str) and p) or (
            isinstance(p, dict) and set(p) <= {"id", "params", "plugin"} and isinstance(p.get("id"), str) and p["id"]
            and isinstance(p.get("params", {}), dict) and isinstance(p.get("plugin", {}), dict))
        if not ok:
            raise InputError("%s.plugins[%d] 应为插件 ID 或 {id, params, plugin}" % (where, n))
    if u.get("summon") is not None:
        if pending:
            raise InputError("%s：待召唤模板不能再嵌套 summon" % where)
        _check_unit(u["summon"], where + ".summon", pending=True)
        if u["summon"]["team"] != u["team"]:
            raise InputError("%s.summon：天觉必须与主人同阵营" % where)
        relation = u["summon"].get("relation")
        if relation is not None and (relation["kind"] != "天觉契约" or relation["owner"] != u["uid"]):
            raise InputError("%s.summon：关系必须是本单位的天觉契约" % where)
    if u.get("almighty") is not None and not isinstance(u["almighty"], dict):
        raise InputError("%s.almighty 应为官方原文对象" % where)
    if u.get("form_skills") is not None:
        if not isinstance(u["form_skills"], dict):
            raise InputError("%s.form_skills 应为技能对象" % where)
        for kind in SKILL_KINDS:
            _check_skill(u["form_skills"].get(kind), where + ".form_skills." + kind)
    if not isinstance(u["handlers"], list) or not all(
            isinstance(h, str) and _HANDLER.match(h) for h in u["handlers"]):
        raise InputError("%s.handlers 应为形如 handler:<raceId> 的字符串列表" % where)


def _check_skill(s, where):
    """图鉴技能与技能簿共用倍率、次数和子句校验。"""
    if not isinstance(s, dict) or "id" not in s or "multiplier" not in s:
        raise InputError("%s 应包含 id 与 multiplier" % where)
    if s["multiplier"] is not None:
        if not _num(s["multiplier"]):
            raise InputError("%s.multiplier 应为数值或 null" % where)
        if s["multiplier"] < 0:
            raise InputError("%s.multiplier 不能为负数" % where)
    if "split_total" in s and (not _num(s["split_total"]) or s["split_total"] <= 0):
        raise InputError("%s.split_total 应为正数" % where)
    if "rest_multiplier" in s and (not _num(s["rest_multiplier"]) or s["rest_multiplier"] < 0):
        raise InputError("%s.rest_multiplier 应为非负数" % where)
    if "target_rule" in s:
        target_rule = s["target_rule"]
        kinds = TARGET_RULE_KINDS
        if not isinstance(target_rule, dict) or target_rule.get("kind") not in kinds:
            raise InputError("%s.target_rule 的 kind 未登记" % where)
        # 「优先状态」按状态名参数化（撼空龙皇 7257 天命「优先攻击敌阵带有[断业标记]的精灵」）
        allowed = ({"kind", "status"} if target_rule["kind"] == "优先状态"
                   else {"kind", "count"} if target_rule["kind"] == "目标及相邻" else {"kind"})
        if set(target_rule) - allowed:
            raise InputError("%s.target_rule 有未登记字段" % where)
        if target_rule["kind"] == "优先状态" and not (
                isinstance(target_rule.get("status"), str) and target_rule["status"]):
            raise InputError("%s.target_rule 的 status 应为非空字符串" % where)
    s.setdefault("count", 1)
    s.setdefault("clauses", [])
    if not isinstance(s["count"], int) or isinstance(s["count"], bool) or s["count"] < 1:
        raise InputError("%s.count 应为正整数" % where)
    if not isinstance(s["clauses"], list) or not all(isinstance(c, str) for c in s["clauses"]):
        raise InputError("%s.clauses 应为字符串列表" % where)


def _check_relation_cycles(units, by_uid):
    """关联链必须终止在无关联的单位：成环（含同格互指）会伪装成合法的同格关联。"""
    for n, u in enumerate(units):
        path, cur = [], u
        while cur is not None and cur["relation"] is not None:
            if cur["uid"] in path:
                raise InputError("units[%d]：关联关系成环（%s）" % (n, " → ".join(path + [cur["uid"]])))
            path.append(cur["uid"])
            cur = by_uid.get(cur["relation"]["owner"])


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
    if heroes is not None and not isinstance(heroes, dict):
        raise InputError("heroes 应为对象或 null")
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


def _check_era(out):
    """顶层可选的 "era"（时代包 ID）。

    **缺省时绝不写入新键**：既有输入的规范化结果与重构前逐键相同（快照/字典等价对比测试不受影响），
    缺省时代由 ``Engine.__init__`` 回退到 ``aoqi_sim.era.default_era_id()``（即 "lingchu"）。
    """
    if "era" not in out:
        return
    era = out.get("era")
    if era is None:                 # 显式 null 视为未提供：删掉键，保持与缺省完全等价
        out.pop("era", None)
        return
    if not isinstance(era, str):
        raise InputError("era 应为时代包 ID 字符串")
    era = era.strip()
    if not era:
        raise InputError("era 不能为空字符串")
    out["era"] = era


def _check_scene(scene):
    if scene is not None and not isinstance(scene, dict):
        raise InputError("scene 应为对象或 null")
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
    if not isinstance(out["pvp"], bool):
        raise InputError("scene.pvp 应为 true 或 false")
    if not isinstance(out["arena_adjust"], bool):
        raise InputError("scene.arena_adjust 应为 true 或 false")
    if not isinstance(out["elite_hunt"], bool):
        raise InputError("scene.elite_hunt 应为 true 或 false")
    out["plugins"] = _team_map(out["plugins"], "scene.plugins", list,
                               lambda key, v: _check_str_list(v, "scene.plugins.%s" % key))
    out["handlers"] = _team_map(out["handlers"], "scene.handlers", list, _check_scene_handlers)
    out["active_psychic"] = _team_map(out["active_psychic"], "scene.active_psychic", lambda: None,
                                      _check_active_psychic)
    out["formation_affix"] = _team_map(out["formation_affix"], "scene.formation_affix", lambda: None,
                                       _check_formation_affix)
    if not isinstance(out["rules"], dict):
        raise InputError("scene.rules 应为对象")
    if not isinstance(out["stop_on_unsupported"], bool):
        raise InputError("scene.stop_on_unsupported 应为 true 或 false")
    if out["lineup"] is not None and not (isinstance(out["lineup"], str) and _LINEUP.match(out["lineup"])):
        raise InputError("scene.lineup 应为「主体数+关联数」，例如 6+1")
    out["resources"] = _team_map(out["resources"], "scene.resources", dict, _check_resource_dict)
    out["restraint"] = _check_restraint(out["restraint"])
    return out


def _check_formation_affix(key, value):
    """阵型加成编号：整数 0–9；None 表示用户未提供。"""
    if value is not None and (not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= 9):
        raise InputError("scene.formation_affix.%s 应为 0–9 的整数或 null" % key)
    return value


def _check_restraint(value):
    """scene.restraint：{coeffs: {攻方属性: {受击属性: 系数}}, weak, strong}。"""
    if value is None:
        return None
    if not isinstance(value, dict) or set(value) != {"coeffs", "weak", "strong"}:
        raise InputError("scene.restraint 应为包含 coeffs、weak、strong 的对象或 null")
    coeffs = value["coeffs"]
    if not isinstance(coeffs, dict):
        raise InputError("scene.restraint.coeffs 应为对象")
    out = {}
    for attacker, targets in coeffs.items():
        if not isinstance(attacker, str) or not isinstance(targets, dict):
            raise InputError("scene.restraint.coeffs 的属性键应为字符串，值应为对象")
        row = {}
        for target, coefficient in targets.items():
            if not isinstance(target, str):
                raise InputError("scene.restraint.coeffs.%s 的受击属性键应为字符串" % attacker)
            if not _num(coefficient) or coefficient < 0:
                raise InputError("scene.restraint.coeffs.%s.%s 应为不小于 0 的有限数值" % (attacker, target))
            row[target] = coefficient
        out[attacker] = row
    for key in ("weak", "strong"):
        if not _num(value[key]) or value[key] < 0:
            raise InputError("scene.restraint.%s 应为不小于 0 的有限数值" % key)
    return {"coeffs": out, "weak": value["weak"], "strong": value["strong"]}


def _check_scene_handlers(key, value):
    if not isinstance(value, list) or not all(
            isinstance(s, str) and s.startswith("scene:") and len(s) > 6 for s in value):
        raise InputError("scene.handlers.%s 应为 scene: 开头且名称非空的字符串列表" % key)
    return list(value)


def _check_active_psychic(key, value):
    if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value < 1):
        raise InputError("scene.active_psychic.%s 应为正整数或 null" % key)
    return value


def _check_str_list(v, where):
    if not isinstance(v, list) or not all(isinstance(x, str) for x in v):
        raise InputError("%s 应为字符串列表" % where)
    return list(v)


def _check_resource_dict(key, v):
    """scene.resources.<阵营>：{资源名: {"value": 数值, "max": 数值或 null}}。"""
    if not isinstance(v, dict):
        raise InputError("scene.resources.%s 应为对象" % key)
    out = {}
    for name, entry in v.items():
        where = "scene.resources.%s.%s" % (key, name)
        if not isinstance(entry, dict):
            raise InputError("%s 应为对象" % where)
        value = entry.get("value")
        if not _num(value):
            raise InputError("%s.value 应为数值" % where)
        if value < 0:
            raise InputError("%s.value 不能为负数" % where)
        cap = entry.get("max")
        if cap is not None:
            if not _num(cap):
                raise InputError("%s.max 应为数值或 null" % where)
            if cap < 0:
                raise InputError("%s.max 不能为负数" % where)
            if value > cap:
                raise InputError("%s.value 不能超过 max" % where)
        out[name] = dict(entry)
    return out


def _team_map(value, where, empty, check):
    """把键为 0/1 或 "0"/"1" 的映射规整为字符串键；其他键或结构错误抛 InputError。"""
    if not isinstance(value, dict):
        raise InputError("%s 应为对象，键为 0 或 1" % where)
    out = {"0": empty(), "1": empty()}
    for key, v in value.items():
        k = str(key)
        if k not in out or isinstance(key, bool):
            raise InputError("%s.%s：键应为 0 或 1" % (where, key))
        out[k] = check(k, v)
    return out


def _lineup_warnings(units, scene):
    if scene["lineup"] is None:
        return []
    mains_max, related_max = [int(x) for x in _LINEUP.match(scene["lineup"]).groups()]
    team = scene["challenger"]
    mains = [u for u in units if u["team"] == team and u["relation"] is None]
    related = [u for u in units if u["team"] == team and u["relation"] is not None
               and u["relation"]["kind"] not in ("神使", "天觉契约", "异灵")]
    warnings = []
    if len(mains) > mains_max:
        warnings.append("阵营 %d 的主体单位有 %d 个，超过上阵规则 %s" % (team, len(mains), scene["lineup"]))
    if len(related) > related_max:
        warnings.append("阵营 %d 的关联单位有 %d 个，超过上阵规则 %s" % (team, len(related), scene["lineup"]))
    return warnings
