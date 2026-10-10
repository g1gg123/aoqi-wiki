"""导出原始字段及可读行动日志，不将显示字段当作计算公式。"""
import base64
import json
import os

from aoqi_client.protocol import display_buff_note


def _ses_text(ses):
    """ses 解释的一句话：表缺失、未登记、非法值都照实写，不猜含义、不发明失败概率。"""
    if not isinstance(ses, dict):
        return "没有 ses 解释（只保留原码）"
    if ses.get("known"):
        type_name = ses.get("type_name")
        return "解释：%s（type=%r%s，effect_id=%r）；来源：%s" % (
            ses.get("name"), ses.get("type"), "" if not type_name else " %s" % type_name,
            ses.get("effect_id"), ses.get("source"))
    return ses.get("source") or "只保留原码，不猜含义"


def _identity_text(block):
    """身份台账的一条状态：只列已知字段，缺字段不编造。"""
    if not isinstance(block, dict):
        return "—"
    parts = []
    for key, label in (("race_id", "raceId"), ("face_id", "faceId"),
                       ("normal_skill_id", "普攻技能号"),
                       ("effective_super_skill_id", "有效超杀技能号"),
                       ("race_type_ids", "属性组"), ("trans_from_race_id", "初次变身种族")):
        if key in block:
            parts.append("%s=%r" % (label, block[key]))
    return "，".join(parts) or "—"


def _append_protocol_diagnostics(lines, result):
    """battle-log.txt 末尾的协议诊断段：ses 解释、状态显示串、身份变化（含 before/after）。

    全部是战报观察，与引擎预测无关，也不计入任何一致率。
    """
    battles = result.get("battles") or []
    if not battles:
        return
    lines.append("")
    lines.append("协议诊断（战报观察，不计入任何一致率；isse/ishit/isIm/ses 是不同维度，"
                 "不合成「攻击成功/必定失败」）：")
    lines.append("  SkillExecuteXML：%s" % (result.get("skill_execute_source")
                                            or "缺少 SkillExecuteXML 小表：只保留原码，不猜含义"))
    for index, battle in enumerate(battles, 1):
        lines.append("  战报 %d（%s）：SkillExecuteXML %s" % (
            index, battle.get("battle_id"), battle.get("skill_execute_source") or "缺少小表"))
        for action in battle.get("actions") or []:
            ses = action.get("skill_execute") or {}
            lines.append("    #%s：ses 原值 %r；%s" % (
                action.get("index"), action.get("execute_code"), _ses_text(ses)))
            for group in action.get("display_buffs") or []:
                lines.append("      状态显示串 %s（%s %s）：" % (
                    group.get("path"), group.get("role") or "角色未确认",
                    group.get("target_uid") or "目标 UID 缺失"))
                for item in group.get("items") or []:
                    lines.append("        原值 %r → %s；目标 UID %s；path %s" % (
                        item.get("raw"), display_buff_note(item),
                        item.get("target_uid") or "缺失", item.get("path")))
            for target in action.get("targets") or []:
                for group in target.get("display_buffs") or []:
                    lines.append("      状态显示串 %s（目标 %s）：" % (
                        group.get("path"), group.get("target_uid") or "目标 UID 缺失"))
                    for item in group.get("items") or []:
                        lines.append("        原值 %r → %s；目标 UID %s；path %s" % (
                            item.get("raw"), display_buff_note(item),
                            item.get("target_uid") or "缺失", item.get("path")))
        observed = battle.get("identity_observations") or {}
        for event in observed.get("events") or []:
            lines.append("      身份变化：第 %s 条记录 %s（%s，%s）：%s" % (
                event.get("record"), event.get("path"), event.get("unit") or "单位未定位",
                event.get("role") or "角色未确认",
                "时机 %s（%s）" % (event.get("timing_name") or "未确认",
                                  "已确认" if event.get("timing_confirmed") else "未确认")))
            lines.append("        before %s → after %s%s" % (
                _identity_text(event.get("before")), _identity_text(event.get("after")),
                "" if not event.get("unit_note") else "；%s" % event["unit_note"]))
        if observed.get("note"):
            lines.append("      身份台账：%s" % observed["note"])
    dimensions = result.get("judgment_dimensions") or {}
    if dimensions:
        lines.append("  判定维度说明：")
        for key in ("isse", "ishit", "isIm", "ses", "note"):
            if dimensions.get(key):
                lines.append("    %s：%s" % (key, dimensions[key]))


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
        for f in battle["fighters"]:
            lines.append("  初始：队 %r / 玩家 %r / 单位 %r / raceId %r / 生命 %r/%r / 气势 %r / 坐标 %r" %
                         (f["team_id"], f["player_name"], f["fighter_id"], f["race_id"],
                          f["hp"], f["max_hp"], f["vigour"], f["position"]))
            lines.append("    规范字段：face_id %r / 原始 raceId %r（字段存在 %r）/ 原始 faceId %r"
                         "（字段存在 %r）/ 灵盾 %r（字段存在 %r）/ 身份标记 %r / 初始 buffId %r" %
                         (f.get("face_id"), f.get("original_race_id"), f.get("original_race_present"),
                          f.get("original_face_id"), f.get("original_face_present"), f.get("shield"),
                          f.get("shield_present"), f.get("identity_flags"), f.get("initial_buff_ids")))
        for action in battle["actions"]:
            s = action["source"]
            if action["kind"] == "representer_event":
                lines.append("  #%d：虚拟代表事件；队 %r；执行状态 %r；记录序号 %r" %
                             (action["index"], s["team_id"], action["execute_buffer_id"],
                              action["reported_round_number"]))
            else:
                lines.append("  #%d：队 %r / 玩家 %r / 单位 %r → 技能 %r；执行码 %r；记录序号 %r"
                             "；本方回合号 %r" %
                             (action["index"], s["team_id"], s["player_name"], s["fighter_id"],
                              action["skill_id"], action["execute_code"], action["reported_round_number"],
                              action["reported_player_round_number"]))
            if s["reported_hp"] is not None or s["reported_vigour"] is not None:
                lines.append("    来源报告生命 %r 气势 %r" % (s["reported_hp"], s["reported_vigour"]))
            for t in action["targets"]:
                lines.append("    目标：队 %r / 玩家 %r / 单位 %r；命中 %r 暴击 %r 格挡 %r 免疫 %r；"
                             "真正受击 %r；报告生命 %r 气势 %r" %
                             (t["team_id"], t["player_name"], t["fighter_id"], t["hit"],
                              t["critical"], t["block"], t["immunity"], t.get("effect"),
                              t["reported_hp"], t["reported_vigour"]))
            for change in action["changes"]:
                lines.append("    单位/状态变化 %s：%s" %
                             (change["kind"], json.dumps(_serializable(change["raw"]), ensure_ascii=False)))
                normalized = change.get("normalized") or {}
                if normalized.get("kind") in ("transform", "transform_attr", "summon", "self_replication"):
                    lines.append("      规范化：%s" %
                                 json.dumps(_serializable(normalized), ensure_ascii=False))
    _append_protocol_diagnostics(lines, result)
    if result.get("diagnostics"):
        lines.append("")
        lines.append("协议诊断：")
        lines.extend("  %s" % item for item in result["diagnostics"])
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
