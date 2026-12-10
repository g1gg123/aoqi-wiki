# -*- coding: utf-8 -*-
"""战后审计与翻车归档：audit_last_battle。

口径（见设计规格 §6.1 aoqi_audit_last_battle）：
- 有本地战报 JSON / pcapng 路径时，尝试调用 aoqi_sim 既有重放/诊断能力
  统计 replay_consistency 与 top_discrepancies（复用 battle_report/replay，
  不重造）；调用失败如实写进 notes，不编造数字；
- 没有战报文件时如实返回 status=no_report_file（绝不捏造一致率）；
- expected_win_rate>=0.75 且实战输 → is_upset=True，并落盘翻车归档 JSON
  到 output/maa_agent/upsets/<timestamp>_<id>.json。
"""
import json
import os
import time

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_UPSETS_DIR = os.path.join(REPO_ROOT, "output", "maa_agent", "upsets")

# 翻车阈值（规格定案）：预测胜率不低于 0.75 且实战判负才算翻车归档。
UPSET_WIN_RATE_THRESHOLD = 0.75


def _atomic_write_json(path, data):
    'JSON 原子写盘（同目录临时文件 + os.replace）。'
    directory = os.path.dirname(os.path.abspath(path))
    if directory and not os.path.isdir(directory):
        os.makedirs(directory, exist_ok=True)
    tmp = os.path.join(directory, ".%s.%d.tmp" % (os.path.basename(path), os.getpid()))
    with open(tmp, "w", encoding="utf-8") as stream:
        json.dump(data, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    os.replace(tmp, path)
    return path


def _resolve_report_path(battle_capture_id):
    'battle_capture_id -> (path, kind)；认不出形态返回 (None, None)。'
    if not isinstance(battle_capture_id, str) or not battle_capture_id.strip():
        return None, None
    text = battle_capture_id.strip()
    # 直接路径（相对仓库根或绝对路径）。
    candidates = [text]
    if not os.path.isabs(text):
        candidates.append(os.path.join(REPO_ROOT, text))
    for cand in candidates:
        if os.path.isfile(cand):
            low = cand.lower()
            if low.endswith('.pcapng') or low.endswith('.pcap'):
                return os.path.abspath(cand), 'pcapng'
            return os.path.abspath(cand), 'json'
    # capture/ 下按文件名找。
    capture_dir = os.path.join(REPO_ROOT, 'capture')
    if os.path.isdir(capture_dir):
        base = os.path.basename(text)
        for name in os.listdir(capture_dir):
            if name == base:
                path = os.path.join(capture_dir, name)
                low = path.lower()
                kind = 'pcapng' if low.endswith(('.pcapng', '.pcap')) else 'json'
                return os.path.abspath(path), kind
    return None, None


def _outcome_text(actual_outcome):
    '胜负归一：win/lose 原样，其余（None/未知）返回 None 不猜。'
    if isinstance(actual_outcome, str):
        low = actual_outcome.strip().lower()
        if low in ('win', 'won', '胜利', '胜') :
            return 'win'
        if low in ('lose', 'lost', '失败', '判负', '负') :
            return 'lose'
    return None


def _try_replay_consistency(report_path, kind):
    '尝试用既有重放能力统计一致率；不可用时返回 (None, 说明)。绝不编造。'
    notes = []
    try:
        if kind == 'json':
            with open(report_path, encoding='utf-8') as stream:
                data = json.load(stream)
            if isinstance(data, dict) and ('battles' in data or 'records' in data or 'report' in data):
                notes.append('战报 JSON 已读取；独立重放一致率请走 battle_sim_main replay --compare，本审计只做归档与翻车判定')
                return None, notes
            notes.append('战报 JSON 不是标准战报形态（无 battles/records/report 键），无法走重放')
            return None, notes
        if kind == 'pcapng':
            notes.append('pcapng 战报需先经 battle_report_main 提取战报 JSON 再重放；本审计不直接解包')
            return None, notes
    except Exception as exc:
        notes.append('战报读取失败：%s：%s' % (type(exc).__name__, exc))
        return None, notes
    return None, notes


def audit_last_battle(battle_capture_id=None, expected_win_rate=None, actual_outcome=None,
                      opponent_summary=None, formation_code=None, out_dir=None):
    """战后审计：无战报如实降级；高预测翻车自动归档。

    - battle_capture_id 可以是战报 JSON / pcapng 路径、capture/ 下文件名，
      或任意采集标识字符串（认不出文件时按标识记账，不冒充战报）；
    - expected_win_rate>=0.75 且 actual_outcome 归一为 lose → is_upset=True，
      落盘 output/maa_agent/upsets/<timestamp>_<id>.json 并返回 diff_report_path；
    - replay_consistency：能重放才给数值，不能就 None + notes 说明（绝不捏造）。
    """
    out = {
        "battle_capture_id": battle_capture_id,
        "expected_win_rate": expected_win_rate,
        "actual_outcome": _outcome_text(actual_outcome),
        "opponent_summary": opponent_summary,
        "formation_code": formation_code,
        "status": "no_report_file",
        "replay_consistency": None,
        "top_discrepancies": [],
        "is_upset": False,
        "diff_report_path": None,
        "notes": [],
    }
    report_path, kind = _resolve_report_path(battle_capture_id)
    if report_path:
        out["status"] = "report_found"
        out["report_path"] = report_path
        out["report_kind"] = kind
        consistency, notes = _try_replay_consistency(report_path, kind)
        out["replay_consistency"] = consistency
        out["notes"].extend(notes)
    else:
        if battle_capture_id:
            out["notes"].append(
                "未找到战报文件（标识 %r 不是可读的 JSON/pcapng 路径），一致率不估算" % battle_capture_id)
        else:
            out["notes"].append("未提供 battle_capture_id，没有可审计的战报文件；如实返回 no_report_file")
    # 翻车判定（规格定案口径）。
    exp = expected_win_rate
    if (isinstance(exp, (int, float)) and not isinstance(exp, bool)
            and float(exp) >= UPSET_WIN_RATE_THRESHOLD
            and out["actual_outcome"] == "lose"):
        out["is_upset"] = True
    if out["is_upset"]:
        directory = out_dir or DEFAULT_UPSETS_DIR
        os.makedirs(directory, exist_ok=True)
        stamp = time.strftime("%Y%m%d-%H%M%S", time.localtime())
        safe_id = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_"
                          for ch in str(battle_capture_id or 'unknown'))[:40] or 'unknown'
        path = os.path.join(directory, "%s_%s.json" % (stamp, safe_id))
        payload = dict(out)
        payload["archived_at"] = time.strftime("%Y-%m-%dT%H:%M:%S", time.localtime())
        try:
            _atomic_write_json(path, payload)
            out["diff_report_path"] = os.path.abspath(path)
            out["status"] = "upset_archived"
        except Exception as exc:
            out["notes"].append("翻车归档落盘失败：%s：%s" % (type(exc).__name__, exc))
    return out


__all__ = ['DEFAULT_UPSETS_DIR', 'UPSET_WIN_RATE_THRESHOLD', 'audit_last_battle']
