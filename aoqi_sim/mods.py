"""状态携带的属性修正：限时的增减伤状态随状态到期失效，读取时按状态汇总。

状态的 params.value 是词条参数（如 [受伤降低·30%] → 0.3），修正值 = value × 层数；
同名状态的合计先截到官方词条写明的上限，再加到对应修正项。上限是否与英雄技、常驻加成
合并计算尚未验证（见 rules.RULE_STATUS「状态修正」）。
"""

# 状态名 → ((修正项, 符号), ...)
STATUS_MODS = {
    "伤害提升": (("伤害提升", 1),),
    "受伤降低": (("受伤减少", 1),),
    "受伤提升": (("受伤减少", -1),),
    "暴伤提升": (("暴伤提升", 1),),
    "元素活化": (("伤害提升", 1), ("受伤减少", 1)),
}
FIXED_VALUES = {"元素活化": 0.1}              # 官方词条：伤害提升 10%，受伤减少 10%
CAPS = {"伤害提升": 1.5, "受伤降低": 0.6, "受伤提升": 1.5}   # 官方词条说明中的上限


def status_mods(statuses):
    """一组状态 → {修正项: 合计值}。"""
    out = {}
    for s in statuses:
        spec = STATUS_MODS.get(s.name)
        if spec is None:
            continue
        value = FIXED_VALUES.get(s.name, s.params.get("value") or 0) * s.stacks
        cap = CAPS.get(s.name)
        if cap is not None:
            value = min(value, cap)
        for key, sign in spec:
            out[key] = out.get(key, 0.0) + sign * value
    return out
