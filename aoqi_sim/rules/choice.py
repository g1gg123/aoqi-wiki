"""技能选择与气势变化（待研究）。"""


def choose_skill(vigour, skills, rules):
    """气势达到阈值且有超杀时放超杀，否则普攻。"""
    if vigour >= rules["ult_threshold"] and skills["ultimate"]["id"] is not None:
        return "ultimate"
    return "normal"


def vigour_after(vigour, kind, rules):
    if kind == "ultimate":
        cost = rules["ult_cost"]
        return 0 if cost == "all" else max(0, vigour - int(cost))
    return vigour + rules["normal_gain"]
