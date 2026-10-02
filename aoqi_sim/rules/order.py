"""小回合内的出手顺序与先手方（待研究，见设计文档 3.3）。"""


def side_order(units, rule):
    """units：一方可出手单位（有 uid/slot/speed 属性）。返回 uid 列表。"""
    if rule == "speed":
        key = lambda u: (-(u.speed or 0), u.slot, u.uid)
    else:
        key = lambda u: (u.slot, u.uid)
    return [u.uid for u in sorted(units, key=key)]


def first_side(speed_sum, rule, challenger):
    """speed_sum：{阵营: 全员速度}。相等时挑战方先手。"""
    if rule == "challenger":
        return challenger
    a, b = speed_sum.get(0, 0), speed_sum.get(1, 0)
    if a == b:
        return challenger
    return 0 if a > b else 1
