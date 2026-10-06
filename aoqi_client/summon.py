"""召唤图鉴：哪些召唤师能召唤（契约）哪些精灵。

数据来自 PetDataService 的 SummonConfig.POWER_COEFFS：键「主精灵_契约精灵」，两边都可以用 # 列出多个 raceId
（按 SummonConfig.getPowerCoeffs 交叉展开），值是召唤后的战力系数；配置里有正系数的配对即可召唤，
没有的配对客户端返回 0（2026-10-06 核对：7397 只能被 7532、5962 召唤，伊西多 6694 不能召唤 7397）。
皮肤沿图鉴 groupRaceId 链归到本体。
"""
from .avm import evaluate_cinit
from .extract import _classes

SUMMON_CLASS = "SummonConfig"
SUMMON_FIELD = "POWER_COEFFS"


def load_power_coeffs(petdataservice_swf):
    """PetDataService SWF → 原始配置 {"主_契约": "系数"}。"""
    for abc, name, info in _classes(petdataservice_swf):
        if name == SUMMON_CLASS:
            table = evaluate_cinit(abc, info["cinit"]).get(SUMMON_FIELD)
            if isinstance(table, dict):
                return table
    raise ValueError("PetDataService 中没有 %s.%s" % (SUMMON_CLASS, SUMMON_FIELD))


def expand_pairs(raw):
    """原始配置 → {(主 raceId, 契约 raceId): 系数}；同一配对出现多次取最后一次（与客户端按键覆盖一致）。"""
    pairs = {}
    for key, value in raw.items():
        left, sep, right = str(key).partition("_")
        if not sep:
            raise ValueError("召唤配置键格式不对：%r" % key)
        coeff = float(value)
        for main in left.split("#"):
            for contract in right.split("#"):
                if main.strip() and contract.strip():
                    pairs[(int(main), int(contract))] = coeff
    return pairs


def base_race(race_id, dictionary):
    """沿 groupRaceId 链走到本体；图鉴里没有的 raceId 原样返回。"""
    seen = set()
    current = race_id
    while current not in seen:
        seen.add(current)
        pet = dictionary.get(str(current)) or {}
        parent = int(pet.get("groupRaceId") or 0)
        if not parent:
            return current
        current = parent
    return current


def build_atlas(raw, dictionary):
    """返回 {"summoners": {本体: {契约本体: 系数}}, "contracts": {契约本体: {本体: 系数}}, "raw_count", "pair_count"}。

    只收正系数配对；皮肤归到本体后同一本体对出现多个系数时取最大值。
    """
    pairs = expand_pairs(raw)
    summoners, contracts = {}, {}
    for (main, contract), coeff in pairs.items():
        if coeff <= 0:
            continue
        m, c = base_race(main, dictionary), base_race(contract, dictionary)
        row = summoners.setdefault(m, {})
        row[c] = max(row.get(c, 0.0), coeff)
        back = contracts.setdefault(c, {})
        back[m] = max(back.get(m, 0.0), coeff)
    return {"summoners": summoners, "contracts": contracts, "raw_count": len(raw),
            "pair_count": sum(1 for v in pairs.values() if v > 0)}


def _name(race_id, dictionary):
    pet = dictionary.get(str(race_id)) or {}
    return pet.get("orgName") or pet.get("name") or "（图鉴无此 raceId）"


def _format_coeff(value):
    return ("%g" % value)


def _grouped(items, dictionary):
    """{raceId: 系数} → 「系数 1：7397 名称、…；系数 0.4：…」，系数从高到低，raceId 从新到旧。"""
    by_coeff = {}
    for race_id, coeff in items.items():
        by_coeff.setdefault(coeff, []).append(race_id)
    parts = []
    for coeff in sorted(by_coeff, reverse=True):
        names = "、".join("%d %s" % (r, _name(r, dictionary)) for r in sorted(by_coeff[coeff], reverse=True))
        parts.append("系数 %s：%s" % (_format_coeff(coeff), names))
    return "；".join(parts)


def render_markdown(atlas, dictionary, source):
    """召唤图鉴 → Markdown 文本（召唤师从新到旧；另附按契约精灵反查）。"""
    lines = ["# 召唤图鉴", "",
             "> 由 `summon_main.py` 生成，请勿手改。数据：%s 的 `%s.%s`。" % (source, SUMMON_CLASS, SUMMON_FIELD),
             "> 原始配置 %d 条，展开后正系数配对 %d 个；皮肤已按图鉴 groupRaceId 归到本体，"
             "共 %d 位召唤师、%d 种契约精灵。" % (atlas["raw_count"], atlas["pair_count"],
                                         len(atlas["summoners"]), len(atlas["contracts"])),
             "> 系数是召唤后契约精灵的战力系数；配置里没有的组合不能召唤。", "",
             "## 按召唤师", ""]
    for main in sorted(atlas["summoners"], reverse=True):
        lines.append("- **%d %s**（%d 种）：%s" % (main, _name(main, dictionary), len(atlas["summoners"][main]),
                                                _grouped(atlas["summoners"][main], dictionary)))
    lines += ["", "## 按契约精灵反查（可被谁召唤）", ""]
    for contract in sorted(atlas["contracts"], reverse=True):
        lines.append("- **%d %s**：%s" % (contract, _name(contract, dictionary),
                                         _grouped(atlas["contracts"][contract], dictionary)))
    return "\n".join(lines) + "\n"
