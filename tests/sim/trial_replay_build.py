"""试用回放测试用的合成战报（不读真实抓包）。"""


def fighter(team, fid, race, slot, name=None, hp=1000, max_hp=1000, vigour=50, shield=0, **flags):
    x, y = slot % 3, slot // 3
    return {"team_id": team, "fighter_id": fid, "race_id": race, "name": name or "单位%s" % fid,
            "hp": hp, "max_hp": max_hp, "vigour": vigour, "position": {"x": x, "y": y},
            "raw": {"shp": shield}, "path": "$/or/team/%d/cts/%s" % (team, fid),
            "identity_flags": {"ias": flags.get("ias"), "ibs": flags.get("ibs"),
                               "ics": flags.get("ics"), "is": None}}


def battle(fighters, actions=None, battle_id="b1"):
    return {"battle_id": battle_id, "fighters": fighters, "actions": actions if actions is not None else [{}]}
