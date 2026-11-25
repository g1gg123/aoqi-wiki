"""发现并检查服务器战报；字段映射不代表独立战斗模拟已验证。"""
from collections import Counter
import struct

from aoqi_client.amf3 import Amf3Error, decode
from aoqi_client.gamemsg import iter_frames
from aoqi_client.pcap import BYTE_ORDER_MAGIC, PcapError, SHB, server_streams
from aoqi_client.protocol import (change_kind, display_buff_note, explain_execute_code,
                                  identity_flags, normalize_change_record, parse_display_buff,
                                  parse_int_list)

# 会改身份／技能／属性的变化类型：t=1（transform）与 t=6（transform_attr，只改属性组）。
# t=3/5 只让已有单位登场，不改身份（规格第 3 节第 2、4 条）。
IDENTITY_CHANGE_TYPES = (1, 6)

# isse/ishit/isIm/ses 是四个不同维度：这里只并列展示原值，不合成「攻击成功/必定失败」结论。
JUDGMENT_DIMENSIONS = {
    "isse": "是否真正受击（战报 trl[] 一层的 SkillResultKeys.EFFECT）",
    "ishit": "是否命中（客户端命中判定的结果，与「真正受击」不是同一维度）",
    "isIm": "是否免疫（免疫判定的结果，与命中、受击不是同一维度）",
    "ses": "服务器技能执行返回码（SkillExecuteXML；只说明执行返回，不等于命中/受击/免疫）",
    "note": "四个维度互相独立，任何组合都不合成「攻击成功」或「必定失败」的结论；本工具也不修改执行规则",
}


def _walk(value, path="$", seen=None):
    """遍历对象图，避免 AMF3 对象引用导致死循环。"""
    seen = set() if seen is None else seen
    if not isinstance(value, (dict, list)) or id(value) in seen:
        return
    seen.add(id(value))
    if isinstance(value, dict):
        if "or" in value and "fr" in value:
            yield path, value
            return
        for key, item in value.items():
            child = path + "/" + str(key).replace("~", "~0").replace("/", "~1")
            if key == "br" and isinstance(item, dict) and not ("or" in item and "fr" in item):
                yield child, item
            yield from _walk(item, child, seen)
    else:
        for index, item in enumerate(value):
            yield from _walk(item, path + "/" + str(index), seen)


def _array(value, path):
    if not isinstance(value, list):
        raise ValueError("%s 应为数组" % path)
    return value


def _object(value, path):
    if not isinstance(value, dict):
        raise ValueError("%s 应为对象" % path)
    return value


def _uid_text(team_id, fighter_id):
    """`tti:tci` 形式的单位标识；任一项缺失时返回 None（可缺失，不拼半个 UID）。"""
    if team_id is None or fighter_id is None:
        return None
    return "%s:%s" % (team_id, fighter_id)


def _subject(role, role_field, team_id, fighter_id, player_id=None):
    """一条数值／变化属于谁：角色（来源/目标）、原始字段名、原始队伍号与单位号、拼好的 uid。

    `role_field` 是原始字段名（cn 属于来源、tn 属于目标），`team_id`/`fighter_id` 是原值；
    缺字段时 uid 为 None，消费方仍可用 path 与 record 定位原始记录（规格 D1）。
    """
    return {"role": role, "role_field": role_field, "team_id": team_id, "fighter_id": fighter_id,
            "player_id": player_id, "uid": _uid_text(team_id, fighter_id)}


def _explain_ses(action, table=None):
    """ses（技能执行返回码）的解释：字段缺失与表缺失都只保留原值，不猜含义。"""
    if not isinstance(action, dict) or "ses" not in action:
        return {"code": None, "name": None, "effect_id": None, "type": None, "type_name": None,
                "legal": None, "known": False,
                "source": "本条记录没有 ses 字段：只保留原值，不猜含义"}
    return explain_execute_code(action.get("ses"), table)


def _skill_execute_source(table):
    """SkillExecuteXML 小表的来源说明：缺表时明确写出来，不假装已经解释。"""
    if not isinstance(table, dict):
        return "缺少 SkillExecuteXML 小表：只保留原码，不猜含义"
    return "调用方传入的 SkillExecuteXML 快照（%d 条返回码；服务器技能执行返回码表）" % len(table)


def _changes(numbers, path, diagnostics=None, subject=None):
    """按官方 SkillNumUnitType 常量标注变化类型；每种记录另给 normalized，原值一律保留。

    subject 记这条数值属于谁（见 `_subject`）：来源 cn 是「来源」、目标 tn 是「目标」。
    """
    changes = []
    for index, value in enumerate(_array(numbers.get("rl", []), path + "/rl")):
        cp = "%s/rl/%d" % (path, index)
        value = _object(value, cp)
        if type(value.get("t")) is not int:
            raise ValueError("%s/t 应为整数变化类型" % cp)
        normalized = normalize_change_record(value)
        for note in normalized.get("diagnostics") or []:
            _note(diagnostics, "%s：%s" % (cp, note))
        changes.append({"path": cp, "kind": change_kind(value.get("t")), "raw": value,
                        "normalized": normalized, "subject": dict(subject) if subject is not None else None})
    return changes


def _note(diagnostics, message):
    """把诊断挂到本模块统一的 diagnostics 列表上；没有传列表时忽略（旧调用者兼容）。"""
    if diagnostics is not None and message not in diagnostics:
        diagnostics.append(message)


def _int_field(raw, key, path, diagnostics, label=None):
    """读一个可缺失的整数字段；缺失为 None，类型不对时保留原值并在诊断里点名 path。"""
    label = label or key
    if not isinstance(raw, dict) or key not in raw:
        return None
    value = raw[key]
    if isinstance(value, bool):
        _note(diagnostics, "%s/%s（%s）的值 %r 不是整数" % (path, key, label, value))
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    _note(diagnostics, "%s/%s（%s）的值 %r 不是整数" % (path, key, label, value))
    return None


def _display_buff_diagnostics(numbers, path, diagnostics, subject=None):
    """显示用状态串（bd_bfs/ad_bfs）按「显示类型_buffId_…」解析；结果只作诊断与观察元数据。

    初始 `bfs` 是普通整数 buffId 列表，不走这里（`parse_int_list` 那条路照旧），两种格式继续分开。
    每条 item 都带 path、目标 UID（`tti:tci` 之类，可缺失）与角色；未知显示类型照录
    （`display_type_known=False`），不默默当「出现」。
    """
    subject = subject or {}
    out = []
    for key in ("bd_bfs", "ad_bfs"):
        value = numbers.get(key)
        if value in (None, ""):
            continue
        field_path = "%s/%s" % (path, key)
        items = value if isinstance(value, list) else str(value).split(",")
        parsed = []
        for item in items:
            if not isinstance(item, str):
                _note(diagnostics, "%s 的项 %r 不是状态显示串" % (field_path, item))
                continue
            entry = parse_display_buff(item)
            if entry is None:
                continue
            if entry["buff_id"] is None:
                _note(diagnostics, "%s 的状态显示串 %r 缺少可解析的 buffId（第 1 段）"
                      % (field_path, item))
            entry = dict(entry, path=field_path, role=subject.get("role"),
                         role_field=subject.get("role_field"), team_id=subject.get("team_id"),
                         fighter_id=subject.get("fighter_id"), target_uid=subject.get("uid"),
                         player_id=subject.get("player_id"))
            parsed.append(entry)
        phase = "结算前" if key.startswith("bd") else "结算后"
        if parsed:
            out.append({"field": key, "path": field_path, "phase": phase, "role": subject.get("role"),
                        "role_field": subject.get("role_field"), "target_uid": subject.get("uid"),
                        "player_id": subject.get("player_id"), "items": parsed})
    return out


_EFFECT_FIELDS = (
    ("bb_hps", "结算前", "生命"),
    ("ab_hps", "结算后", "生命"),
    ("bb_vgs", "结算前", "气势"),
    ("ab_vgs", "结算后", "气势"),
    ("bb_shps", "结算前", "灵盾"),
    ("ab_shps", "结算后", "灵盾"),
)


def _buffer_effects_diagnostics(numbers, path, diagnostics, subject=None):
    """生命/气势/灵盾的状态效果（bb_*/ab_*，`buffId_数值_批次号`，`BufferNumResult.parseServerResponce`）。"""
    from aoqi_client.protocol import parse_buffer_effect
    subject = subject or {}
    effects = []
    for field_name, phase, kind in _EFFECT_FIELDS:
        raw_val = numbers.get(field_name)
        if raw_val in (None, ""):
            continue
        field_path = "%s/%s" % (path, field_name)
        items = raw_val if isinstance(raw_val, list) else str(raw_val).split(",")
        for item in items:
            item_str = str(item).strip()
            if not item_str:
                continue
            parsed = parse_buffer_effect(item_str)
            if parsed is None:
                continue
            if parsed.get("error"):
                _note(diagnostics, "%s 数值效果解析异常：%s" % (field_path, parsed["error"]))
            effects.append({
                "field": field_name,
                "phase": phase,
                "kind": kind,
                "path": field_path,
                "role": subject.get("role"),
                "role_field": subject.get("role_field"),
                "target_uid": subject.get("uid"),
                "player_id": subject.get("player_id"),
                "team_id": subject.get("team_id"),
                "fighter_id": subject.get("fighter_id"),
                "buff_id": parsed.get("buff_id"),
                "value": parsed.get("value"),
                "changeset": parsed.get("changeset"),
                "no_source": parsed.get("no_source", False),
                "raw": parsed.get("raw"),
                "error": parsed.get("error"),
            })
    return effects


_ATTACK_FIELDS = ("att_hps", "att_shps", "att_vgs")
_COUNTER_FIELDS = ("sb_hps", "sb_shps", "sb_vgs")


def _attack_diagnostics(numbers, path, diagnostics):
    """解析 cn/tn 上的攻击字段（att_hps, att_shps, att_vgs, sb_hps, sb_shps, sb_vgs）。"""
    from aoqi_client.protocol import parse_segments
    if not isinstance(numbers, dict):
        return None

    raw_attack = {}
    has_any = False
    for f in _ATTACK_FIELDS + _COUNTER_FIELDS:
        if f in numbers and numbers[f] not in (None, ""):
            raw_attack[f] = numbers[f]
            has_any = True

    if not has_any:
        return None

    notes = []

    # 解析直接攻击段
    hp_segs, n1 = parse_segments(numbers.get("att_hps"))
    shp_segs, n2 = parse_segments(numbers.get("att_shps"))
    vg_segs, n3 = parse_segments(numbers.get("att_vgs"))
    notes.extend(n1 + n2 + n3)

    len_att = max(len(hp_segs), len(shp_segs), len(vg_segs)) if (hp_segs or shp_segs or vg_segs) else 0
    # 检查段数是否不一致
    present_lens = []
    if "att_hps" in raw_attack:
        present_lens.append("att_hps %d 段" % len(hp_segs))
    if "att_shps" in raw_attack:
        present_lens.append("att_shps %d 段" % len(shp_segs))
    if "att_vgs" in raw_attack:
        present_lens.append("att_vgs %d 段" % len(vg_segs))
    present_counts = set(n for f, n in (("att_hps", len(hp_segs)), ("att_shps", len(shp_segs)),
                                        ("att_vgs", len(vg_segs))) if f in raw_attack)
    if len(present_counts) > 1:
        notes.append("、".join(present_lens) + "，按段号对齐")

    segments = []
    for i in range(len_att):
        hp_v = hp_segs[i] if i < len(hp_segs) else None
        shp_v = shp_segs[i] if i < len(shp_segs) else None
        vg_v = vg_segs[i] if i < len(vg_segs) else None
        segments.append({"hp": hp_v, "shield": shp_v, "vigour": vg_v})

    # 解析反击段
    sb_hp, n4 = parse_segments(numbers.get("sb_hps"))
    sb_shp, n5 = parse_segments(numbers.get("sb_shps"))
    sb_vg, n6 = parse_segments(numbers.get("sb_vgs"))
    notes.extend(n4 + n5 + n6)

    len_sb = max(len(sb_hp), len(sb_shp), len(sb_vg)) if (sb_hp or sb_shp or sb_vg) else 0
    counter = []
    for i in range(len_sb):
        c_hp = sb_hp[i] if i < len(sb_hp) else None
        c_shp = sb_shp[i] if i < len(sb_shp) else None
        c_vg = sb_vg[i] if i < len(sb_vg) else None
        counter.append({"hp": c_hp, "shield": c_shp, "vigour": c_vg})

    final_hp = numbers.get("ahp")
    final_vigour = numbers.get("avg")

    for n in notes:
        _note(diagnostics, "%s 攻击结算解析：%s" % (path, n))

    return {
        "segments": segments,
        "counter": counter,
        "final_hp": final_hp,
        "final_vigour": final_vigour,
        "raw": raw_attack,
        "path": path,
        "notes": notes,
    }


def _fighter_fields(fighter, fp, diagnostics):
    """`cts[]` 记录 → A1 规范字段（在既有字段之外新增，不删不改既有意义）。

    出处 `FighterInfo.parseServerResponce`：`faceId` 决定战斗头像（客户端不读 groupRaceId）；
    `oRaceId/oFaceId` 缺失时默认当前 raceId/faceId；`shp` 缺失按 0；四个身份标记缺失为 None、
    显式 false 为 False；`uskills` 不预设只有一个。raw 仍保留字段是否实际存在。
    """
    flags, flag_notes = identity_flags(fighter)
    for note in flag_notes:
        _note(diagnostics, "%s：身份标记 %s" % (fp, note))
    race_type_ids, problems = parse_int_list(fighter.get("attr"))
    for problem in problems:
        _note(diagnostics, "%s：attr（属性组）%s" % (fp, problem))
    buff_ids, problems = parse_int_list(fighter.get("bfs"))
    for problem in problems:
        _note(diagnostics, "%s：bfs（初始 buffId）%s" % (fp, problem))
    unique_skill_ids = None
    if "uskills" in fighter:
        unique_skill_ids, problems = parse_int_list(fighter["uskills"])
        for problem in problems:
            _note(diagnostics, "%s：uskills（技能号列表）%s" % (fp, problem))
    race_id = _int_field(fighter, "raceId", fp, diagnostics)
    face_id = _int_field(fighter, "faceId", fp, diagnostics)
    original_race = _int_field(fighter, "oRaceId", fp, diagnostics)
    original_face = _int_field(fighter, "oFaceId", fp, diagnostics)
    shield = fighter.get("shp")
    if shield is None:
        shield_value = 0
    elif isinstance(shield, (int, float)) and not isinstance(shield, bool):
        shield_value = shield
    else:
        shield_value = 0
        _note(diagnostics, "%s：shp（灵盾）的值 %r 不是数值，按客户端默认 0 处理" % (fp, shield))
    return {
        "face_id": face_id,
        "original_race_id": race_id if original_race is None else original_race,
        "original_face_id": face_id if original_face is None else original_face,
        "original_race_present": "oRaceId" in fighter,
        "original_face_present": "oFaceId" in fighter,
        "shield": shield_value,
        "shield_present": "shp" in fighter,
        "identity_flags": flags,
        "identity_flag_names": {"ias": "克隆体（客户端 _bSelfReplication）",
                                "ibs": "开战后登场（客户端 _bSelfReplicationCalledOut）",
                                "ics": "契约/召唤精灵（客户端 _bSummoned）",
                                "is": "召唤物已登场（客户端 _bSummonedCallOut）"},
        "normal_skill_id": _int_field(fighter, "nskill", fp, diagnostics),
        "unique_skill_ids": unique_skill_ids,
        "super_unique_skill_id": _int_field(fighter, "suskill", fp, diagnostics),
        "race_type_ids": race_type_ids,
        "initial_buff_ids": buff_ids,
        "level": _int_field(fighter, "lvl", fp, diagnostics),
        "custom_name": fighter.get("customName"),
        "title": fighter.get("title"),
        "is_chaser": fighter.get("icr"),
    }


def _mapped(raw, path, diagnostics=None, skill_execute=None):
    """按客户端读取路径映射字段，保留原值，不推算伤害或行动规则。

    `skill_execute` 是可选的 SkillExecuteXML 快照（{返回码: {name, effect_id, type}}）：
    传了就解释 ses（保留原码），不传就明确写「缺少小表、只保留原码」，旧调用行为不变。
    """
    fighters, actions = [], []
    initial = _object(raw["or"], path + "/or")
    teams = _array(initial.get("team"), path + "/or/team")
    for ti, team in enumerate(teams):
        tp = "%s/or/team/%d" % (path, ti)
        team = _object(team, tp)
        for pi, player in enumerate(_array(team.get("players"), tp + "/players")):
            pp = "%s/players/%d" % (tp, pi)
            player = _object(player, pp)
            for fi, fighter in enumerate(_array(player.get("cts"), pp + "/cts")):
                fp = "%s/cts/%d" % (pp, fi)
                fighter = _object(fighter, fp)
                mapped = {
                    "path": fp, "team_id": team.get("id"),
                    "player_name": player.get("name"), "fighter_id": fighter.get("id"),
                    "race_id": fighter.get("raceId"), "name": fighter.get("name"),
                    "hp": fighter.get("hp"), "max_hp": fighter.get("maxHp"),
                    "vigour": fighter.get("vigour"),
                    "position": {"x": fighter.get("x"), "y": fighter.get("y")},
                    "raw": fighter}
                mapped.update(_fighter_fields(fighter, fp, diagnostics))
                fighters.append(mapped)
    for ui, unit in enumerate(_array(raw["fr"], path + "/fr")):
        up = "%s/fr/%d" % (path, ui)
        unit = _object(unit, up)
        for ri, action in enumerate(_array(unit.get("rl"), up + "/rl")):
            ap = "%s/rl/%d" % (up, ri)
            action = _object(action, ap)
            targets = []
            source_numbers = _object(action.get("cn", {}), ap + "/cn")
            source_subject = _subject("来源", "cn", action.get("cti"), action.get("cci"))
            source_buffer_effects = _buffer_effects_diagnostics(source_numbers, ap + "/cn", diagnostics, source_subject)
            source_attack = _attack_diagnostics(source_numbers, ap + "/cn", diagnostics)
            changes = _changes(source_numbers, ap + "/cn", diagnostics, source_subject)
            for field, kind in [("trl", "fighter"), ("prl", "representer")]:
                for index, target in enumerate(_array(action.get(field, []), ap + "/" + field)):
                    target_path = "%s/%s/%d" % (ap, field, index)
                    target = _object(target, target_path)
                    numbers = _object(target.get("tn", {}), target_path + "/tn")
                    target_subject = _subject("目标", "tn", target.get("tti"), target.get("tci"), player_id=target.get("tpi"))
                    changes.extend(_changes(numbers, target_path + "/tn", diagnostics, target_subject))
                    target_buffer_effects = _buffer_effects_diagnostics(numbers, target_path + "/tn", diagnostics, target_subject)
                    target_attack = _attack_diagnostics(numbers, target_path + "/tn", diagnostics)
                    if "isse" not in target:
                        _note(diagnostics, "%s：目标记录缺少 isse（是否真正受击），记为未观察"
                              % target_path)
                    if "tci" not in target:
                        _note(diagnostics, "%s：目标记录缺少 tci（客户端按 int.MAX_VALUE 处理）"
                              % target_path)
                    targets.append({
                        "path": target_path, "kind": kind,
                        "team_id": target.get("tti"), "player_name": target.get("tpn"),
                        "fighter_id": target.get("tci"), "player_id": target.get("tpi"),
                        "hit": target.get("ishit"),
                        "critical": target.get("iscr"), "block": target.get("isbl"),
                        "immunity": target.get("isIm"), "counter": target.get("issb"),
                        # isse 是「是否真正受击」（SkillResultKeys.EFFECT），与 ishit/免疫是不同维度
                        "effect": target.get("isse"),
                        "display_buffs": _display_buff_diagnostics(numbers, target_path + "/tn",
                                                                   diagnostics, target_subject),
                        "buffer_effects": target_buffer_effects,
                        "attack": target_attack,
                        "reported_hp": numbers.get("ahp"),
                        "reported_vigour": numbers.get("avg"), "raw": target})
            kind = ("representer_event" if action.get("orrt") == 2 else
                    "skill" if action.get("orrt", 1) == 1 else "unclassified")
            for key in ("seqa", "seqb"):
                if key in action:
                    _array(action[key], "%s/%s" % (ap, key))
            execute_code = action.get("ses")
            if "ses" in action and (isinstance(execute_code, bool)
                                    or not isinstance(execute_code, (int, str))):
                _note(diagnostics, "%s：ses（技能执行返回码）的值 %r 无法保留为整数或字符串"
                      % (ap, execute_code))
            # `fbs`：官方默认 _bIsFromNormalQueue=false，只有 hasOwnProperty("fbs") 才覆盖
            # （I:battle/data/RoundResult.as:44,120-123）→ **缺省（不写）= 额外出手**。
            # 这里把「有没有写」也记下来（fbs_present）供诊断核对；判定仍只看 fbs is True。
            fbs_present = ("fbs" in action) if kind == "skill" else None
            fbs_value = action.get("fbs")
            if kind == "skill" and fbs_present and not isinstance(fbs_value, bool):
                # 只记诊断不改判定。官方把这个值赋给 Boolean（`_bIsFromNormalQueue = param1.fbs`），
                # AS3 转换规则：0 / NaN / null / 空串为 false，非 0 数字与非空串为 true。
                # 因此 0/null/空串 两边都是「额外出手」，而非 0 数字与非空串官方当常规队列、
                # 本实现（`is True`）当额外出手——口径可能相反，只记录。
                _note(diagnostics, "%s/fbs（是否常规队列开启）的值 %r 不是布尔：本实现按「额外出手」处理；"
                                   "官方是赋给 Boolean（AS3：0/NaN/null/空串为 false，非 0 数字与非空串为 true），"
                                   "所以非 0 数字与非空串在官方那边算常规队列、与本实现相反，只记录不改判定"
                      % (ap, fbs_value))
            actions.append({
                "index": len(actions) + 1, "path": ap,
                "kind": kind,
                "from_normal_queue": (action.get("fbs") is True) if kind == "skill" else None,
                "fbs_present": fbs_present,
                "fbs_raw": fbs_value if kind == "skill" else None,
                "queue_after": None,
                "execute_buffer_id": action.get("epbi"),
                "execute_pet_dragon_ids": action.get("eps"),
                "source": {"team_id": action.get("cti"),
                           "player_name": action.get("cpn"), "fighter_id": action.get("cci"),
                           "reported_hp": source_numbers.get("ahp"),
                           "reported_vigour": source_numbers.get("avg"),
                           "buffer_effects": source_buffer_effects,
                           "attack": source_attack},
                "skill_id": action.get("si"), "execute_code": action.get("ses"),
                # ses 的解释（SkillExecuteXML）；原码仍保留在 execute_code 与 raw 里
                "skill_execute": _explain_ses(action, skill_execute),
                "display_buffs": _display_buff_diagnostics(source_numbers, ap + "/cn", diagnostics,
                                                           source_subject),
                "reported_round_number": action.get("csn"),
                # fr[] 层没有回合号：rl[].pr 才是玩家回合号（fr[] 层的 pr 是位移结果对象）。
                # 这里显式区分命名与路径：round_number_path 指向 rl[] 层，player_round_source 记来源。
                "reported_player_round_number": action.get("pr"),
                "player_round_source": "%s/pr（rl[] 层，每方累计回合序号）" % ap,
                "targets": targets, "changes": changes, "raw": action})
    return fighters, actions


def _unknown_report_units(fighters, actions):
    """战报里出现、但开场快照 `cts[]` 未登记的单位（B9：cts 外单位）。

    客户端把 `trl[].tci` 当目标单位 id；如果它不在 `cts[]` 里，说明这个单位是开战后才出现的
    （召唤物、形态载体等），或者协议只给了 id、没有给任何元数据。**这里只做登记与归类**：
    不从其它单位借 raceId / 面板，也不把它当作输入单位；没有证据的字段一律留空。

    11-25-13-22 的 `1:2266` 与 new-10-13-jlsy-1 的 `1:3383` 两个真实样本的共同特征：
    报告生命恒为 0、无出手/受击，且只出现在「玩家层有变化」的记录里（通灵之魂条 220486
    的整块结算记录）。归因因此写成「形态/载体（推断）」并保留全部记录号，供后续取证。
    """
    known = set()
    for fighter in fighters:
        team_id, fighter_id = fighter.get("team_id"), fighter.get("fighter_id")
        if team_id is not None and fighter_id is not None:
            known.add((team_id, fighter_id))
    found = {}
    for action in actions:
        targets = action.get("targets") or []
        has_representer = any(target.get("kind") == "representer" for target in targets)
        representer_buff_ids = []
        for target in targets:
            if target.get("kind") != "representer":
                continue
            for entry in ((target.get("raw") or {}).get("tn") or {}).get("rl") or []:
                if isinstance(entry, dict) and entry.get("pbid") is not None:
                    if entry["pbid"] not in representer_buff_ids:
                        representer_buff_ids.append(entry["pbid"])
        for target in targets:
            if target.get("kind") != "fighter":
                continue
            team_id, fighter_id = target.get("team_id"), target.get("fighter_id")
            if team_id is None or fighter_id is None or (team_id, fighter_id) in known:
                continue
            entry = found.setdefault((team_id, fighter_id), {
                "uid": "%s:%s" % (team_id, fighter_id), "team_id": team_id,
                "fighter_id": fighter_id, "records": [], "kinds": [],
                "execute_buffer_ids": [], "representer_buff_ids": [], "hp_samples": []})
            record = action.get("index")
            if record is not None and record not in entry["records"]:
                entry["records"].append(record)
            kind = action.get("kind")
            if kind and kind not in entry["kinds"]:
                entry["kinds"].append(kind)
            buffer_id = action.get("execute_buffer_id")
            if buffer_id is not None and buffer_id not in entry["execute_buffer_ids"]:
                entry["execute_buffer_ids"].append(buffer_id)
            for buffer_id in representer_buff_ids:
                if buffer_id not in entry["representer_buff_ids"]:
                    entry["representer_buff_ids"].append(buffer_id)
            if target.get("reported_hp") is not None:
                entry["hp_samples"].append(target["reported_hp"])
    out = []
    for entry in sorted(found.values(), key=lambda item: (item["team_id"], item["fighter_id"])):
        entry["records"].sort()
        entry["representer_buff_ids"].sort()
        entry["count"] = len(entry["records"])
        entry["first_record"] = entry["records"][0] if entry["records"] else None
        entry["last_record"] = entry["records"][-1] if entry["records"] else None
        entry["hp_always_zero"] = bool(entry["hp_samples"]) and all(
            value == 0 for value in entry["hp_samples"])
        entry["suspected_kind"] = _suspected_unknown_unit_kind(entry)
        out.append(entry)
    return out


def _suspected_unknown_unit_kind(entry):
    """cts 外单位的**保守归类**：只写证据支撑的那部分，不猜 raceId 与面板。

    - 报告生命恒为 0 且只出现在玩家层有变化的记录里 → 「形态/载体」；
    - 报告生命恒为 0 → 「开战后登场、无独立生命」；
    - 其它 → 「未知」，并保留记录号。
    """
    if not entry.get("hp_always_zero"):
        return "未知（战报未提供元数据）"
    if entry.get("representer_buff_ids"):
        return "通灵师形态/载体（推断：报告生命恒 0，仅出现在玩家层资源条记录）"
    return "开战后登场的形态/载体（推断：报告生命恒 0，无独立生命）"

def _assign_queues(fighters, actions):
    """确定 seqa/seqb（左/右常规行动队列）对应的队伍，并写入 queue_after。

    只用只属于一个队伍的单位 id 作证据；一方全程为空且共两个队伍时由另一方推断。
    无法确定或矛盾时 team_id 留空，返回一条说明；没有任何队列字段时返回 None。
    """
    teams_of = {}
    for f in fighters:
        teams_of.setdefault(f["fighter_id"], set()).add(f["team_id"])
    team_ids = []
    for f in fighters:
        if f["team_id"] not in team_ids:
            team_ids.append(f["team_id"])
    seen = {"seqa": set(), "seqb": set()}
    present = False
    for a in actions:
        raw = a["raw"]
        if a["kind"] != "skill" or ("seqa" not in raw and "seqb" not in raw):
            continue
        present = True
        for key in seen:
            for fid in raw.get(key) or []:
                teams = teams_of.get(fid)
                if teams is not None and len(teams) == 1:
                    seen[key] |= teams
    if not present:
        return None

    def infer(own, other):
        if len(own) == 1:
            return next(iter(own))
        if not own and len(other) == 1 and len(team_ids) == 2:
            return [t for t in team_ids if t not in other][0]
        return None

    left, right = infer(seen["seqa"], seen["seqb"]), infer(seen["seqb"], seen["seqa"])
    note = None
    if left is None or right is None or left == right:
        left = right = None
        note = "行动队列（seqa/seqb）与队伍的对应无法确定，queue_after 的 team_id 留空"
    for a in actions:
        raw = a["raw"]
        if a["kind"] != "skill" or ("seqa" not in raw and "seqb" not in raw):
            continue
        a["queue_after"] = [{"side": "left", "team_id": left, "fighter_ids": list(raw.get("seqa") or [])},
                            {"side": "right", "team_id": right, "fighter_ids": list(raw.get("seqb") or [])}]
    return note


def _team_speeds(raw):
    """玩家层 sp（界面「全员速度」），每个玩家一项；读不到时 sp 为 None。"""
    out = []
    for team in raw["or"].get("team") or []:
        for player in team.get("players") or []:
            sp = player.get("sp")
            ok = isinstance(sp, (int, float)) and not isinstance(sp, bool)
            out.append({"team_id": team.get("id"), "sp": sp if ok else None})
    return out


def _team_number_observations(raw, diagnostics):
    """队伍号与「交换边」的观察记录。

    客户端 `exchangedTeamId` 会把 team.id / cti / tti 整体取反，但那只是为了「把自己摆在左边」的
    显示处理；原始战报的编号自洽。这里只把两套口径并列记录，本模块一律不改原始值（规格第 7 条、E）。
    """
    teams = []
    for team in ((raw.get("or") or {}).get("team") or []):
        if not isinstance(team, dict):
            continue
        players = team.get("players") or []
        first = players[0].get("name") if players and isinstance(players[0], dict) else None
        teams.append({"team_id": team.get("id"), "first_player_name": first})
    used = set()
    for action in _safe_actions(raw):
        source = action.get("source") or {}
        # 映射前的原始记录：出手方是 cti，受击目标是 tti
        if isinstance(source, dict) and source.get("team_id") is not None:
            used.add(source["team_id"])
        raw_source = action.get("raw") if isinstance(action.get("raw"), dict) else action
        if isinstance(raw_source, dict) and raw_source.get("cti") is not None:
            used.add(raw_source["cti"])
        for target in action.get("targets") or []:
            if isinstance(target, dict) and target.get("team_id") is not None:
                used.add(target["team_id"])
        for entry in (action.get("trl") or []) + (action.get("prl") or []):
            if isinstance(entry, dict) and entry.get("tti") is not None:
                used.add(entry["tti"])
    known = {t["team_id"] for t in teams}
    unknown = sorted((v for v in used if v not in known), key=lambda v: str(v))
    if unknown:
        _note(diagnostics, "记录里出现战报队伍列表之外的队伍号：%s" % "、".join(map(str, unknown)))
    return {"teams": teams, "team_ids_used": sorted(used, key=lambda v: str(v)),
            "flip": "客户端显示时按 exchangedTeamId 取反；原始 team/cti/tti 不翻转（已按规格核对）"}


def _safe_actions(raw):
    out = []
    for unit in raw.get("fr") or []:
        if isinstance(unit, dict):
            out.extend(a for a in unit.get("rl") or [] if isinstance(a, dict))
    return out


_IDENTITY_FIELDS = ("race_id", "face_id", "normal_skill_id", "effective_super_skill_id",
                    "race_type_ids")


def _identity_state(source, path, race_id=None, face_id=None, normal_skill_id=None,
                    super_skill_id=None, race_type_ids=None):
    return {"race_id": race_id, "face_id": face_id, "normal_skill_id": normal_skill_id,
            "effective_super_skill_id": super_skill_id, "race_type_ids": list(race_type_ids or []),
            "source": source, "path": path}


def _identity_observations(fighters, actions, diagnostics=None):
    """t=1/t=6 的身份台账：同 UID 的 before/after、角色（来源/目标）、时机与可定位的 path/record。

    只做观察记录：不用它推断服务端规则、不判定「变身成功」，也不参与任何一致率（规格第 3 节第 6 条）。
    未知单位、缺队伍号/单位号、无法确认时机的记录仍然登记，并带 record 与 path 供定位。
    """
    states, events, counts = {}, [], {}
    for fighter in fighters:
        uid = _uid_text(fighter.get("team_id"), fighter.get("fighter_id"))
        if uid is None:
            continue
        states[uid] = _identity_state("初始单位（or.team[].players[].cts[]）", fighter.get("path"),
                                      race_id=fighter.get("race_id"), face_id=fighter.get("face_id"),
                                      normal_skill_id=fighter.get("normal_skill_id"),
                                      super_skill_id=fighter.get("super_unique_skill_id"),
                                      race_type_ids=fighter.get("race_type_ids"))
    for action in actions:
        event_start = len(events)
        payload_order = {change.get("path"): index
                         for index, change in enumerate(action.get("changes") or [])}
        # cn/tn 的载荷排列不代表发生时机：先处理技能前，再处理技能后；
        # 未确认时机最后只登记观察，不改变台账。相同时机保留原始顺序。
        ordered_changes = sorted(action.get("changes") or [],
                                 key=lambda c: {1: 0, 2: 1}.get(
                                     (c.get("normalized") or {}).get("timing"), 2))
        for change in ordered_changes:
            raw = change.get("raw") or {}
            if raw.get("t") not in IDENTITY_CHANGE_TYPES:
                continue
            normalized = change.get("normalized") or {}
            subject = dict(change.get("subject") or {})
            uid = subject.get("uid")
            counts[change.get("kind")] = counts.get(change.get("kind"), 0) + 1
            entry = {"record": action.get("index"), "path": change.get("path"), "unit": uid,
                     "role": subject.get("role"), "role_field": subject.get("role_field"),
                     "team_id": subject.get("team_id"), "fighter_id": subject.get("fighter_id"),
                     "type": raw.get("t"), "kind": change.get("kind"),
                     "timing": normalized.get("timing"),
                     "timing_name": normalized.get("timing_name"),
                     "timing_confirmed": normalized.get("timing") is not None,
                     "race_id": normalized.get("race_id"), "face_id": normalized.get("face_id"),
                     "normal_skill_id": normalized.get("normal_skill_id"),
                     "effective_super_skill_id": normalized.get("effective_super_skill_id"),
                     "race_type_ids": normalized.get("race_type_ids"),
                     "payload": normalized,
                     "prediction_supported": False,
                     "note": "战报观察：协议记录的身份变化，不驱动模拟器，不计入任何一致率"}
            if uid is None:
                entry["before"] = None
                entry["after"] = None
                entry["unit_note"] = "记录里没有可用的队伍号/单位号，无法定位单位（按 record 与 path 定位原始记录）"
                _note(diagnostics, "第 %s 条记录 %s：身份变化记录%r 缺少可用的队伍号/单位号，"
                                   "无法定位单位（只保留原值与 path）"
                      % (action.get("index"), change.get("path"), change.get("kind")))
                events.append(entry)
                continue
            state = states.setdefault(uid, {"source": "记录里首次出现的单位", "path": change.get("path")})
            entry["before"] = dict(state)
            if normalized.get("timing") is not None:
                if raw.get("t") == 1:
                    state.setdefault("trans_from_race_id", state.get("race_id"))
                    for field in ("race_id", "face_id", "normal_skill_id", "effective_super_skill_id"):
                        if normalized.get(field) is not None:
                            state[field] = normalized[field]
                if "ca" in raw:
                    state["race_type_ids"] = list(normalized.get("race_type_ids") or [])
            entry["after"] = dict(state)
            if normalized.get("timing") is None:
                entry["timing_note"] = "o 缺失或未知：时机按未确认处理，不默认成技能前（台账不更新）"
            events.append(entry)
        # 对外仍按原载荷排列供 path 定位，before/after 已按实际时机计算。
        events[event_start:] = sorted(events[event_start:],
                                      key=lambda e: payload_order.get(e.get("path"), 0))
    return {"events": events, "counts": counts, "states": states,
            "prediction_supported": False,
            "note": "战报观察（同 UID 的 before/after 台账）：不驱动引擎、不计入任何一致率"}


def inspect_messages(messages, skill_execute=None):
    """检查消息中的战报，不导出与战斗无关的账号或活动字段。

    `skill_execute` 是可选的 SkillExecuteXML 快照（{返回码: {name, effect_id, type}}）：
    传了就把 ses 解释写进每条出手记录，并把小表快照与来源写进结果（顶层 `skill_execute_table`
    与 `skill_execute_source`，每份战报也各带一份），让重放无需联网也能解释；不传时一切照旧。
    """
    source_note = _skill_execute_source(skill_execute)
    table = skill_execute if isinstance(skill_execute, dict) else None
    battles, warnings = [], []
    for message_index, message in enumerate(messages):
        command = message.get("_cmd") if isinstance(message, dict) else None
        for path, raw in _walk(message):
            if "or" not in raw or "fr" not in raw:
                warnings.append("消息 %d 的 %s 没有完整的 or/fr，保留为诊断，不当作完整战报" %
                                (message_index, path))
                continue
            diagnostics = []
            battle = {"message_index": message_index, "command": command, "path": path,
                      "battle_id": raw.get("bi"), "version": raw.get("ver"),
                      "reported_winner": raw.get("win"), "raw": raw,
                      "fighters": [], "actions": [], "action_counts": {}, "simulation_ready": False,
                      "unknown_report_units": [],
                      "team_speeds": [], "diagnostics": diagnostics,
                      "skill_execute_table": table, "skill_execute_source": source_note,
                      "judgment_dimensions": dict(JUDGMENT_DIMENSIONS),
                      "limitations": ["尚未验证真实战斗的完整语义",
                                      "尚未补齐双方面板、按场景的上阵规则及契约关系"]}
            if type(raw.get("ver")) is not int or raw["ver"] != 1:
                battle["protocol_status"] = "unsupported_version"
                warnings.append("消息 %d 的 %s 使用未支持的战报版本 %r，仅保留原始战报" %
                                (message_index, path, raw.get("ver")))
            else:
                try:
                    battle["fighters"], battle["actions"] = _mapped(raw, path, diagnostics, table)
                    battle["team_speeds"] = _team_speeds(raw)
                    battle["team_numbers"] = _team_number_observations(raw, diagnostics)
                    battle["identity_observations"] = _identity_observations(
                        battle["fighters"], battle["actions"], diagnostics)
                    note = _assign_queues(battle["fighters"], battle["actions"])
                    if note:
                        battle["limitations"].append(note)
                    battle["action_counts"] = dict(Counter(a["kind"] for a in battle["actions"]))
                    # B9：cts 外单位（战报 trl 里出现、开场快照没登记）。只登记与归类，不补 raceId/面板。
                    battle["unknown_report_units"] = _unknown_report_units(
                        battle["fighters"], battle["actions"])
                    for entry in battle["unknown_report_units"]:
                        _note(diagnostics,
                              "cts 未登记的单位 %s 出现在记录 %s（%s；报告生命恒为 0=%s）"
                              % (entry["uid"], entry["records"], entry["suspected_kind"],
                                 entry["hp_always_zero"]))
                    if battle["unknown_report_units"]:
                        battle["limitations"].append(
                            "战报有 %d 个 cts 外单位：只登记 id 与记录号，不推断 raceId/面板"
                            % len(battle["unknown_report_units"]))
                    battle["protocol_status"] = "client_mapped_unverified"
                except ValueError as e:
                    battle["protocol_status"] = "invalid_structure"
                    if str(e) not in warnings:
                        warnings.append(str(e))
            # diagnostics 必须能关联到原始 path／record：这里是战报级诊断，统一带 path 前缀
            for note in diagnostics:
                problem = "%s：%s" % (path, note)
                if problem not in warnings:
                    warnings.append(problem)
            battles.append(battle)
    return {"status": "found" if battles else "not_found", "battles": battles,
            "warnings": warnings, "skill_execute_table": table,
            "skill_execute_source": source_note,
            "judgment_dimensions": dict(JUDGMENT_DIMENSIONS)}


def inspect_streams(streams, skill_execute=None):
    """检查下行流完整性；缺帧/解码失败时仍保存已发现结果供诊断。

    `skill_execute` 与 `inspect_messages` 同义（可选的小表快照），不传时只保留原码。
    """
    result = {"status": "not_found", "battles": [], "warnings": [],
              "commands": {}, "ignored_flags": {}, "capture_complete": True,
              "skill_execute_table": skill_execute if isinstance(skill_execute, dict) else None,
              "skill_execute_source": _skill_execute_source(skill_execute),
              "judgment_dimensions": dict(JUDGMENT_DIMENSIONS)}
    commands, ignored = Counter(), Counter()
    for stream_index, stream in enumerate(streams):
        if stream.gaps:
            result["capture_complete"] = False
            result["warnings"].append("下行流 %d 有 %d 处 TCP 缺口，抓包不完整" %
                                      (stream_index, len(stream.gaps)))
        end = 0
        if stream.data[:1] == b"<":
            policy_end = stream.data.find(b"\x00")
            if policy_end >= 0:
                end = policy_end + 1
        for offset, flag, body in iter_frames(stream.data):
            end = offset + 5 + len(body)
            if flag != 1:
                ignored[str(flag)] += 1
                continue
            try:
                message, consumed = decode(body)
                if consumed != len(body):
                    raise Amf3Error("AMF3 对象后存在未解释的字节")
            except (Amf3Error, RecursionError) as e:
                result["capture_complete"] = False
                result["warnings"].append("下行流 %d 偏移 %d 解码失败：%s" %
                                          (stream_index, offset, e))
                continue
            if isinstance(message, dict) and isinstance(message.get("_cmd"), str):
                commands[message["_cmd"]] += 1
            part = inspect_messages([message], skill_execute)
            result["warnings"].extend(part["warnings"])
            for battle in part["battles"]:
                battle.update({"stream_index": stream_index, "frame_offset": offset})
                result["battles"].append(battle)
        if end != len(stream.data):
            result["capture_complete"] = False
            result["warnings"].append("下行流 %d 偏移 %d 后有 %d 字节未能切帧，可能截断或从半帧开始" %
                                      (stream_index, end, len(stream.data) - end))
    result["commands"] = dict(commands)
    result["ignored_flags"] = dict(ignored)
    if ignored:
        result["warnings"].append("其它帧标志尚未解析；没有发现战报不等于流量中绝无战斗信息")
    result["status"] = ("incomplete_capture" if not result["capture_complete"] else
                        "found" if result["battles"] else "not_found")
    return result


def inspect_pcap(data, port=8000, skill_execute=None):
    """同时检查 pcapng 外层块与游戏消息，防止丢掉文件尾后假报完整。

    `skill_execute` 是可选的 SkillExecuteXML 快照，透传给 `inspect_streams`（旧调用不传即可）。
    """
    if len(data) < 12 or struct.unpack_from("<I", data, 0)[0] != SHB:
        raise PcapError("不是 pcapng 文件（文件头不对）")
    if struct.unpack_from("<I", data, 8)[0] != BYTE_ORDER_MAGIC:
        raise PcapError("只支持小端字节序的 pcapng 文件")
    offset = 0
    warnings = []
    while offset + 12 <= len(data):
        block_type, length = struct.unpack_from("<II", data, offset)
        if length < 12 or length % 4 or offset + length > len(data):
            break
        if struct.unpack_from("<I", data, offset + length - 4)[0] != length:
            break
        if (block_type == SHB and length < 28 or
                block_type == 1 and length < 20 or
                block_type == 6 and length < 32):
            break
        if block_type == 6:
            captured, original = struct.unpack_from("<II", data, offset + 20)
            padded = (captured + 3) // 4 * 4
            if padded + 32 > length or captured > original:
                break
            if captured < original:
                warnings.append("pcapng 偏移 %d 的网络包被截短（采到 %d / 原始 %d 字节）" %
                                (offset, captured, original))
        offset += length
    # 只交给旧解析器读取已通过结构检查的前缀，损坏的后续块不抹掉先前结果。
    streams = server_streams(data[:offset], port=port) if offset else []
    result = inspect_streams(streams, skill_execute)
    result["stream_count"] = len(streams)
    if offset != len(data):
        warnings.append("pcapng 在偏移 %d 处有不完整或损坏的块，不能视为完整战斗" % offset)
    if warnings:
        result["warnings"].extend(warnings)
        result["capture_complete"] = False
        result["status"] = "incomplete_capture"
    if not streams:
        result["warnings"].append("没有找到端口 %d 的下行流，请确认实际连接端口" % port)
    return result
