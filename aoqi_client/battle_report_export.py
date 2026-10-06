"""导出原始字段及可读行动日志，不将显示字段当作计算公式。"""
import base64
import json
import os


def _serializable(value, active=None):
    """保留二进制值，检测循环引用，避免输出无法读取的 JSON。"""
    active = set() if active is None else active
    if isinstance(value, bytes):
        return {"_encoding": "base64", "data": base64.b64encode(value).decode("ascii")}
    if isinstance(value, (dict, list)):
        if id(value) in active:
            raise ValueError("战报包含循环引用，无法无损导出为 JSON")
        active.add(id(value))
        try:
            if isinstance(value, dict):
                return {str(k): _serializable(v, active) for k, v in value.items()}
            return [_serializable(v, active) for v in value]
        finally:
            active.remove(id(value))
    return value


def render_log(result):
    lines = ["奥奇传说战报检查", "状态：%s" % result["status"],
             "说明：这是服务器战报的字段映射，尚未验证完整语义，也不是独立模拟结果。"]
    for warning in result["warnings"]:
        lines.append("警告：%s" % warning)
    for index, battle in enumerate(result["battles"], 1):
        lines.extend(["", "战报 %d：%s；版本 %r；%s" %
                      (index, battle["battle_id"], battle["version"], battle["protocol_status"]),
                      "服务器报告的胜方：%r" % battle["reported_winner"],
                      "初始单位：%d；行动记录：%d" %
                      (len(battle["fighters"]), len(battle["actions"])),
                      "记录类型统计：%r" % battle.get("action_counts", {})])
        for player in battle.get("players", []):
            lines.append("  队 %r / 玩家 %r：英雄技 %r；阵型 %r / 等级 %r" %
                         (player["team_id"], player["player_name"], player["hero_skill_id"],
                          player["formation_id"], player["formation_level"]))
        summary = battle.get("final_state")
        if summary is not None:
            lines.append("末尾状态（各单位最近报告值；不是活动计分）：")
            lines.append("  抓包完整性 %r；最后行动覆盖全部生命 %r" %
                         (summary["capture_complete"], summary["final_snapshot_covers_all"]))
            for team in summary["teams"]:
                lines.append("  队 %r：存活 %d；死亡 %d；待入场 %d；未知 %d" %
                             (team["team_id"], team["alive_count"], team["dead_count"],
                              team["awaiting_entry_count"], team["unknown_count"]))
            for warning in summary["warnings"]:
                lines.append("  提示：%s" % warning)
            for fighter in summary["fighters"]:
                lines.append("  单位 %r / 队 %r / 玩家 %r：生命 %r；%s；最近生命记录 #%d" %
                             (fighter["fighter_id"], fighter["team_id"], fighter["player_name"],
                              fighter["hp"], fighter["status"], fighter["last_action_index"]))
        for f in battle["fighters"]:
            lines.append("  初始：队 %r / 玩家 %r / 单位 %r / raceId %r / 生命 %r/%r / 气势 %r / 坐标 %r" %
                         (f["team_id"], f["player_name"], f["fighter_id"], f["race_id"],
                          f["hp"], f["max_hp"], f["vigour"], f["position"]))
        for action in battle["actions"]:
            s = action["source"]
            if action["kind"] == "representer_event":
                lines.append("  #%d：虚拟代表事件；队 %r；执行状态 %r；记录序号 %r" %
                             (action["index"], s["team_id"], action["execute_buffer_id"],
                              action["reported_round_number"]))
            else:
                lines.append("  #%d：队 %r / 玩家 %r / 单位 %r → 技能 %r；执行码 %r；记录序号 %r" %
                             (action["index"], s["team_id"], s["player_name"], s["fighter_id"],
                              action["skill_id"], action["execute_code"], action["reported_round_number"]))
            if s["reported_hp"] is not None or s["reported_vigour"] is not None:
                lines.append("    来源报告生命 %r 气势 %r" % (s["reported_hp"], s["reported_vigour"]))
            for t in action["targets"]:
                lines.append("    目标：队 %r / 玩家 %r / 单位 %r；命中 %r 暴击 %r 格挡 %r 免疫 %r；报告生命 %r 气势 %r" %
                             (t["team_id"], t["player_name"], t["fighter_id"], t["hit"],
                              t["critical"], t["block"], t["immunity"],
                              t["reported_hp"], t["reported_vigour"]))
            for change in action["changes"]:
                lines.append("    单位/状态变化 %s：%s" %
                             (change["kind"], json.dumps(_serializable(change["raw"]), ensure_ascii=False)))
    return "\n".join(lines) + "\n"


def write_inspection(directory, result):
    """先完成序列化，再写入文件；无效输入不会覆盖旧结果。"""
    text = json.dumps(_serializable(result), ensure_ascii=False, indent=2, allow_nan=False)
    log = render_log(result)
    os.makedirs(directory, exist_ok=True)
    paths = []
    for name, content in [("battle-inspection.json", text), ("battle-log.txt", log)]:
        path = os.path.join(directory, name)
        temporary = path + ".tmp"
        try:
            with open(temporary, "w", encoding="utf-8") as f:
                f.write(content)
            os.replace(temporary, path)
        finally:
            if os.path.exists(temporary):
                os.remove(temporary)
        paths.append(path)
    return paths
