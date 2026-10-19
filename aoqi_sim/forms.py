# -*- coding: utf-8 -*-
"""形态（自由切换）的展示元数据与纯函数。

**分组不在这里猜**：哪些 raceId 是同一只精灵的不同形态，一律读官方的
`MultipleFormPetConfig.FORM_CONF`（`aoqi_client.forms.load_form_conf` → `src["form_groups"]`）。

官方数据里**没有形态名**，这里按下列依据登记（每条都能在图鉴里复核；没登记的组回落「形态 N」）：

- 我自不休 6576/6581/6586/6591 → 空/诛/降/劫：天命技名「灵初不休·空/诛/降/劫天命技」
- 双生龙尊 7237/7238 → 白/黑：天命技名「灵初双生圣龙·白/黑天命技」（7237 天刑圣裁、7238 天刑罪裁）
- 解神 7545/7546 → 赤/亦：天命技名「灵初解神·赤/亦天命技」
- 弥梦离 6531/6532 → 忆梦/洄梦：本体名「溯游忆梦 / 溯游洄梦」（天命技同名）
- 正理 6862/6868 → 无终/无尽：本体名「无终轮回 / 无尽轮回」

同组形态的技能/属性/种族值都按 raceId 各自成立；模拟器的面板、技能、专属插件本来就按 raceId 装配，
所以「切换形态 = 换 raceId」，后端装配链不需要额外改。
"""
# 形态名（组内短标签，显示在布阵格徽标里）；依据见模块说明
FORM_LABELS = {
    6576: "空", 6581: "诛", 6586: "降", 6591: "劫",
    7237: "白", 7238: "黑",
    7545: "赤", 7546: "亦",
    6531: "忆梦", 6532: "洄梦",
    6862: "无终", 6868: "无尽",
}

# 形态名的官方依据（测试与文档用；不参与显示）
FORM_LABEL_EVIDENCE = {
    6576: "天命技「灵初不休·空天命技」",
    6581: "天命技「灵初不休·诛天命技」",
    6586: "天命技「灵初不休·降天命技」",
    6591: "天命技「灵初不休·劫天命技」",
    7237: "天命技「灵初双生圣龙·白天命技」（天刑圣裁·龙尊）",
    7238: "天命技「灵初双生圣龙·黑天命技」（天刑罪裁·龙尊）",
    7545: "天命技「灵初解神·赤天命技」",
    7546: "天命技「灵初解神·亦天命技」",
    6531: "本体名「溯游忆梦·弥梦离」（两个形态的天命技同名）",
    6532: "本体名「溯游洄梦·弥梦离」（两个形态的天命技同名）",
    6862: "本体名「无终轮回·正理」",
    6868: "本体名「无尽轮回·正理」",
}


def build_index(groups):
    """官方分组 → `{raceId: group_index}`；同一 race 出现在多组时以**第一组**为准（官方数据无重复）。

    `groups` 是 `[[raceId, ...], ...]`（`src["form_groups"]`）；`None`/空表返回空 dict。
    """
    index = {}
    for position, members in enumerate(groups or []):
        for race in members:
            index.setdefault(int(race), position)
    return index


def group_of(race, groups):
    """raceId 所在形态组的成员列表（保持官方顺序）；不在任何组 → `None`。"""
    position = build_index(groups).get(int(race))
    if position is None:
        return None
    return [int(member) for member in groups[position]]


def form_label(race, groups):
    """raceId 的形态名：登记过用官方依据的短名，否则「形态 N」；不在任何组 → `None`。"""
    members = group_of(race, groups)
    if members is None:
        return None
    number = members.index(int(race)) + 1
    return FORM_LABELS.get(int(race)) or ("形态 %d" % number)


def forms_of(race, groups):
    """raceId 的全部可选形态（组内顺序）：`[{race_id, label, index, total}]`；单形态/不在组里 → `[]`。

    `index` 是 1 基序号，`total` 是组内形态数；布阵格徽标与单位设置下拉都用这份。
    """
    members = group_of(race, groups)
    if members is None or len(members) < 2:
        return []
    return [{"race_id": member, "label": form_label(member, groups),
             "index": position + 1, "total": len(members)}
            for position, member in enumerate(members)]


def form_identity(race, groups):
    """raceId 的形态组身份（组内最小 raceId，用作「同一本体」去重键）；不在任何组 → `None`。"""
    members = group_of(race, groups)
    if members is None:
        return None
    return min(members)
