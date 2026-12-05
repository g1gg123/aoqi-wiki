"""开战初始化：把精灵面板换算成战斗开始时的生命上限、生命和气势，并与初始单位对账。

计算示例（合成数值）：
    初始生命上限 = floor(floor(面板生命 × (1 + 关卡生命加成)) × (1 + 天命技生命加成)) + 英雄技生命
例如：floor(3,938,182 × 3 × 1.6) + 50,000 = 18,953,273。
不同加成来源的适用范围需按具体样本另行验证。
"""
import math
import re

from .skills import split_clauses

BASE_VIGOUR = 50

# 关卡布阵 buff 编码「效果ID:层数:参数」。只登记有关卡说明文字对应的编号。
STAGE_BUFFS = {
    40121: ("生命上限率", 0.01),   # 敌阵生命上限提升 200%（已用初始生命核对）
    40130: ("双防降低定值", 1),    # BufferDescConfigXML「通用-双防降低固定值」；战报开战 bfs 出现，数值未核对
    40110: ("暴击率", 0.01),       # 暴击率提升 80%（仅关卡说明，未核对）
    40111: ("防暴率", 0.01),       # 防暴率提升 30%（仅关卡说明，未核对）
}

_HERO = re.compile(r"超物攻、超魔攻、超物防、超魔防、生命值提升(\d+)点")
# 另一种写法：「增加全属性25000点、生命50000点」。神运死令实测全属性不计入生命，生命只加后者。
_HERO_ALL = re.compile(r"增加全属性(\d+)点、生命(\d+)点")
_HERO_RATES = re.compile(r"伤害提升(\d+)%，受伤(?:降低|减少)(\d+)%")
# 官方写法有「生命值和生命上限」「生命值和生命值上限」「生命值与生命上限」「生命和生命值上限」等
_LEGEND_HP = re.compile(r"生命值?[和与]生命值?上限提升(\d+)%")


def parse_stage_buffs(code):
    """'40121:1:200#40110:1:80' → ({效果名: 数值}, [未登记的原始片段])。"""
    effects, unknown = {}, []
    for part in (code or "").split("#"):
        if not part:
            continue
        try:
            bid, _, arg = part.split(":")
            bid, arg = int(bid), float(arg)
        except ValueError:
            unknown.append(part)
            continue
        if bid in STAGE_BUFFS:
            name, scale = STAGE_BUFFS[bid]
            effects[name] = effects.get(name, 0) + arg * scale
        else:
            unknown.append(part)
    return effects, unknown


def hero_bonus(desc):
    """英雄技「属性效果」：返回 {四项超属性定值 stats, 生命定值 hp, 伤害提升, 受伤降低}，读不出时返回 None。"""
    m = _HERO.search(desc or "")
    a = _HERO_ALL.search(desc or "")
    if m:
        out = {"stats": int(m.group(1)), "hp": int(m.group(1))}
    elif a:
        out = {"stats": int(a.group(1)), "hp": int(a.group(2))}
    else:
        return None
    out.update({"damage_up": None, "damage_taken_down": None})
    r = _HERO_RATES.search(desc or "")
    if r:
        out["damage_up"], out["damage_taken_down"] = int(r.group(1)) / 100, int(r.group(2)) / 100
    return out


# 书灵（被吞噬的伙伴精灵）带来的生命上限倍率：{(主体本体 raceId, 书灵本体 raceId): 比例}。
# 灵初薄伽丘（6764 系）吞噬塔梨（7346 系）时生命 +50%（用户说明；刷关 7 场敌我双方核对：
# 开战生命上限 = floor(floor(floor(面板 × 1.5) × (1+关卡)) × (1+天命)) + 英雄技，见 initial_state）。
# 开战灵盾「100%基础生命值上限」仍按原面板，所以不改基础生命；[强化受伤降低]由携带运行时安装。
COMPANION_HP_RATES = {(6764, 7346): 0.5}
COMPANION_NAMES = {7346: "塔梨"}


def companion_hp_rate(owner_base, companion_base):
    """主体与书灵的本体 raceId → 生命上限加成比例，没有书灵或不在表中时为 0。"""
    if owner_base is None or companion_base is None:
        return 0.0
    return COMPANION_HP_RATES.get((int(owner_base), int(companion_base)), 0.0)


def legend_hp_rate(desc):
    """天命技中常驻的「生命值和生命上限提升 x%」比例，没有则为 0。

    只取「拥有……」子句或整句就是这一项的子句；带时机或条件的（「第1个大回合开始时获得…」
    「进入战斗时，若…则获得…」）不是开战生命的一部分。
    """
    for clause in split_clauses(desc):
        m = _LEGEND_HP.search(clause)
        if m and (clause.startswith("拥有") or m.group(0) == clause):
            return int(m.group(1)) / 100
    return 0.0


# 属性阈值奖励（formationservice 的 LingChuSkillSulingConfig，id=11 防暴率）：
# 「进入战斗时，防暴率≥200%，则获得生命值与生命上限提升25%」。刷关 7 场我方 7 只面板防暴率 218% 全部精确命中，
# 其余最高 194% 均未触发；敌方模板 194% + 关卡 buff 30% 也未触发，所以按养成面板防暴率判断，不含关卡加成。
# 同一配置里其他属性也有阈值效果（如暴击率），尚未建模。
ANTI_CRIT_HP_THRESHOLD = 2.0
ANTI_CRIT_HP_RATE = 0.25


def initial_state(panel, stage_hp_rate=0.0, legend_rate=0.0, hero_hp=0, hero_stats=None, book_rate=0.0,
                  post_rate_hp=0):
    """面板 → 开战时的生命上限、生命、气势与四项超属性。hero_stats 缺省时与 hero_hp 相同。

    顺序：书灵（乘在面板上；再无世间·薄伽丘 floor(floor(4053101×1.5)×3)+50000=18288953，先乘关卡会多 1）
    → 关卡 → 天命技 → 英雄技定值 → 面板防暴率≥200% 时 ×1.25（加在英雄技之后，向下取整）
    → 最后再加上**不参与** ×1.25 的定值生命 post_rate_hp（超级英雄/龙尊 5 万）。

    post_rate_hp 是 2026-12-05 战报钉死的口径（bi_44822489160 五只单位逐只精确到个位）：防暴率 25%
    只作用在「面板 × 天命 + 英雄技定值」上，超级英雄（7580）的 5 万定值在 ×1.25 **之后**再加。
    旧公式把 super_hp 与 hero_hp 合并后一起乘，防暴率 ≥200% 的单位每只恰好多 12,500
    （= 50,000 × 0.25）。默认 0 时与旧行为逐位相同。
    """
    hero_stats = hero_hp if hero_stats is None else hero_stats
    base = math.floor(panel["生命"] * (1 + book_rate)) if book_rate else panel["生命"]
    max_hp = math.floor(math.floor(base * (1 + stage_hp_rate)) * (1 + legend_rate)) + hero_hp
    if (panel.get("防暴率") or 0) >= ANTI_CRIT_HP_THRESHOLD - 1e-9:
        max_hp = math.floor(max_hp * (1 + ANTI_CRIT_HP_RATE))
    max_hp += int(post_rate_hp or 0)
    return {"max_hp": max_hp, "hp": max_hp,
            "vigour": BASE_VIGOUR + int(panel.get("起始气势", 0)),
            "stats": {k: panel[k] + hero_stats for k in ("超物攻", "超魔攻", "超物防", "超魔防")}}


def reconcile(expected, fighters):
    """expected: {(队伍, 单位ID): 预期状态}；fighters: 战报初始单位列表。

    返回 (行列表, 汇总)。只比较生命上限、生命、气势；初始灵盾值单独列出，不判定。
    """
    rows = []
    seen = set()
    for f in fighters:
        key = (f["team_id"], f["fighter_id"])
        seen.add(key)
        exp = expected.get(key)
        row = {"team_id": key[0], "fighter_id": key[1], "race_id": f.get("race_id"),
               "name": f.get("name"), "reported": {"max_hp": f.get("max_hp"), "hp": f.get("hp"),
                                                   "vigour": f.get("vigour"),
                                                   "shp": (f.get("raw") or {}).get("shp")}}
        if exp is None:
            row["status"] = "missing_input"
        else:
            row["expected"] = {k: exp[k] for k in ("max_hp", "hp", "vigour")}
            diffs = {k: exp[k] - _num(f.get(k)) for k in ("max_hp", "hp", "vigour")
                     if _num(f.get(k)) is not None and exp[k] != _num(f.get(k))}
            row["status"] = "match" if not diffs else "mismatch"
            if diffs:
                row["diff"] = diffs
            if exp.get("notes"):
                row["notes"] = exp["notes"]
        rows.append(row)
    extra = sorted(k for k in expected if k not in seen)
    counts = {}
    for r in rows:
        counts[r["status"]] = counts.get(r["status"], 0) + 1
    return rows, {"counts": counts, "unreported_inputs": [list(k) for k in extra],
                  "all_match": bool(rows) and counts.get("match", 0) == len(rows) and not extra}


def _num(v):
    if v is None:
        return None
    return int(v) if float(v).is_integer() else float(v)
