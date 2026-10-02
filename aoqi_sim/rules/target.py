"""单体选目标（待研究）。

格子编号 = y*3 + x（战报坐标）；横排为 x = slot % 3，纵深为 y = slot // 3。
首版假设：优先攻击同横排中纵深最浅的单位；同排没有时，按横排距离、横排编号、纵深依次选。
"""


def row_of(slot):
    return slot % 3


def depth_of(slot):
    return slot // 3


def pick_single(attacker_slot, enemies):
    """enemies：[(uid, slot)]，只含可被攻击的存活单位。没有时返回 None。"""
    if not enemies:
        return None
    r = row_of(attacker_slot)
    return min(enemies, key=lambda e: (abs(row_of(e[1]) - r), row_of(e[1]), depth_of(e[1]), e[0]))[0]


def pick_with_status(slot, enemies, focus, hidden):
    visible = [enemy for enemy in enemies if enemy[0] not in hidden]
    candidates = visible or enemies
    focused = [enemy for enemy in candidates if enemy[0] in focus]
    return pick_single(slot, focused or candidates)
