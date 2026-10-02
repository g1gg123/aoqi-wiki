"""输入来源 → BattleInput：战报、阵型代码 + 背包导出、保存的敌方阵容。"""
import copy
import json

from .damage import skill_multiplier
from .model import DEFAULT_SCENE, PANEL_KEYS, uid_of
from .sources import _skill_desc, apply_swaps, enemy_panels, hero_bonus, panel_from_raw, team_heroes


def slot_from_xy(x, y):
    """战报坐标 → 格子编号。用灵初路因加德第三阵核对：布阵 ps 第 n 项的单位坐标满足 n = y*3 + x。"""
    return int(y) * 3 + int(x)


def _first_int(value):
    try:
        return int(str(value).split(",")[0])
    except (TypeError, ValueError):
        return None


def skill_entry(src, sid):
    """技能 ID（可能是逗号分隔的列表，取第一个）→ {"id", "multiplier"}；倍率读不出时为 None。"""
    sid = None if sid in (None, "", 0, "0") else _first_int(sid)
    if sid is None:
        return {"id": None, "multiplier": None}
    return {"id": sid, "multiplier": skill_multiplier(_skill_desc(src, sid))}


def hero_entry(src, sid):
    if not sid:
        return None
    bonus = hero_bonus(_skill_desc(src, sid))
    if bonus is None:
        return {"skill_id": int(sid), "stats": 0, "hp": 0, "damage_up": None, "damage_taken_down": None,
                "parsed": False}
    return {"skill_id": int(sid), "stats": bonus["stats"], "hp": bonus["hp"], "damage_up": bonus["damage_up"],
            "damage_taken_down": bonus["damage_taken_down"], "parsed": True}


def _panel_keys(panel):
    return {k: panel[k] for k in PANEL_KEYS if k in panel}


def _scene(scene):
    sc = copy.deepcopy(DEFAULT_SCENE)
    sc.update(scene or {})
    return sc


def from_report(src, battle, raws, swaps=(), formation_id=None, enemy_panel_overrides=None, scene=None):
    """战报 → BattleInput。开战值（生命、气势、灵盾）直接取自战报；面板：我方按背包编码重算（可替换星神），
    敌方取布阵模板（formation_id）或用户提供的面板，都没有时为 None。战报不含契约/召唤关系。"""
    warnings = []
    enemies = {}
    if formation_id:
        enemies, _, w = enemy_panels(src, formation_id)
        warnings += w
    overrides = enemy_panel_overrides or {}
    units = []
    for f in battle.get("fighters") or []:
        team, fid = f["team_id"], f["fighter_id"]
        raw = f.get("raw") or {}
        panel = None
        if team == 0 and fid in raws:
            p, w = panel_from_raw(src, apply_swaps(raws[fid], swaps))
            warnings += ["我方 %s：%s" % (fid, x) for x in w]
            panel = _panel_keys(p)
        elif team == 1 and fid in enemies:
            panel = _panel_keys(enemies[fid]["panel"])
        elif team == 1 and str(fid) in overrides:
            panel = dict(overrides[str(fid)])
        if panel is None:
            warnings.append("队 %d 单位 %s（%s）没有面板，涉及它的伤害将标记为不支持" % (team, fid, f.get("name")))
        units.append({
            "uid": uid_of(team, fid), "team": team, "fighter_id": fid, "race_id": f.get("race_id"),
            "name": f.get("name") or "", "slot": slot_from_xy(f["position"]["x"], f["position"]["y"]),
            "panel": panel,
            "skills": {"normal": skill_entry(src, raw.get("nskill")), "ultimate": skill_entry(src, raw.get("uskills"))},
            "relation": None, "plugins": [], "tags": [],
            "initial": {"max_hp": f.get("max_hp"), "hp": f.get("hp"), "vigour": f.get("vigour"),
                        "shield": raw.get("shp") or 0},
        })
    heroes = {"0": None, "1": None}
    for team, sid in team_heroes(battle).items():
        heroes[str(team)] = hero_entry(src, sid)
    return {"version": 1, "units": units, "heroes": heroes, "scene": _scene(scene),
            "sources": {"kind": "report", "battle_id": battle.get("battle_id"), "formation_id": formation_id,
                        "note": "战报不含契约/召唤关系，relation 留空"}}, warnings


def lineup_from_input(inp):
    """从战斗输入中取出敌方阵容（队伍 1），用于同一关反复推演。"""
    return {"version": 1, "units": [copy.deepcopy(u) for u in inp["units"] if u["team"] == 1],
            "hero": copy.deepcopy(inp["heroes"].get("1")), "sources": copy.deepcopy(inp.get("sources", {}))}


def save_lineup(path, lineup):
    with open(path, "w", encoding="utf-8") as stream:
        json.dump(lineup, stream, ensure_ascii=False, indent=2)


def load_lineup(path):
    with open(path, encoding="utf-8-sig") as stream:
        data = json.load(stream)
    if not isinstance(data, dict) or data.get("version") != 1 or not isinstance(data.get("units"), list):
        raise ValueError("敌方阵容文件格式不对：%s" % path)
    if any(not isinstance(u, dict) or u.get("team") != 1 for u in data["units"]):
        raise ValueError("敌方阵容只能包含队伍 1 的单位：%s" % path)
    return data
