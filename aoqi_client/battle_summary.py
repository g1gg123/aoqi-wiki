"""汇总服务器最后报告的单位状态；不模拟规则或推断活动计分。"""
import math


def _hp(value):
    if type(value) is int:
        return value if value >= 0 else None
    return value if type(value) is float and math.isfinite(value) and value >= 0 else None


def summarize_state(fighters, actions):
    """按队伍、玩家、单位区分身份，顺序覆盖生命，并保留证据位置。"""
    states, warnings = {}, []

    def identity(team, player, fighter):
        if type(team) not in (int, str) or not isinstance(player, str) or type(fighter) not in (int, str):
            warnings.append("单位身份字段缺失或类型异常，无法可靠合并末尾状态")
            return None
        return team, player, fighter

    def ensure(key):
        if key not in states:
            states[key] = {"team_id": key[0], "player_name": key[1], "fighter_id": key[2],
                           "race_id": None, "name": None, "hp": None, "vigour": None,
                           "last_action_index": 0, "hp_path": None,
                           "participation": "unknown", "entry_evidence": []}
        return states[key]

    def unresolved(team, player, fighter, path):
        # 无法识别的记录单独保留；可能是同一单位，不猜测合并或计分。
        state = {"team_id": team if type(team) in (int, str) else "unknown",
                 "player_name": player, "fighter_id": fighter, "race_id": None,
                 "name": None, "hp": None, "vigour": None, "last_action_index": 0,
                 "hp_path": path, "participation": "unknown", "entry_evidence": [],
                 "identity_unresolved": True}
        states[("unresolved", path)] = state
        return state

    for fighter in fighters:
        key = identity(fighter["team_id"], fighter["player_name"], fighter["fighter_id"])
        if key is None:
            unresolved(fighter["team_id"], fighter["player_name"], fighter["fighter_id"], fighter["path"])
            continue
        if key in states:
            warnings.append("初始单位身份重复，不能可靠区分：%r" % (key,))
            states[key]["identity_unresolved"] = True
            unresolved(fighter["team_id"], fighter["player_name"], fighter["fighter_id"], fighter["path"])
            continue
        state = ensure(key)
        raw = fighter["raw"]
        state.update({"race_id": fighter["race_id"], "name": fighter["name"],
                      "hp": _hp(fighter["hp"]), "vigour": fighter["vigour"],
                      "hp_path": fighter["path"] + "/hp",
                      "participation": ("awaiting_entry" if raw.get("ics") is True and
                                        raw.get("is") is False else "initial")})

    for action in actions:
        source = action["source"]
        values = [(source, action["path"] + "/cn/ahp", action["kind"] == "skill",
                   "ahp" in action["raw"].get("cn", {}))]
        values.extend((target, target["path"] + "/tn/ahp", False,
                       "ahp" in target["raw"].get("tn", {}))
                      for target in action["targets"] if target["kind"] == "fighter")
        for value, path, acted, has_hp in values:
            if value is source and action["kind"] == "representer_event" and value["fighter_id"] is None:
                continue
            key = identity(value["team_id"], value["player_name"], value["fighter_id"])
            if key is None:
                unresolved(value["team_id"], value["player_name"], value["fighter_id"], path)
                continue
            state = ensure(key)
            if acted:
                state["participation"] = "observed"
                state["entry_evidence"].append({"kind": "skill_source", "path": action["path"]})
            # 无生命字段时不覆盖；非法新值则转未知，不能继续使用旧的正生命。
            if has_hp:
                state.update({"hp": _hp(value["reported_hp"]),
                              "last_action_index": action["index"], "hp_path": path})
                if state["hp"] is None:
                    warnings.append("%s 的生命值无效，末尾生命记为未知" % path)
            if value["reported_vigour"] is not None:
                state["vigour"] = value["reported_vigour"]
        for change in action["changes"]:
            if change["kind"] != "summon":
                continue
            raw = change["raw"]
            key = identity(raw.get("ti"), raw.get("pn"), raw.get("ci"))
            if key is not None:
                state = ensure(key)
                state["participation"] = "observed"
                state["entry_evidence"].append({"kind": "summon", "path": change["path"]})
            else:
                unresolved(raw.get("ti"), raw.get("pn"), raw.get("ci"), change["path"])

    teams = {}
    for state in states.values():
        team = teams.setdefault(state["team_id"], {"team_id": state["team_id"],
                                "alive_count": 0, "dead_count": 0, "unknown_count": 0,
                                "awaiting_entry_count": 0})
        if state.get("identity_unresolved"):
            status = "unknown"
        elif state["participation"] == "awaiting_entry":
            status = "awaiting_entry"
        elif state["hp"] is None or state["participation"] == "unknown":
            status = "unknown"
        else:
            status = "alive" if state["hp"] > 0 else "dead"
        state["status"] = status
        team[status + "_count"] += 1
    last = actions[-1]["index"] if actions else None
    covered = bool(states) and last is not None and all(
        s["last_action_index"] == last and s["hp"] is not None and
        not s.get("identity_unresolved") for s in states.values())
    if not covered:
        warnings.append("最后一条行动未提供所有单位的有效生命；汇总沿用各单位最近记录，不代表完整终局快照")
    return {"basis": "last_reported_state", "capture_complete": None,
            "final_snapshot_covers_all": covered, "fighters": list(states.values()),
            "teams": list(teams.values()), "warnings": warnings,
            "activity_survival_count": None,
            "limitations": ["存活为已记录生命与入场证据的汇总，不是关卡计分",
                            "退场、变身与复制的完整语义尚未验证"]}
