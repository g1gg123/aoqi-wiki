"""服务器状态观察轨迹及对照；不执行战斗规则，也不预测未来。"""
import copy
import math


def _check_battle(battle):
    if (not isinstance(battle, dict) or type(battle.get("version")) is not int or battle.get("version") != 1 or
            battle.get("protocol_status") != "client_mapped_unverified"):
        raise ValueError("仅支持已映射的版本 1 战报")
    if not isinstance(battle.get("fighters"), list) or not isinstance(battle.get("actions"), list):
        raise ValueError("战报缺少 fighters/actions 数组")
    def object_at(value, path):
        if not isinstance(value, dict):
            raise ValueError("%s 应为对象" % path)
        return value

    def array_at(value, path):
        if not isinstance(value, list):
            raise ValueError("%s 应为数组" % path)
        return value

    def unit_at(unit, path, has_raw=True):
        object_at(unit, path)
        if has_raw:
            object_at(unit.get("raw"), path + "/raw")
        if not isinstance(unit.get("path"), str) and has_raw:
            raise ValueError("%s/path 应为字符串" % path)

    for index, fighter in enumerate(battle["fighters"]):
        unit_at(fighter, "fighters/%d" % index)
    for index, action in enumerate(battle["actions"]):
        path = "actions/%d" % index
        unit_at(action, path)
        if action.get("kind") not in ("skill", "representer_event", "unclassified"):
            raise ValueError("%s/kind 为未知记录类型" % path)
        unit_at(action.get("source"), path + "/source", has_raw=False)
        for ti, target in enumerate(array_at(action.get("targets"), path + "/targets")):
            unit_at(target, path + "/targets/%d" % ti)
            if target.get("kind") not in ("fighter", "representer"):
                raise ValueError("%s/targets/%d/kind 为未知目标类型" % (path, ti))
        for ci, change in enumerate(array_at(action.get("changes"), path + "/changes")):
            object_at(change, path + "/changes/%d" % ci)
            object_at(change.get("raw"), path + "/changes/%d/raw" % ci)


def _identity(unit):
    team, player, fighter = unit.get("team_id"), unit.get("player_name"), unit.get("fighter_id")
    if type(team) is not int or type(fighter) is not int or not isinstance(player, str):
        raise ValueError("单位身份应包含整数队伍/单位 ID 与玩家名称")
    return team, player, fighter


def _number(value, path):
    if value is not None and (type(value) not in (int, float) or
                              (type(value) is float and not math.isfinite(value)) or value < 0):
        raise ValueError("%s 应为有限非负数值或空值" % path)
    return value


def build_timeline(battle):
    """每步保存最后报告值。读取顺序不代表动作内部的已验证结算顺序。"""
    _check_battle(battle)
    units, steps, diagnostics = {}, [], []
    for fighter in battle["fighters"]:
        key = _identity(fighter)
        if key in units:
            raise ValueError("初始单位身份重复：%r" % (key,))
        path = fighter["path"]
        units[key] = {
            "team_id": key[0], "player_name": key[1], "fighter_id": key[2],
            "initial_race_id": fighter.get("race_id"),
            "initial_max_hp": _number(fighter.get("max_hp"), path + "/maxHp"),
            "initial_position": copy.deepcopy(fighter.get("position")),
            "initial_summon_flags": {k: fighter.get("raw", {}).get(k) for k in ("ics", "is")},
            "last_reported_hp": _number(fighter.get("hp"), path + "/hp"),
            "last_reported_vigour": _number(fighter.get("vigour"), path + "/vigour"),
            "hp_path": path + "/hp" if fighter.get("hp") is not None else None,
            "vigour_path": path + "/vigour" if fighter.get("vigour") is not None else None,
        }
    steps.append({"index": 0, "kind": "initial", "path": battle.get("path"),
                  "units": copy.deepcopy(list(units.values())), "observations": [], "unresolved_changes": []})
    unresolved = 0
    for index, action in enumerate(battle["actions"], 1):
        observations = []

        def observe(item, kind, path):
            hp = _number(item.get("reported_hp"), path + "/ahp")
            vigour = _number(item.get("reported_vigour"), path + "/avg")
            observation = {"kind": kind, "team_id": item.get("team_id"),
                           "player_name": item.get("player_name"), "fighter_id": item.get("fighter_id"),
                           "path": path, "reported_hp": hp, "reported_vigour": vigour,
                           "applied": False, "net_hp_change": None}
            observations.append(observation)
            if kind == "representer":
                return
            key = _identity(item)
            if key not in units:
                diagnostics.append({"code": "unknown_unit", "step": index, "path": path,
                                    "team_id": key[0], "fighter_id": key[2]})
                return
            unit = units[key]
            observation["applied"] = hp is not None or vigour is not None
            if hp is not None:
                before = unit["last_reported_hp"]
                observation["net_hp_change"] = hp - before if before is not None else None
                unit["last_reported_hp"], unit["hp_path"] = hp, path + "/ahp"
            if vigour is not None:
                unit["last_reported_vigour"], unit["vigour_path"] = vigour, path + "/avg"

        observe(action["source"], "representer" if action["kind"] == "representer_event" else "fighter",
                action["path"] + "/cn")
        for target in action["targets"]:
            observe(target, target["kind"], target["path"] + "/tn")
        changes = copy.deepcopy(action["changes"])
        unresolved += len(changes)
        steps.append({"index": index, "kind": action["kind"], "path": action["path"],
                      "skill_id": action.get("skill_id"),
                      "reported_round_number": action.get("reported_round_number"),
                      "observations": observations, "units": copy.deepcopy(list(units.values())),
                      "unresolved_changes": changes})
    return {"schema_version": 1, "battle_id": battle.get("battle_id"),
            "coverage": "partial_observations", "simulation_ready": False,
            "reported_winner": battle.get("reported_winner"), "steps": steps,
            "unresolved_change_count": unresolved, "diagnostics": diagnostics,
            "limitations": ["只更新服务器显式报告的生命/气势；净变化不等于攻击伤害",
                            "记录内采用来源再目标的读取顺序，不保证游戏内部结算时序",
                            "最后报告值可能过期；初始最大生命、形态、站位、召唤标记不随未解释事件更新",
                            "召唤、变身、状态、行动资格及死亡触发尚未结算；不汇总通用存活计分"]}


def _without_paths(value, owners):
    if isinstance(value, dict):
        result = {k: _without_paths(v, owners) for k, v in value.items() if k != "path"}
        # 嵌套事件中的玩家名是身份字段，不得当显示名称直接丢弃。
        for field, team_field in (("pn", "ti"), ("cpn", "cti"), ("tpn", "tti")):
            if field in value:
                player = value[field]
                per_team = owners.get(value.get(team_field), {})
                if isinstance(player, str) and player in per_team:
                    result[field] = {"owner_index": per_team[player]}
        return result
    if isinstance(value, list):
        return [_without_paths(v, owners) for v in value]
    return value


def _comparison_view(battle):
    # 玩家名称可以变化，但同队不同玩家仍须区分；用初始表的玩家顺序对应。
    owners = {}
    for fighter in battle["fighters"]:
        team, player, _ = _identity(fighter)
        per_team = owners.setdefault(team, {})
        per_team.setdefault(player, len(per_team))

    def actor(item):
        result = {k: _without_paths(v, owners) for k, v in item.items() if k not in ("path", "player_name", "raw")}
        player = item.get("player_name")
        per_team = owners.get(item.get("team_id"), {})
        result["owner_index"] = (per_team[player] if player in per_team else {"unknown_player": player})
        return result

    fighters = []
    for f in battle["fighters"]:
        view = actor(f)
        view.pop("name", None)
        view["initial_fields"] = _without_paths(f.get("raw", {}), owners)
        for name in ("name", "customName"):
            view["initial_fields"].pop(name, None)
        fighters.append(view)
    actions = []
    for a in battle["actions"]:
        actions.append({
            "kind": a["kind"], "source": actor(a["source"]), "skill_id": a.get("skill_id"),
            "execute_code": a.get("execute_code"), "execute_buffer_id": a.get("execute_buffer_id"),
            "execute_pet_dragon_ids": a.get("execute_pet_dragon_ids"),
            "reported_round_number": a.get("reported_round_number"),
            "reported_player_round_number": a.get("reported_player_round_number"),
            "targets": [actor(t) for t in a["targets"]],
            "changes": _without_paths(a["changes"], owners),
            "source_numbers": _without_paths(a.get("raw", {}).get("cn", {}), owners),
            "target_numbers": [_without_paths(t.get("raw", {}).get("tn", {}), owners) for t in a["targets"]],
        })
    return fighters, actions


def _first_difference(left, right, path=""):
    if isinstance(left, dict) and isinstance(right, dict):
        for key in dict.fromkeys([*left, *right]):
            child = path + "/" + str(key) if path else str(key)
            if key not in left or key not in right:
                return {"field": child, "left": left.get(key), "right": right.get(key),
                        "left_present": key in left, "right_present": key in right}
            difference = _first_difference(left[key], right[key], child)
            if difference:
                return difference
    elif isinstance(left, list) and isinstance(right, list):
        for index, (lvalue, rvalue) in enumerate(zip(left, right)):
            difference = _first_difference(lvalue, rvalue, path + "/" + str(index))
            if difference:
                return difference
        if len(left) != len(right):
            return {"field": path + "/length", "left": len(left), "right": len(right)}
    elif left != right or isinstance(left, bool) != isinstance(right, bool):
        return {"field": path, "left": left, "right": right}
    return None


def compare_battles(left, right):
    """定位受检字段的第一处差异；相等不代表独立引擎或完整协议已验证。"""
    build_timeline(left)
    build_timeline(right)
    lf, la = _comparison_view(left)
    rf, ra = _comparison_view(right)
    difference = _first_difference(lf, rf, "fighters")
    step = 0
    if difference is None:
        for step, (lvalue, rvalue) in enumerate(zip(la, ra), 1):
            difference = _first_difference(lvalue, rvalue)
            if difference:
                break
    if difference is None and len(la) != len(ra):
        step = min(len(la), len(ra)) + 1
        difference = {"field": "action_count", "left": len(la), "right": len(ra)}
    if difference is None:
        step = max(len(la), len(ra)) + 1
        difference = _first_difference(left.get("reported_winner"), right.get("reported_winner"), "reported_winner")
    if difference:
        difference["step"] = step
        difference["left_path"] = left["actions"][step - 1]["path"] if 0 < step <= len(la) else left.get("path")
        difference["right_path"] = right["actions"][step - 1]["path"] if 0 < step <= len(ra) else right.get("path")
    return {"status": "different" if difference else "equal_observations",
            "first_difference": difference, "simulation_ready": False,
            "scope": "初始单位、已映射行动、cn/tn 数值及嵌套变化、服务器报告胜方；不比较全部未知顶层字段",
            "identity_policy": "队伍/战斗单位 ID 保持一致，玩家按初始出现顺序对应；不猜测不同 ID 的映射"}
