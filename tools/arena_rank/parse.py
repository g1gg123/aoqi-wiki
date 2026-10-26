# -*- coding: utf-8 -*-
"""从 pcapng 下行明文消息里提取竞技场/排位赛排行榜与守阵数据。

背景（2026-10-17 调研）：
- 上行加密、下行明文 AMF3，所以只能「UI 点击触发请求 + 被动抓下行」；
- 竞技场（经典/传奇）守阵数据在 16_24_F 的响应里（p.cf 阵型 + p.cl 7 只精灵养成记录）；
- 排位赛守阵数据在 16_6_2 的响应里；排行榜分别是 16_24_O / 16_6_10；
- 排行榜响应结构已从客户端反汇编解出（2026-10-17）：
  16_24_O 的 p.z = {ext10, ext11_50, ext51_100}，每条是 '|' 分隔的 10 字段字符串；
  16_6_10 的 p.rl = [{n,name,sc,wr,s,isk}...]，条目本身不带名次，按分页顺序累计。
- 另外保留「按形状」兜底：未知/改版后的结构按「含 cf/cl 的是守阵；列表项带名次+名字的是排行榜」识别。

用法（在 worktree 根目录）：
    python tools/arena_rank/parse.py --pcap capture/roster-2026xxxx.pcapng --out tmp/rank-data.json
    python tools/arena_rank/parse.py --pcap ... --raw-dir tmp/raw-messages   # 额外导出每条消息
"""
import argparse
import json
import os
import sys

try:
    from aoqi_client.gamemsg import decode_messages
    from aoqi_client.pcap import PcapError, server_streams
except ImportError:  # 从 tools/arena_rank 目录直接运行时
    ROOT = os.path.abspath(os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", ".."))
    sys.path.insert(0, ROOT)
    from aoqi_client.gamemsg import decode_messages
    from aoqi_client.pcap import PcapError, server_streams

# 已知命令（2026-10-17 从客户端静态常量表提取）：
#   竞技场 v3：16_24_A 主信息、16_24_L 战区前5、16_24_O 战区排行、16_24_F 查看守阵
#   排位赛：16_6_0 主信息、16_6_10 传说榜、16_6_2 查看守阵、16_6_11 匹配成功
ARENA_PREFIX = "16_24"
ARENA_RANK_CMDS = ("16_24_L", "16_24_O")
ARENA_DEFEND_CMD = "16_24_F"
QC_PREFIX = "16_6"
QC_RANK_CMDS = ("16_6_10",)
QC_DEFEND_CMD = "16_6_2"
QC_MATCH_CMD = "16_6_11"

RANK_KEYS = ("rank", "r", "order", "pm", "mcRank")
NAME_KEYS = ("username", "n", "name", "nickName", "nn", "userName")
SCORE_KEYS = ("score", "s", "sc", "zdl", "power", "wr")
UID_KEYS = ("uid", "id", "ddi")


def as_int(value):
    """AMF3 的数字可能解成 float，尽量转 int；转不了返回 None。"""
    if isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return None


def walk(value, path=()):
    """深度优先遍历 dict/list，产出 (路径, 值)。"""
    yield path, value
    if isinstance(value, dict):
        for key, item in value.items():
            for child in walk(item, path + (key,)):
                yield child
    elif isinstance(value, list):
        for index, item in enumerate(value):
            for child in walk(item, path + (index,)):
                yield child


def _entry_like(item):
    """看起来像「排行榜一条记录」：有名字字段，且有名次/积分字段。"""
    if not isinstance(item, dict):
        return False
    has_name = any(isinstance(item.get(key), str) and item.get(key) for key in NAME_KEYS)
    has_rank = any(as_int(item.get(key)) is not None for key in RANK_KEYS)
    has_score = any(as_int(item.get(key)) is not None for key in SCORE_KEYS)
    return has_name and (has_rank or has_score)


def normalize_rank_entry(item):
    """排行榜条目 → 统一字段（其余原始字段放 raw）。"""
    entry = {
        "rank": None,
        "username": None,
        "nick_name": None,
        "uid": None,
        "score": None,
        "raw": item,
    }
    for key in RANK_KEYS:
        value = as_int(item.get(key))
        if value is not None and entry["rank"] is None:
            entry["rank"] = value
    for key in NAME_KEYS:
        value = item.get(key)
        if isinstance(value, str) and value and entry["username"] is None:
            entry["username"] = value
            break
    for key in ("nickName", "nn", "name"):
        value = item.get(key)
        if isinstance(value, str) and value and entry["nick_name"] is None:
            entry["nick_name"] = value
    for key in UID_KEYS:
        value = as_int(item.get(key))
        if value is not None and value > 0 and entry["uid"] is None:
            entry["uid"] = value
    for key in SCORE_KEYS:
        value = as_int(item.get(key))
        if value is not None and entry["score"] is None:
            entry["score"] = value
    return entry


def find_rank_lists(message):
    """在一条消息里找排行榜列表；返回 [(路径, 条目列表)]。"""
    found = []
    for path, value in walk(message):
        if not isinstance(value, list) or len(value) < 3:
            continue
        dicts = [item for item in value if isinstance(item, dict)]
        if len(dicts) < max(3, len(value) // 2):
            continue
        hits = sum(1 for item in dicts if _entry_like(item))
        if hits >= max(3, len(dicts) // 2):
            found.append((path, value))
    return found


def find_formations(message):
    """在一条消息里找守阵数据（含 cf 阵型与 cl 精灵记录的对象）；返回 [(路径, 对象)]。"""
    found = []
    for path, value in walk(message):
        if not isinstance(value, dict):
            continue
        cf = value.get("cf")
        cl = value.get("cl")
        if isinstance(cf, dict) and isinstance(cl, list) and cl:
            found.append((path, value))
    return found


def normalize_defend(obj):
    """守阵对象 → 统一字段。"""
    cf = obj.get("cf") or {}
    pets = []
    for record in obj.get("cl") or []:
        if isinstance(record, dict):
            pets.append(record)
    return {
        "uid": as_int(obj.get("uid")),
        "name": obj.get("n") if isinstance(obj.get("n"), str) else None,
        "speed": as_int(obj.get("sp")) or as_int(cf.get("sp")),
        "power": as_int(cf.get("zdl")) or as_int(obj.get("zdl")),
        "formation": {
            "ps": cf.get("ps"),
            "pcs": cf.get("pcs"),
            "tsd": cf.get("tsd"),
            "id": as_int(cf.get("id")),
            "lv": as_int(cf.get("lv")),
            "hs": as_int(cf.get("hs")),
            "hr": cf.get("hr"),
            "addpi": as_int(cf.get("addpi")),
            "zdl": as_int(cf.get("zdl")),
        },
        "pets": pets,
        "raw": obj,
    }


def carry_buff_id(chosen, other):
    """合并两个版本的守阵时保留防御之力（`buff_id`）；返回 `(结果字典, 警告或 None)`。

    选定版本 `chosen` 的 `buff_id` 缺失或为 None、被淘汰的 `other` 有非 None 值时，
    复制一份 `chosen` 再补上（**不改输入**）；两份都有且不同时以 `chosen` 为准并给出中文警告
    （有 warnings 通道的调用方可以记下来，没有的不记）。
    """
    if not isinstance(chosen, dict):
        return chosen, None
    chosen_buff = chosen.get("buff_id")
    other_buff = other.get("buff_id") if isinstance(other, dict) else None
    if chosen_buff is None:
        if other_buff is None:
            return chosen, None
        result = dict(chosen)
        result["buff_id"] = other_buff
        return result, None
    if other_buff is not None and other_buff != chosen_buff:
        name = chosen.get("name") or other.get("name") or "未知玩家"
        return chosen, ("玩家 %s 的防御之力两份数据不一致（%s / %s），按优先的那份取 %s"
                        % (name, chosen_buff, other_buff, chosen_buff))
    return chosen, None


def _scalar_meta(message, depth=2):
    """收集消息里浅层的标量字段，帮助人工识别场次/战区（不做解释）。"""
    meta = {}
    for path, value in walk(message):
        if len(path) > depth:
            continue
        if isinstance(value, (str, int, float, bool)) and not isinstance(value, bool):
            key = ".".join(str(part) for part in path)
            meta[key] = value
        elif isinstance(value, bool):
            meta[".".join(str(part) for part in path)] = value
    return meta


# ---------------------------------------------------------------------------
# 竞技场排行榜（16_24_O）确切结构（2026-10-17 从客户端反汇编解出）：
#   响应 payload = { z: { ext10: "条目#条目…", ext11_50: "…", ext51_100: "…" } }
#   ext10 是第 1~10 名，ext11_50 是 11~50 名，ext51_100 是 51~100 名；
#   条目是 '|' 分隔的 10 个字段：
#     名次|用户名|昵称|装扮|vip等级|联盟id|联盟名|联盟图标|名片|历史最高战力
# ---------------------------------------------------------------------------
ARENA_RANK_KEYS = ("ext10", "ext11_50", "ext51_100")


def _decode_arena_entry(text):
    parts = [part for part in str(text).split("|")]
    if len(parts) < 2:
        return None
    def _int(idx):
        try:
            return int(float(parts[idx]))
        except (ValueError, IndexError):
            return None
    entry = {
        "rank": _int(0),
        "username": parts[1] if len(parts) > 1 else None,
        "nick_name": parts[2] if len(parts) > 2 else None,
        "clothes": parts[3] if len(parts) > 3 else None,
        "vip_level": _int(4),
        "union_id": _int(5),
        "union_name": parts[6] if len(parts) > 6 else None,
        "union_icon": _int(7),
        "nick_name_card": parts[8] if len(parts) > 8 else None,
        "ever_max_zdl": _int(9),
        "raw": text,
    }
    return entry


def find_arena_rank_zone(message):
    """在消息里找竞技场战区排行数据；返回 (路径, 原始条目列表, 元信息) 或 None。"""
    for path, value in walk(message):
        if not isinstance(value, dict):
            continue
        zone = value.get("z")
        candidates = []
        if isinstance(zone, dict):
            candidates.append((path + ("z",), zone))
        candidates.append((path, value))
        for found_path, found_zone in candidates:
            if not found_zone or not any(found_zone.get(key) for key in ARENA_RANK_KEYS):
                continue
            entries = []
            for key in ARENA_RANK_KEYS:
                raw = found_zone.get(key)
                if isinstance(raw, str) and raw:
                    for item in raw.split("#"):
                        entry = _decode_arena_entry(item)
                        if entry is not None:
                            entries.append(entry)
            if entries:
                meta = {}
                for key, item in found_zone.items():
                    if isinstance(item, (str, int, float, bool)) and key not in ARENA_RANK_KEYS:
                        meta["z." + str(key)] = item
                return found_path, entries, meta
    return None


# ---------------------------------------------------------------------------
# 排位赛排行榜（16_6_10）确切结构（2026-10-17 反汇编解出）：
#   响应 payload 里 { rl: [ {n: 用户名, name: 昵称, sc: 积分, wr: 胜率, s: 段位分, isk: ...}, … ] }
#   条目本身不带名次：名次 = 分页偏移 + 序号（客户端按请求的 ofs 自行推算）。
#   抓包是按页顺序请求的，因此解析时按出现顺序累计名次。
# ---------------------------------------------------------------------------
QC_RANK_LIST_KEYS = ("rl",)


def decode_qc_rank_entry(item):
    """排位榜原始条目 → 统一字段（名次由调用方按顺序补）。"""
    username = item.get("n")
    nick_name = item.get("name")
    entry = {
        "rank": None,
        "username": username if isinstance(username, str) else None,
        "nick_name": nick_name if isinstance(nick_name, str) else None,
        "clothes": item.get("cl") if isinstance(item.get("cl"), str) else item.get("clothes"),
        "score": as_int(item.get("sc")),
        "win_rate": item.get("wr") if isinstance(item.get("wr"), (int, float)) else None,
        "tier": as_int(item.get("s")),
        "raw": item,
    }
    return entry


def find_qc_rank_list(message):
    """在 16_6_10 响应里找 rl 列表；返回 (路径, 条目列表, 元信息) 或 None。"""
    for path, value in walk(message):
        if not isinstance(value, dict):
            continue
        for key in QC_RANK_LIST_KEYS:
            items = value.get(key)
            if isinstance(items, list) and items and all(isinstance(item, dict) for item in items):
                meta = {}
                for name, item in value.items():
                    if isinstance(item, (str, int, float, bool)) and name != key:
                        meta[str(name)] = item
                return path + (key,), items, meta
    return None


def extract_from_messages(messages, port_note=None):
    """从已解码消息列表提取数据（纯函数，便于测试）。

    返回结构见模块文档；context 规则：同一命令前缀（16_24 或 16_6）下，
    最近一条排行榜消息作为后续守阵消息所属的榜单。
    """
    arena = {"rank_lists": [], "defends": []}
    qc = {"rank_lists": [], "defends": []}
    match_rivals = []
    commands = {}
    warnings = []
    context = {"16_24": None, "16_6": None}
    qc_rank_counter = 0

    for index, message in enumerate(messages):
        if not isinstance(message, dict):
            continue
        cmd = message.get("_cmd") or "<无命令>"
        commands[cmd] = commands.get(cmd, 0) + 1
        prefix = cmd.rsplit("_", 1)[0] if cmd.count("_") >= 2 else None
        family = "16_24" if cmd.startswith(ARENA_PREFIX) else (
            "16_6" if cmd.startswith(QC_PREFIX) else None)

        # 1) 排行榜列表
        handled = False
        # 1a) 竞技场排行榜：确切结构 {z: {ext10, ext11_50, ext51_100}}，每条是 '|' 分隔字符串
        if family == "16_24":
            decoded = find_arena_rank_zone(message)
            if decoded:
                path, entries, meta = decoded
                arena["rank_lists"].append({
                    "order": index,
                    "cmd": cmd,
                    "path": list(path),
                    "entries": entries,
                    "meta": meta,
                })
                context["16_24"] = len(arena["rank_lists"]) - 1
                handled = True
        # 1b) 排位赛排行榜：确切结构 {rl: [ {n,name,sc,wr,s,isk} ]}，名次按页顺序累计
        elif cmd == "16_6_10":
            decoded = find_qc_rank_list(message)
            if decoded:
                path, items, meta = decoded
                entries = [decode_qc_rank_entry(item) for item in items]
                for entry in entries:
                    qc_rank_counter += 1
                    entry["rank"] = qc_rank_counter
                qc["rank_lists"].append({
                    "order": index,
                    "cmd": cmd,
                    "path": list(path),
                    "entries": entries,
                    "meta": meta,
                })
                context["16_6"] = len(qc["rank_lists"]) - 1
                handled = True
        # 1c) 兜底：按「形状」识别（未知/改版后的排行榜结构）
        if not handled:
            rank_lists = find_rank_lists(message)
            if rank_lists:
                # 取最长的一条作为这一条消息的榜单
                path, entries = max(rank_lists, key=lambda item: len(item[1]))
                record = {
                    "order": index,
                    "cmd": cmd,
                    "path": list(path),
                    "entries": [normalize_rank_entry(item) for item in entries],
                    "meta": _scalar_meta(message),
                }
                if cmd in ARENA_RANK_CMDS:
                    arena["rank_lists"].append(record)
                    context["16_24"] = len(arena["rank_lists"]) - 1
                elif cmd in QC_RANK_CMDS:
                    qc["rank_lists"].append(record)
                    context["16_6"] = len(qc["rank_lists"]) - 1

        # 2) 守阵数据。只有「查看守阵」的响应才是守阵；主信息/排行榜/匹配推送里
        #    也可能带 cf/cl（比如 16_6_0 带着自己的阵型），不能算成守阵。
        non_defend_cmds = (QC_MATCH_CMD, "16_6_0", "16_6_10",
                           "16_24_A", "16_24_L", "16_24_O")
        formations = find_formations(message) if cmd not in non_defend_cmds else []
        if formations:
            path, obj = max(formations, key=lambda item: len(item[1].get("cl") or []))
            defend = {
                "order": index,
                "cmd": cmd,
                "path": list(path),
                "name": None,
                "uid": None,
                "context": None,
            }
            normalized = normalize_defend(obj)
            defend.update({
                "name": normalized["name"],
                "uid": normalized["uid"],
                "speed": normalized["speed"],
                "power": normalized["power"],
                "formation": normalized["formation"],
                "pets": normalized["pets"],
                "raw": normalized["raw"],
            })
            if family == "16_24":
                defend["context"] = context["16_24"]
                arena["defends"].append(defend)
            elif family == "16_6":
                defend["context"] = context["16_6"]
                # 排位赛守阵的防御之力：消息顶层 `bi`（与守阵对象 `p` 并列，规格 2026-10-26 第 2、3 节）
                raw_buff = message.get("bi")
                if raw_buff is None:
                    # 没有 bi 键、或显式 bi: null 都按「未记录」处理，不记警告
                    defend["buff_id"] = None
                else:
                    buff_id = as_int(raw_buff)
                    if buff_id is None:
                        warnings.append("第 %d 条消息（%s）的 bi 不是整数：%r" % (index, cmd, raw_buff))
                    defend["buff_id"] = buff_id
                qc["defends"].append(defend)
            else:
                defend["context"] = None
                warnings.append("第 %d 条消息（%s）含守阵数据但命令前缀未知" % (index, cmd))
                arena["defends"].append(defend)

        # 3) 排位赛匹配成功（对手阵容）
        if cmd == QC_MATCH_CMD:
            formations = find_formations(message)
            match_rivals.append({
                "order": index,
                "cmd": cmd,
                "has_formation": bool(formations),
                "meta": _scalar_meta(message),
                "raw": message,
            })

    # 4) 守阵与榜单关联：优先用「最近一条榜单」的上下文，找不到再全局按名字匹配
    def entry_names(entry):
        """榜单条目里可能出现的玩家名：`username`、`nick_name`、名片串末段。

        实抓（2026-10-18）发现 `16_24_O`/`16_24_L` 的 `username` 是数字 UID（如 218482499），
        玩家昵称在 `nick_name`；守阵消息 `n` 是昵称，所以只比 username 会全部挂不上名次。
        """
        names = set()
        for key in ("username", "nick_name"):
            value = entry.get(key)
            if isinstance(value, str) and value:
                names.add(value)
        card = entry.get("nick_name_card")
        if isinstance(card, str) and card:
            tail = card.rsplit("@", 1)[-1]
            if tail:
                names.add(tail)
        return names

    def link(section):
        for defend in section["defends"]:
            defend["rank"] = None
            defend["rank_source"] = None
            defend["zone_hint"] = None
            candidates = []
            if defend.get("context") is not None:
                candidates.append(defend["context"])
            candidates.extend(range(len(section["rank_lists"])))
            matched_index = None
            seen = set()
            for list_index in candidates:
                if list_index in seen or list_index >= len(section["rank_lists"]):
                    continue
                seen.add(list_index)
                rank_list = section["rank_lists"][list_index]
                for entry in rank_list["entries"]:
                    if defend.get("name") and defend["name"] in entry_names(entry):
                        defend["rank"] = entry.get("rank")
                        defend["rank_source"] = "rank_list"
                        matched_index = list_index
                        break
                if matched_index is not None:
                    break
            if matched_index is None:
                continue
            defend["context"] = matched_index
            meta = section["rank_lists"][matched_index].get("meta", {})
            for key in ("p.zi", "z.zi", "p.sn", "z.sn", "zi", "sn"):
                if meta.get(key) is not None:
                    defend["zone_hint"] = meta[key]
                    break

    link(arena)
    link(qc)
    return {
        "arena": arena,
        "qc": qc,
        "match_rivals": match_rivals,
        "commands": commands,
        "warnings": warnings,
    }


def decode_pcap(path, ports):
    """解码 pcapng 的下行消息，返回 (messages, warnings, incomplete)。"""
    with open(path, "rb") as stream:
        data = stream.read()
    messages = []
    warnings = []
    incomplete = False
    streams = []
    for port in ports:
        for server_stream in server_streams(data, port):
            streams.append((server_stream.first_ts, port, server_stream))
    streams.sort(key=lambda item: item[0])
    for _ts, port, server_stream in streams:
        if server_stream.gaps:
            incomplete = True
            warnings.append("端口 %d 的下行流有丢包（缺口 %d 处），后面可能有消息缺失"
                            % (port, len(server_stream.gaps)))
        decoded, decode_warnings = decode_messages(server_stream)
        warnings.extend(decode_warnings)
        messages.extend(message for _start, _end, message in decoded)
    return messages, warnings, incomplete


def is_click_plan_list(rank_list):
    """这份榜单是不是「没收到排行榜响应、按点击顺序还原」的合成榜单（不是服务器返回的）。"""
    return bool(((rank_list or {}).get("meta") or {}).get("synthetic_from_plan"))


def buff_id_distribution(defends):
    """排位守阵的防御之力分布 → `([(id, 次数)], 未记录条数)`。

    按出现次数降序、次数相同按 id 升序；`buff_id` 缺失或为 None 的算「未记录」。
    """
    counts = {}
    missing = 0
    for defend in defends or []:
        buff_id = (defend or {}).get("buff_id") if isinstance(defend, dict) else None
        if buff_id is None:
            missing += 1
            continue
        counts[buff_id] = counts.get(buff_id, 0) + 1
    ordered = sorted(counts.items(), key=lambda item: (-item[1], item[0]))
    return ordered, missing


def buff_distribution_text(defends):
    """防御之力分布的人读文案（如「25×92、22×5、24×3、未记录×1」）；没有守阵时返回空串。"""
    ordered, missing = buff_id_distribution(defends)
    parts = ["%s×%d" % (buff_id, count) for buff_id, count in ordered]
    if missing:
        parts.append("未记录×%d" % missing)
    return "、".join(parts)


def coverage_summary(result):
    """人读的覆盖情况：每个榜单多少人、抓到多少守阵。"""
    lines = []
    for name, section in (("竞技场", result["arena"]), ("排位赛", result["qc"])):
        lines.append("%s：榜单消息 %d 条，守阵消息 %d 条"
                     % (name, len(section["rank_lists"]), len(section["defends"])))
        for index, rank_list in enumerate(section["rank_lists"]):
            entry_ranks = [entry.get("rank") for entry in rank_list["entries"] if entry.get("rank") is not None]
            range_text = ""
            if entry_ranks:
                range_text = "名次 %d–%d" % (min(entry_ranks), max(entry_ranks))
            if is_click_plan_list(rank_list):
                # 合成榜单的守阵没有 context，按 rank_source 数（否则永远显示「抓到守阵 0 条」）
                defends = [item for item in section["defends"]
                           if item.get("rank_source") == "click_plan"]
                lines.append("  #%d %s：榜单 %d 人%s，按点击顺序还原名次的守阵 %d 条"
                             % (index, rank_list["cmd"], len(rank_list["entries"]),
                                "（%s）" % range_text if range_text else "", len(defends)))
                continue
            defends = [item for item in section["defends"] if item.get("context") == index]
            lines.append("  #%d %s：榜单 %d 人%s，抓到守阵 %d 条"
                         % (index, rank_list["cmd"], len(rank_list["entries"]),
                            "（%s）" % range_text if range_text else "", len(defends)))
    # 排位赛防御之力分布（排位守阵才有；竞技场没有这个概念），抓完自检用
    if result["qc"]["defends"]:
        lines.append("排位赛防御之力：%s" % buff_distribution_text(result["qc"]["defends"]))
    arena_entries = sum(len(item["entries"]) for item in result["arena"]["rank_lists"])
    qc_entries = sum(len(item["entries"]) for item in result["qc"]["rank_lists"])
    lines.append("合计：竞技场榜单 %d 人、守阵 %d 条；排位赛榜单 %d 人、守阵 %d 条"
                 % (arena_entries, len(result["arena"]["defends"]),
                    qc_entries, len(result["qc"]["defends"])))
    real_lists = [item for name in ("arena", "qc") for item in result[name]["rank_lists"]
                  if not is_click_plan_list(item)]
    if not real_lists:
        if result["arena"]["rank_lists"] or result["qc"]["rank_lists"]:
            lines.append("（没有收到排行榜响应：上面的榜单是按点击顺序还原的；"
                         "重启游戏后再跑可拿到真实榜单）")
        else:
            lines.append("（没有收到排行榜响应：请确认点开过「详细榜单」/「查看排行榜」）")
    return "\n".join(lines)


def _response_check(lists, what, unit):
    """「收到排行榜响应」核对：只算服务器真的返回的榜单，点击顺序还原的不算。"""
    real = [item for item in lists if not is_click_plan_list(item)]
    planned = sum(len(item["entries"]) for item in lists if is_click_plan_list(item))
    entries = sum(len(item["entries"]) for item in real)
    if real:
        return True, "收到%s响应（%d %s，共 %d 人）" % (what, len(real), unit, entries)
    if planned:
        return False, ("没有收到%s响应（名次按点击顺序还原 %d 人；"
                       "客户端缓存时不会再请求，重启游戏后再跑可拿到真实榜单）" % (what, planned))
    return False, "没有收到%s响应" % what


def _planned_note(lists):
    """榜单人数里有多少是按点击顺序还原的（人数核对的说明里注明，免得当成真实榜单）。"""
    planned = sum(len(item["entries"]) for item in lists if is_click_plan_list(item))
    return "，其中 %d 人按点击顺序还原" % planned if planned else ""


def validate_expected(result, arena_top=None, qc_top=None, require_rank_list=True):
    """按本次扫描目标核对结果；返回 [(是否通过, 说明)]，供试点/全量跑完自检。

    require_rank_list=False 时（内存采集模式）榜单响应只作参考：内存里有时只能扫到
    一部分排行榜响应，但守阵名次可以按点击计划还原，不影响数据完整性。
    """
    checks = []
    if arena_top:
        arena_lists = result["arena"]["rank_lists"]
        entries = sum(len(item["entries"]) for item in arena_lists)
        defends = len(result["arena"]["defends"])
        response_ok, label = _response_check(arena_lists, "竞技场排行榜", "条消息")
        checks.append((response_ok if require_rank_list else True, label))
        if require_rank_list:
            checks.append((entries >= int(arena_top),
                           "竞技场榜单人数 ≥ 目标 %d（实际 %d%s）"
                           % (int(arena_top), entries, _planned_note(arena_lists))))
        checks.append((defends >= int(arena_top),
                       "竞技场守阵条数 ≥ 目标 %d（实际 %d）" % (int(arena_top), defends)))
    if qc_top:
        entries = sum(len(item["entries"]) for item in result["qc"]["rank_lists"])
        defends = len(result["qc"]["defends"])
        response_ok, label = _response_check(result["qc"]["rank_lists"], "排位赛传说榜", "页")
        checks.append((response_ok if require_rank_list else True, label))
        if require_rank_list:
            checks.append((entries >= int(qc_top),
                           "排位赛榜单人数 ≥ 目标 %d（实际 %d%s）"
                           % (int(qc_top), entries, _planned_note(result["qc"]["rank_lists"]))))
        checks.append((defends >= int(qc_top),
                       "排位赛守阵条数 ≥ 目标 %d（实际 %d）" % (int(qc_top), defends)))
    return checks


def dump_raw_messages(messages, out_dir):
    os.makedirs(out_dir, exist_ok=True)
    manifest = []
    for index, message in enumerate(messages):
        cmd = "unknown"
        if isinstance(message, dict) and message.get("_cmd"):
            cmd = str(message["_cmd"]).replace("/", "_")
        name = "%04d-%s.json" % (index, cmd)
        path = os.path.join(out_dir, name)
        with open(path, "w", encoding="utf-8") as stream:
            json.dump(message, stream, ensure_ascii=False, indent=1)
        manifest.append(name)
    with open(os.path.join(out_dir, "_manifest.json"), "w", encoding="utf-8") as stream:
        json.dump(manifest, stream, ensure_ascii=False, indent=1)


def main(argv=None):
    parser = argparse.ArgumentParser(description="从抓包提取竞技场/排位排行榜与守阵数据")
    parser.add_argument("--pcap", required=True, help="pcapng 路径")
    parser.add_argument("--ports", default="8000,8001", help="游戏服务器端口，逗号分隔")
    parser.add_argument("--out", default=None, help="输出 JSON（默认同目录 rank-data.json）")
    parser.add_argument("--raw-dir", default=None, help="把每条消息导出成 JSON 放到该目录")
    parser.add_argument("--quiet", action="store_true", help="只输出结论")
    args = parser.parse_args(argv)

    ports = [int(item) for item in args.ports.split(",") if item.strip()]
    messages, warnings, incomplete = decode_pcap(args.pcap, ports)
    result = extract_from_messages(messages)
    result["pcap"] = os.path.abspath(args.pcap)
    result["ports"] = ports
    result["incomplete"] = incomplete
    if warnings:
        result["warnings"].extend(warnings)
    out = args.out or os.path.join(os.path.dirname(os.path.abspath(args.pcap)), "rank-data.json")
    parent = os.path.dirname(os.path.abspath(out))
    if parent:
        os.makedirs(parent, exist_ok=True)
    with open(out, "w", encoding="utf-8") as stream:
        json.dump(result, stream, ensure_ascii=False, indent=1, default=str)
    if args.raw_dir:
        dump_raw_messages(messages, args.raw_dir)
    print(coverage_summary(result))
    print("命令分布：%s" % json.dumps(result["commands"], ensure_ascii=False))
    if incomplete:
        print("注意：抓包不完整（有丢包），数据可能缺条目。")
    for warning in result["warnings"][:10]:
        print("警告：%s" % warning)
    print("写出 %s" % out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
