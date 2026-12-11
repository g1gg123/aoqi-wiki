# -*- coding: utf-8 -*-
"""战报读取与研究名校验。"""
import json
import re

from aoqi_client.battle_report import inspect_messages, inspect_pcap
from aoqi_client.pcap import PcapError

PCAPNG_MAGIC = b"\x0a\x0d\x0d\x0a"
# 首字符不许是「_」：列表跳过 _ 开头的目录（_staging 暂存）
NAME_RE = re.compile(r"^[一-龥A-Za-z0-9-][一-龥A-Za-z0-9_-]{0,59}$")


def read_report(name, data, ports=(8000, 8001), skill_execute=None):
    """读取战报文件（pcapng 或 JSON），返回检查结果与可选场次列表。"""
    if isinstance(data, (bytes, bytearray)) and data.startswith(PCAPNG_MAGIC):
        inspection = None
        for port in ports:
            try:
                inspection = inspect_pcap(data, port=port, skill_execute=skill_execute)
            except (PcapError, Exception) as exc:
                return {"name": name, "error": str(exc), "inspection": None, "battles": []}
            if inspection.get("status") == "found":
                break
        else:
            ports_text = "、".join(str(p) for p in ports)
            return {
                "name": name,
                "error": "抓包里没有找到战报（已试端口 %s）" % ports_text,
                "inspection": inspection,
                "battles": [],
            }
    else:
        raw_bytes = bytes(data) if isinstance(data, (bytes, bytearray)) else str(data).encode("utf-8")
        if raw_bytes.startswith(b"\xef\xbb\xbf"):
            try:
                text = raw_bytes.decode("utf-8-sig")
            except UnicodeDecodeError:
                return {"name": name, "error": "文件编码不支持（只支持 UTF-8 / UTF-16 带 BOM）",
                        "inspection": None, "battles": []}
        elif raw_bytes.startswith(b"\xff\xfe") or raw_bytes.startswith(b"\xfe\xff"):
            try:
                text = raw_bytes.decode("utf-16")
            except UnicodeDecodeError:
                return {"name": name, "error": "文件编码不支持（只支持 UTF-8 / UTF-16 带 BOM）",
                        "inspection": None, "battles": []}
        else:
            try:
                text = raw_bytes.decode("utf-8")
            except UnicodeDecodeError:
                return {"name": name, "error": "文件编码不支持（只支持 UTF-8 / UTF-16 带 BOM）",
                        "inspection": None, "battles": []}

        try:
            obj = json.loads(text)
        except Exception as exc:
            return {"name": name, "error": "不是合法的 JSON：%s" % exc, "inspection": None, "battles": []}

        messages = obj if isinstance(obj, list) else [obj]
        inspection = inspect_messages(messages, skill_execute=skill_execute)

    if inspection.get("status") != "found":
        return {"name": name, "error": "没有找到战报", "inspection": inspection, "battles": []}

    battles = []
    for idx, b in enumerate(inspection.get("battles") or [], 1):
        fighters = b.get("fighters") or []
        actions = b.get("actions") or []
        selectable = True
        reason = None
        if inspection.get("capture_complete") is False:
            selectable = False
            reason = "抓包不完整"
        elif not fighters or not actions:
            selectable = False
            reason = "战报缺少初始单位或行动记录"
        battles.append({
            "index": idx,
            "battle_id": b.get("battle_id"),
            "units": len(fighters),
            "records": len(actions),
            "selectable": selectable,
            "reason": reason,
        })

    return {"name": name, "error": None, "inspection": inspection, "battles": battles}
