"""从服务器消息与 pcapng 中读取竞技场、排位赛对手阵容。"""
from aoqi_client.gamemsg import decode_messages
from aoqi_client.pcap import server_streams

# 竞技场查看对手 16_24_F、排位赛查看对手 16_6_11：p 的结构相同（cf 阵容、cl 精灵原始记录）
OPPONENT_COMMANDS = ("16_24_F", "16_6_11")

# 命令 → (message_kind, 是否已实证)。「已实证」= capture/ 里有真实下行样本（2026-11-21 复核）：
#   16_24_F 120 条、16_6_2 100 条（含消息顶层 bi）、16_6_0 1 条、16_6_10 25 条。
# 16_6_11 / 16_6_5 / 16_6_6 / 16_6_7 在 capture/ 的 9 份 pcapng 里出现 0 次：
# 「排位匹配成功带对手阵容」目前只有客户端常量（16_6_11，QCSocketQueue.onMatchSuccessMsg）
# 与 tools/arena_rank/parse.py 的兜底逻辑支持，p.rival 的形状属于结构推断，必须标「待实机抓包复验」。
COMMAND_KINDS = {
    "16_24_F": ("arena_defend", True),
    "16_6_2": ("paiwei_defend", True),
    "16_6_11": ("paiwei_match_rival", False),
    "16_6_5": ("paiwei_match", False),
    "16_6_6": ("paiwei_match", False),
    "16_6_7": ("paiwei_match", False),
}
MATCH_RIVAL_NOTE = ("16_6_11 匹配成功消息的 p.rival 形状来自客户端常量/结构推断，"
                    "待实机抓包复验")
UNKNOWN_NOTE = "没有 _cmd 或命令不在已知表里：无法判断消息来源，待实机抓包复验"
VERIFIED_NOTE = ("已实证：capture/ 的 9 份 pcapng 里有该命令的真实下行样本"
                 "（16_24_F 120 条、16_6_2 100 条、16_6_0 1 条、16_6_10 25 条；"
                 "见 docs/research/2026-11-09-实时对手-消息口径.md §2.1）")
# 包装型对手消息里可能放对手对象的键（按优先级）；r 在 16_6_2 的顶层是响应码，
# 只有 p.r 本身是玩家对象（dict）时才会被采用，见 _wrapped_player()。
WRAPPER_KEYS = ("rival", "r")


def protocol_meta(cmd):
    """命令 → 诚实元信息 `{"message_kind", "protocol_verified", "protocol_note"}`。

    只有 capture/ 里真有样本的命令才给 True（16_24_F / 16_6_2）；16_6_11 与
    16_6_5/6/7 这类 0 样本命令给 False，并在 note 里写「待实机抓包复验」。
    未知命令（含没有 _cmd 的已解析对手对象）同样不能声称已实证。
    """
    kind, verified = COMMAND_KINDS.get(cmd, ("unknown_command", False))
    if verified:
        note = VERIFIED_NOTE
    elif cmd == "16_6_11":
        note = MATCH_RIVAL_NOTE
    elif isinstance(cmd, str) and cmd:
        note = "命令 %s 在 capture/ 里没有真实下行样本，结构未实证，待实机抓包复验" % cmd
    else:
        note = UNKNOWN_NOTE
    return {"message_kind": kind, "protocol_verified": bool(verified), "protocol_note": note}


def opponents_from_messages(messages):
    """解析对手阵容消息（OPPONENT_COMMANDS），按玩家 UID 保留最后一条阵容。

    两种入口形状都认：

    - 旧形状：`p` 就是玩家对象（`16_24_F` 竞技场、`16_6_2` 排位守阵）；
    - 包装型（未实证）：`16_6_11` 的 `p` 可能是 `{"rival": {...}}`，
      对手对象在 `p.rival` / `p.r` / `p` 下任意含 `cf`+`cl` 的子 dict 里
      （优先级见 `_wrapped_player`）。识别不出可用 uid 时照旧跳过，不猜。
    """
    opponents = {}
    for message in messages or []:
        if not isinstance(message, dict) or message.get("_cmd") not in OPPONENT_COMMANDS:
            continue
        cmd = message.get("_cmd")
        player = message.get("p")
        wrapped_from = None
        if not (isinstance(player, dict) and _int_id(player.get("uid")) is not None):
            # p 自己不是可用玩家（包装型匹配推送）：再找包装里的对手对象。
            candidate, wrapped_from = _wrapped_player(message)
            if candidate is not None:
                player = candidate
        if not isinstance(player, dict):
            continue
        uid = _int_id(player.get("uid"))
        if uid is None:
            continue
        # 批量入口的返回形状是既有契约（与 `arena.opponent_of()` 逐键相同，
        # `tests/sim/test_arena_data.py` 有精确断言）：只回 {uid, name, cf, records}，
        # 极限战斗力与实证元信息只挂在单条入口 `opponent_from_message()` 上。
        opponents[uid] = _entry(player, uid, player.get("n") or "", player.get("cl"),
                                cmd, wrapped_from, extras=False)
    return opponents


def _entry(player, uid, name, records, cmd, wrapped_from=None, extras=True):
    """玩家对象 → 与旧版本同构的对手 dict；`extras=True` 时另加极限战斗力与实证元信息。

    `records` 仍是 `_records_of()` 的 `{实例 id: 原始记录}`，形状一字不动；
    极限战斗力放在并行的 `power_max`（阵型级）与 `power_max_by_race`（精灵级）。
    `extras=False` 用于批量入口 `opponents_from_messages()`：那条路径的返回形状是
    既有契约（`arena.opponent_of()` 与它逐键相同），不能多出任何键。
    """
    formation = player.get("cf")
    if not isinstance(formation, dict):
        formation = {}
    entry = {"uid": uid, "name": name, "cf": formation,
             "records": _records_of(records)}
    if not extras:
        return entry
    entry["power_max"] = _xzdl(formation.get("xzdl"))
    entry["power_max_by_race"] = _power_max_by_race(records)
    entry.update(protocol_meta(cmd))
    if wrapped_from is not None:
        entry["wrapped_from"] = wrapped_from
    return entry


def _records_of(records):
    """`cl[]` → `{实例 id: 记录}`（id 转不了整数的跳过）。"""
    out = {}
    if not isinstance(records, list):
        return out
    for record in records:
        if not isinstance(record, dict) or isinstance(record.get("id"), bool):
            continue
        try:
            fighter_id = int(record.get("id"))
        except (TypeError, ValueError):
            continue
        out[fighter_id] = record
    return out


def _int_id(value):
    """uid / raceId 一类的整数字段 → int；bool、None、非数字返回 None。"""
    if isinstance(value, bool) or value is None:
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        return None


def _finite(value):
    """数值原样返回（整数值的 float 转 int）；NaN/inf/非数值返回 None。"""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    if value != value or value in (float("inf"), float("-inf")):
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value


def _xzdl(value):
    """`xzdl`（极限战斗力）→ 数值；缺失/null/空串/非数字回 None，不报错、不猜。"""
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, (int, float)):
        return _finite(value)
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return int(text)
        except ValueError:
            try:
                return _finite(float(text))
            except ValueError:
                return None
    return None


def _power_max_by_race(records):
    """`cl[]` 原始记录里的 `xzdl` → `{raceId: 极限战斗力}`（并行字段，不改 records 形状）。

    raceId 取记录的 `r`（种族 id），不是 `id`（实例 id）；缺失/null/非数字的记录跳过。
    同一 raceId 出现多次时保留最后一条（记录池里同种族多只罕见，不额外编造合并口径）。
    """
    out = {}
    if not isinstance(records, list):
        return out
    for record in records:
        if not isinstance(record, dict):
            continue
        race = _int_id(record.get("r"))
        power = _xzdl(record.get("xzdl"))
        if race is None or power is None:
            continue
        out[race] = power
    return out


def _candidate_nodes(value, depth=0):
    """rival / r 的值 → 候选玩家节点（list 展开最多 2 层；dict 自身一项）。"""
    if depth > 2:
        return []
    if isinstance(value, dict):
        return [value]
    if isinstance(value, list):
        nodes = []
        for item in value:
            nodes.extend(_candidate_nodes(item, depth + 1))
        return nodes
    return []


def _has_formation_and_records(node):
    """`cf` 是对象且 `cl` 是列表（至少一侧非空）——包装兜底时用来认「像玩家的子 dict」。"""
    formation = node.get("cf")
    records = node.get("cl")
    return (isinstance(formation, dict) and isinstance(records, list)
            and (bool(formation) or bool(records)))


def _pick_player_node(value, require_formation=False):
    """候选节点里优先取带可用 uid 的那条；没有 uid 时退回第一条（交给调用方报错）。"""
    nodes = _candidate_nodes(value)
    if require_formation:
        nodes = [node for node in nodes if _has_formation_and_records(node)]
    for node in nodes:
        if _int_id(node.get("uid")) is not None:
            return node
    return nodes[0] if nodes else None


def _wrapped_player(message):
    """包装型对手消息 → `(玩家对象或 None, 来源键或 None)`。

    只处理「`p` 本身不是可用玩家」的情况，顺序固定为：

    1. `p["rival"]`（16_6_11 推断形状；可能是 dict 或 list）；
    2. `p["r"]`（只有它是 dict 且像玩家时才用——16_6_2 的 `r` 是响应码，
       在消息顶层、不在 `p` 里，这里不会误用）；
    3. `p` 下任意含 `cf`+`cl` 的子 dict（按插入顺序，跳过 rival/r）。
    """
    p = message.get("p")
    if not isinstance(p, dict):
        return None, None
    for key in WRAPPER_KEYS:
        node = _pick_player_node(p.get(key))
        if node is not None:
            return node, key
    for key, value in p.items():
        if key in WRAPPER_KEYS:
            continue
        node = _pick_player_node(value, require_formation=True)
        if node is not None:
            return node, key
    return None, None


def _defense_buff_int(value):
    """`bi`/`defense_buff`/`buff_id` → 整数 id；缺失、null、0 与非整数值返回 None。

    真实消息的 `bi` 常是字符串（"25"）或浮点（25.0），这里与 `live._as_int` 同口径归一；
    0 表示「没有防御之力」。无法识别的值按 None 处理（与 `live.item_from_message` 一致），
    不让一个坏字段把整场模拟变成 500——真正的非法 id 由 `paiwei_buffs` 在生效阶段报中文警告。
    """
    if isinstance(value, bool) or value is None:
        return None
    if isinstance(value, int):
        return value or None
    if isinstance(value, float):
        return int(value) if value.is_integer() and value else None
    if isinstance(value, str):
        text = value.strip()
        if text.lstrip("-").isdigit():
            return int(text) or None
    return None


def _defense_buff_of(payload, player):
    """原始消息里的防御之力 → `(找到了吗, 归一后的 id)`。

    真实排位守阵（`16_6_2`）把 `bi` 放在**消息顶层**（与 `p` 并列）；实时快照给的是
    `item_from_message()` 的 `buff_id`；前端转手时可能用 `defense_buff`。三种键都认，
    消息顶层优先于玩家对象，键优先级 `bi` > `defense_buff` > `buff_id`。
    """
    sources = [payload] if player is payload else [payload, player]
    for node in sources:
        if not isinstance(node, dict):
            continue
        for key in ("bi", "defense_buff", "buff_id"):
            if key in node:
                return True, _defense_buff_int(node.get(key))
    return False, None


def opponent_from_message(payload):
    """单条对手消息 → 与 `opponents_from_messages()` 同构的对手 dict。

    接受三种形状：

    - `{"uid", "name", "cf", "cl"}`（实时对手快照拼出来的，或试用模拟器前端直接塞的）；
    - 完整消息 `{"_cmd": "16_24_F", "p": {...}}`（`p` 缺省时就当消息本身就是玩家对象）；
    - 包装型消息（未实证）：`{"_cmd": "16_6_11", "p": {"rival": {...}}}`，
      `p` 本身没有可用 uid 时才去 `p.rival` / `p.r` / `p` 下含 cf+cl 的子 dict 里找对手。

    非法（不是对象、没有可用的 uid、cf/cl 形状不对）抛 `ValueError`（调用方转成中文 400），
    错误文案与旧版本逐字相同。与 `opponents_from_messages()` 的区别：那个是「扫一批消息、
    按 uid 保留最后一条」，这个只认单条对手、失败要报错（供 `right.pvp.message` 直接使用）。

    排位守阵的防御之力（`16_6_2` **消息顶层**的 `bi`，与 `p` 并列）会原样带进返回体的
    `defense_buff`：真实消息里 `bi` 可能是字符串 `"25"` 或浮点 `25.0`，按 `live._as_int`
    同一口径归一成整数；缺失、null、0（没有防御之力）与无法识别的值都记 None。
    实时快照/前端还会直接给 `defense_buff` 或 `buff_id`，同样接受（优先级 `bi` > `defense_buff` > `buff_id`）。
    没有这些键时返回体**不新增** `defense_buff`，普通竞技场消息的形状与旧版本完全一致。

    返回体另带极限战斗力与实证元信息：`power_max`（`cf.xzdl`）、
    `power_max_by_race`（`cl[].xzdl`，键是记录的 `r`）、`message_kind`、
    `protocol_verified`、`protocol_note`。`16_24_F`/`16_6_2` 有真实样本 → True；
    `16_6_11` 等 0 样本命令 → False，note 写「待实机抓包复验」。
    """
    if not isinstance(payload, dict):
        raise ValueError("对手消息应为对象（{uid, name, cf, cl} 或 {_cmd, p}）")
    cmd = payload.get("_cmd")
    player = payload.get("p")
    if not isinstance(player, dict):
        player = payload
    uid = player.get("uid")
    if uid is None and player is not payload:
        uid = payload.get("uid")
    wrapped_from = None
    if uid is None:
        # 包装型匹配推送：p 自己不是玩家（没有 uid），对手对象在 p.rival 等包装里。
        # 只在 uid 缺失时解包：bool/非法 uid 仍走旧文案，不改变既有触发条件。
        candidate, source = _wrapped_player(payload)
        if candidate is not None and candidate is not player:
            player, uid, wrapped_from = candidate, candidate.get("uid"), source
            if uid is None and player is not payload:
                uid = payload.get("uid")
    if isinstance(uid, bool) or uid is None:
        raise ValueError("对手消息里没有可用的 uid")
    try:
        uid = int(uid)
    except (TypeError, ValueError):
        raise ValueError("对手消息的 uid 不是整数：%r" % (uid,))
    formation = player.get("cf")
    if formation is None and player is not payload:
        formation = payload.get("cf")
    if formation is None:
        formation = {}
    if not isinstance(formation, dict):
        raise ValueError("对手消息的 cf（阵容）应为对象")
    records = player.get("cl")
    if records is None and player is not payload:
        records = payload.get("cl")
    if records is None:
        records = []
    if not isinstance(records, list):
        raise ValueError("对手消息的 cl（精灵记录）应为列表")
    name = player.get("n")
    if not isinstance(name, str) or not name:
        name = player.get("name")
    if not isinstance(name, str) or not name:
        other = payload.get("name")
        name = other if isinstance(other, str) else ""
    opponent = _entry(player, uid, name, records, cmd, wrapped_from)
    found, defense_buff = _defense_buff_of(payload, player)
    if found:
        # 只有原始消息真的带防御之力键时才加（普通竞技场消息保持旧形状）
        opponent["defense_buff"] = defense_buff
    return opponent


def opponents_from_pcap(path, port=8000):
    """读取 pcapng 下行流中的对手阵容消息；帧解码策略与 pcap_pets 一致。

    port 是游戏服务器端口（2026-10-09 起为 8001）。
    """
    with open(path, "rb") as stream:
        data = stream.read()
    messages = []
    for server_stream in server_streams(data, port):
        decoded, _warnings = decode_messages(server_stream)
        messages.extend(message for _start, _end, message in decoded)
    return opponents_from_messages(messages)
