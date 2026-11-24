"""从服务器消息与 pcapng 中读取竞技场、排位赛对手阵容。"""
from aoqi_client.gamemsg import decode_messages
from aoqi_client.pcap import server_streams

# 竞技场查看对手 16_24_F、排位赛查看对手 16_6_11：p 的结构相同（cf 阵容、cl 精灵原始记录）
OPPONENT_COMMANDS = ("16_24_F", "16_6_11")


def opponents_from_messages(messages):
    """解析对手阵容消息（OPPONENT_COMMANDS），按玩家 UID 保留最后一条阵容。"""
    opponents = {}
    for message in messages or []:
        if not isinstance(message, dict) or message.get("_cmd") not in OPPONENT_COMMANDS:
            continue
        player = message.get("p")
        if not isinstance(player, dict):
            continue
        uid = player.get("uid")
        if isinstance(uid, bool):
            continue
        try:
            uid = int(uid)
        except (TypeError, ValueError):
            continue
        records = _records_of(player.get("cl"))
        cf = player.get("cf")
        opponents[uid] = {"uid": uid, "name": player.get("n") or "", "cf": cf if isinstance(cf, dict) else {},
                           "records": records}
    return opponents


def _records_of(records):
    """`cl[]` → `{实例 id: 记录}`（id 转不了整数的跳过）。"""
    out = {}
    for record in records or []:
        if not isinstance(record, dict) or isinstance(record.get("id"), bool):
            continue
        try:
            fighter_id = int(record.get("id"))
        except (TypeError, ValueError):
            continue
        out[fighter_id] = record
    return out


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

    接受两种形状：

    - `{"uid", "name", "cf", "cl"}`（实时对手快照拼出来的，或试用模拟器前端直接塞的）；
    - 完整消息 `{"_cmd": "16_24_F", "p": {...}}`（`p` 缺省时就当消息本身就是玩家对象）。

    非法（不是对象、没有可用的 uid、cf/cl 形状不对）抛 `ValueError`（调用方转成中文 400）。
    与 `opponents_from_messages()` 的区别：那个是「扫一批消息、按 uid 保留最后一条」，
    这个只认单条对手、失败要报错（供 `right.pvp.message` 直接使用）。

    排位守阵的防御之力（`16_6_2` **消息顶层**的 `bi`，与 `p` 并列）会原样带进返回体的
    `defense_buff`：真实消息里 `bi` 可能是字符串 `"25"` 或浮点 `25.0`，按 `live._as_int`
    同一口径归一成整数；缺失、null、0（没有防御之力）与无法识别的值都记 None。
    实时快照/前端还会直接给 `defense_buff` 或 `buff_id`，同样接受（优先级 `bi` > `defense_buff` > `buff_id`）。
    没有这些键时返回体**不新增** `defense_buff`，普通竞技场消息的形状与旧版本完全一致。
    """
    if not isinstance(payload, dict):
        raise ValueError("对手消息应为对象（{uid, name, cf, cl} 或 {_cmd, p}）")
    player = payload.get("p")
    if not isinstance(player, dict):
        player = payload
    uid = player.get("uid")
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
    opponent = {"uid": uid, "name": name, "cf": formation, "records": _records_of(records)}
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
