"""发现并检查服务器战报；字段映射不代表独立战斗模拟已验证。"""
from collections import Counter
import struct

from aoqi_client.amf3 import Amf3Error, decode
from aoqi_client.gamemsg import iter_frames
from aoqi_client.pcap import BYTE_ORDER_MAGIC, PcapError, SHB, server_streams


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


def _changes(numbers, path):
    """按官方 SkillNumUnitType 常量标注变化类型，其余字段保留原值。"""
    names = {1: "transform", 2: "value_update", 3: "summon", 4: "buff_state_change",
             5: "self_replication", 6: "transform_attr", 100: "buff_adding", 101: "buff_layers_change"}
    changes = []
    for index, value in enumerate(_array(numbers.get("rl", []), path + "/rl")):
        cp = "%s/rl/%d" % (path, index)
        value = _object(value, cp)
        if type(value.get("t")) is not int:
            raise ValueError("%s/t 应为整数变化类型" % cp)
        changes.append({"path": cp, "kind": names.get(value.get("t"), "unknown"), "raw": value})
    return changes


def _mapped(raw, path):
    """按客户端读取路径映射字段，保留原值，不推算伤害或行动规则。"""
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
                fighters.append({
                    "path": fp, "team_id": team.get("id"),
                    "player_name": player.get("name"), "fighter_id": fighter.get("id"),
                    "race_id": fighter.get("raceId"), "name": fighter.get("name"),
                    "hp": fighter.get("hp"), "max_hp": fighter.get("maxHp"),
                    "vigour": fighter.get("vigour"),
                    "position": {"x": fighter.get("x"), "y": fighter.get("y")},
                    "raw": fighter})
    for ui, unit in enumerate(_array(raw["fr"], path + "/fr")):
        up = "%s/fr/%d" % (path, ui)
        unit = _object(unit, up)
        for ri, action in enumerate(_array(unit.get("rl"), up + "/rl")):
            ap = "%s/rl/%d" % (up, ri)
            action = _object(action, ap)
            targets = []
            source_numbers = _object(action.get("cn", {}), ap + "/cn")
            changes = _changes(source_numbers, ap + "/cn")
            for field, kind in [("trl", "fighter"), ("prl", "representer")]:
                for index, target in enumerate(_array(action.get(field, []), ap + "/" + field)):
                    target_path = "%s/%s/%d" % (ap, field, index)
                    target = _object(target, target_path)
                    numbers = _object(target.get("tn", {}), target_path + "/tn")
                    changes.extend(_changes(numbers, target_path + "/tn"))
                    targets.append({
                        "path": target_path, "kind": kind,
                        "team_id": target.get("tti"), "player_name": target.get("tpn"),
                        "fighter_id": target.get("tci"), "hit": target.get("ishit"),
                        "critical": target.get("iscr"), "block": target.get("isbl"),
                        "immunity": target.get("isIm"), "counter": target.get("issb"),
                        "reported_hp": numbers.get("ahp"),
                        "reported_vigour": numbers.get("avg"), "raw": target})
            kind = ("representer_event" if action.get("orrt") == 2 else
                    "skill" if action.get("orrt", 1) == 1 else "unclassified")
            for key in ("seqa", "seqb"):
                if key in action:
                    _array(action[key], "%s/%s" % (ap, key))
            actions.append({
                "index": len(actions) + 1, "path": ap,
                "kind": kind,
                "from_normal_queue": (action.get("fbs") is True) if kind == "skill" else None,
                "queue_after": None,
                "execute_buffer_id": action.get("epbi"),
                "execute_pet_dragon_ids": action.get("eps"),
                "source": {"team_id": action.get("cti"),
                           "player_name": action.get("cpn"), "fighter_id": action.get("cci"),
                           "reported_hp": source_numbers.get("ahp"),
                           "reported_vigour": source_numbers.get("avg")},
                "skill_id": action.get("si"), "execute_code": action.get("ses"),
                "reported_round_number": action.get("csn"),
                "reported_player_round_number": action.get("pr"),
                "targets": targets, "changes": changes, "raw": action})
    return fighters, actions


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


def inspect_messages(messages):
    """检查消息中的战报，不导出与战斗无关的账号或活动字段。"""
    battles, warnings = [], []
    for message_index, message in enumerate(messages):
        command = message.get("_cmd") if isinstance(message, dict) else None
        for path, raw in _walk(message):
            if "or" not in raw or "fr" not in raw:
                warnings.append("消息 %d 的 %s 没有完整的 or/fr，保留为诊断，不当作完整战报" %
                                (message_index, path))
                continue
            battle = {"message_index": message_index, "command": command, "path": path,
                      "battle_id": raw.get("bi"), "version": raw.get("ver"),
                      "reported_winner": raw.get("win"), "raw": raw,
                      "fighters": [], "actions": [], "action_counts": {}, "simulation_ready": False,
                      "team_speeds": [],
                      "limitations": ["尚未验证真实战斗的完整语义",
                                      "尚未补齐双方面板、按场景的上阵规则及契约关系"]}
            if type(raw.get("ver")) is not int or raw["ver"] != 1:
                battle["protocol_status"] = "unsupported_version"
                warnings.append("消息 %d 的 %s 使用未支持的战报版本 %r，仅保留原始战报" %
                                (message_index, path, raw.get("ver")))
            else:
                try:
                    battle["fighters"], battle["actions"] = _mapped(raw, path)
                    battle["team_speeds"] = _team_speeds(raw)
                    note = _assign_queues(battle["fighters"], battle["actions"])
                    if note:
                        battle["limitations"].append(note)
                    battle["action_counts"] = dict(Counter(a["kind"] for a in battle["actions"]))
                    battle["protocol_status"] = "client_mapped_unverified"
                except ValueError as e:
                    battle["protocol_status"] = "invalid_structure"
                    warnings.append(str(e))
            battles.append(battle)
    return {"status": "found" if battles else "not_found", "battles": battles,
            "warnings": warnings}


def inspect_streams(streams):
    """检查下行流完整性；缺帧/解码失败时仍保存已发现结果供诊断。"""
    result = {"status": "not_found", "battles": [], "warnings": [],
              "commands": {}, "ignored_flags": {}, "capture_complete": True}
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
            part = inspect_messages([message])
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


def inspect_pcap(data, port=8000):
    """同时检查 pcapng 外层块与游戏消息，防止丢掉文件尾后假报完整。"""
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
    result = inspect_streams(streams)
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
