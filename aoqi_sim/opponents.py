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
        records = {}
        for record in player.get("cl") or []:
            if not isinstance(record, dict) or isinstance(record.get("id"), bool):
                continue
            try:
                fighter_id = int(record.get("id"))
            except (TypeError, ValueError):
                continue
            records[fighter_id] = record
        cf = player.get("cf")
        opponents[uid] = {"uid": uid, "name": player.get("n") or "", "cf": cf if isinstance(cf, dict) else {},
                           "records": records}
    return opponents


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
