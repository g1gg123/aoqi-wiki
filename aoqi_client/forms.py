# -*- coding: utf-8 -*-
"""特殊精灵的「自由切换形态」表：官方 `MultipleFormPetConfig.FORM_CONF`。

游戏里有些精灵能在战前自由切换形态（我自不休、双生龙尊、解神、弥梦离、正理…），切换后技能/属性不同。
官方把「哪些 raceId 是同一只精灵的不同形态」写在 `multipleformpet/multipleformpetservice` 的
`MultipleFormPetConfig.FORM_CONF`：一个列表，每项是一组 raceId（2–4 个），同组即同一只的形态。

客户端语义（反汇编 `MultipleFormPetController`）：`selectTarget` 取组内下一个（循环）；
切换协议 `1020_1_0 {pi, ti}`；这是**战前/背包侧**操作，**战报里不发生**（战斗内变身是另一套：
`SkillNumUnitType` 的 t=1/t=6，与这张表无关，真实战报 39 种变身对里 0 种涉及 FORM_CONF）。

`FORM_CONF` 的元素是 `MultipleFormPetFormDefine` 构造函数调用，本仓库的 AVM 求值器把它还原成
`Call(name="MultipleFormPetFormDefine", args=[[raceId, ...]])`，组内 raceId 在 `args[0]`。
"""
from .avm import evaluate_cinit
from .extract import _classes

FORM_CLASS = "MultipleFormPetConfig"
FORM_FIELD = "FORM_CONF"


def load_form_conf(multipleformpet_swf):
    """`MultipleFormPetService` SWF → `[[raceId, ...], ...]`（组与组内顺序都保持官方顺序）。

    解析失败抛 `ValueError`（中文原因），由 `sources._optional_table` 记成「解析失败」而不是静默当空表。
    """
    for abc, name, info in _classes(multipleformpet_swf):
        if name != FORM_CLASS:
            continue
        values = evaluate_cinit(abc, info["cinit"])
        raw = values.get(FORM_FIELD)
        if raw is None:
            raise ValueError("%s 中没有 %s" % (FORM_CLASS, FORM_FIELD))
        if not isinstance(raw, (list, tuple)):
            raise ValueError("%s.%s 不是列表：%r" % (FORM_CLASS, FORM_FIELD, type(raw).__name__))
        groups = []
        for item in raw:
            args = getattr(item, "args", None)
            if not args or not isinstance(args[0], (list, tuple)):
                raise ValueError("%s 的组结构不认识：%r" % (FORM_FIELD, item))
            members = [int(race) for race in args[0]]
            if len(members) < 2:
                raise ValueError("%s 的组少于 2 个 raceId：%r" % (FORM_FIELD, members))
            groups.append(members)
        return groups
    raise ValueError("MultipleFormPetService 中没有 %s" % FORM_CLASS)
