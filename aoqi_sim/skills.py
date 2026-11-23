"""官方技能描述 → 攻击骨架 + 未建模子句（只用于装配与统计，不参与执行）。"""
import re


_ATTACK = re.compile(r"攻击(\d+)位精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害")
# 「攻击1横排2位精灵，造成100%攻击伤害」（星格 6802 普攻）：没有「合计」，每位各按该倍率结算
_ATTACK_ROW_COUNT = re.compile(r"攻击1横排(\d+)位精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害")
# 「攻击1纵列精灵，造成150%攻击伤害」（茜茜 7156 超杀）：没有「合计」，每位各按该倍率结算
_ATTACK_COLUMN = re.compile(r"攻击1纵列精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害")
# 「攻击生命值最少的2位存活精灵，造成220%攻击伤害」（正理 6862 超杀）：没有「合计」，每位各按该倍率结算
_ATTACK_LOWEST_HEALTH = re.compile(r"攻击生命值最少的(\d+)位存活精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害")
# 「连续出手2次，攻击1位精灵，造成100%攻击伤害」（次元龙 6847 普攻）：
# 同一次出手里对同一选目标规则执行 N 次攻击（出手前/出手结算后各只触发一次），见 Engine._execute 的 repeat
_REPEAT_PREFIX = re.compile(r"^连续出手(\d+)次，")
# 带选目标规则的单体攻击；括号里的说明不属于攻击骨架，留给后续子句处理。
_TARGET_RULE_ATTACK = re.compile(
    r"(?P<phrase>(?:攻击目标所在横排最后(?P<last_count>\d+)位精灵"
    r"|攻击敌阵最后(?P<last_enemy_count>\d+)位精灵"
    r"|攻击各横排最靠前的敌人"
    r"|(?:优先)?攻击敌阵极限战斗力(?P<power_kind>最高|最低)(?:的)?(?P<power_count>\d+)位精灵"
    r"|攻击目标身后且相邻(?P<behind_count>\d+)位精灵"
    r"|优先攻击带有隐身状态的精灵"
    r"|优先攻击属性克制的(?P<restrained_count>\d+)位精灵(?:\d+位精灵)?))，"
    r"造成(?P<multiplier>\d+(?:\.\d+)?)%(?P<attack_word>攻击)?伤害")
# 「攻击目标与敌阵最后1位精灵，造成150%攻击伤害」（诺雅通灵形态 7448/7472）：默认攻击目标 +
# 敌阵最后 1 位存活精灵，每位各受该倍率；两者是同一位时只攻击 1 位（第 4 批 G1-4）。
_ATTACK_TARGET_AND_LAST = re.compile(
    r"攻击目标与敌阵最后(\d+)位精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害")
# 「攻击目标及目标相邻的2位精灵，合计造成900%攻击伤害」（梦蝶华舞·潘多拉 7618 超杀）：默认攻击目标 +
# 它上下左右相邻的存活精灵，多于 N 位时随机取 N 位；合计倍率按实际受击人数平分（用户 2026-10-28 说明）
_ATTACK_TARGET_ADJACENT = re.compile(
    r"攻击目标及目标相邻的(\d+)位精灵，合计造成(\d+(?:\.\d+)?)%攻击伤害")
# 合计倍率的攻击范围：K位、1横排K位、1横排、1纵列、敌阵所有；引擎按实际受击目标数平分
# 「攻击N位精灵，对首位攻击目标造成X%攻击伤害，对其他攻击目标造成Y%攻击伤害」（天刑罪裁·龙尊 7238）
_ATTACK_FIRST_REST = re.compile(r"攻击(\d+)位精灵，对首位攻击目标造成(\d+(?:\.\d+)?)%攻击伤害，"
                                r"对其他攻击目标造成(\d+(?:\.\d+)?)%攻击伤害")
# 「优先攻击1位可以行动的精灵，造成200%攻击伤害」（黯轨巡弋 7152 普攻/超杀）：每次 1 位，优先没有无法行动状态的敌人
_ABLE_ATTACK = re.compile(r"优先攻击1位可以行动的精灵，造成(\d+(?:\.\d+)?)%(攻击)?伤害")
# 「异灵：」之后的子句属于伴生的异灵（秩序 6855、恒规秩序龙尊 7355），不属于本体；装配时由 assemble 生成
# 异灵的骨架与子句
_ALIEN_PREFIX = re.compile(r"^异灵：")
# 恒规秩序龙尊 7355 的超杀原文在「异灵：」前只有换行、没有「；」（2026-10-09 秩序异灵修正规格 A0），
# 拆句前先把「换行 + 异灵：」规范成「；异灵：」，否则会与上一句粘成一段（只针对「异灵：」，不改通用拆句）
_ALIEN_LINE_BREAK = re.compile(r"[\r\n]+\s*(?=异灵：)")
_ATTACK_TOTAL = re.compile(r"攻击((\d+)位|1横排(\d+)位|1横排|1纵列|敌阵所有)精灵，合计造成(\d+(?:\.\d+)?)%攻击伤害")
# 「攻击各横排最靠前的敌人，合计造成900%攻击伤害」（紫宸华绶·菲娜娜 6686 超杀 206686）：
# 范围是「各横排最靠前的敌人」（各横排首位，最多 3 位），合计倍率按实际受击段数平分
_ATTACK_FRONTS_TOTAL = re.compile(
    r"攻击各横排最靠前的(?:敌人|精灵)，合计造成(?P<total>\d+(?:\.\d+)?)%(?P<attack_word>攻击)?伤害")
# 「选取目标」与「攻击/造成伤害」被全角逗号断成两条公开子句时的对应写法
# （官方数据：普攻「攻击敌阵极限战斗力最高1位精灵」＋「造成300%攻击伤害」，超杀「令目标」＋「令目标造成210%攻击伤害」）
_TARGET_ONLY = re.compile(r"^攻击敌阵极限战斗力(?:最高|最低)(\d+)位精灵$")
_DAMAGE_TAIL = re.compile(r"^造成(\d+(?:\.\d+)?)%(攻击)?伤害$")
_TARGET_DAMAGE_TAIL = re.compile(r"^令目标造成(\d+(?:\.\d+)?)%(攻击)?伤害$")
_AREA_COUNT = {"1横排": 3, "1纵列": 3, "敌阵所有": 9}
_NUMBER = re.compile(r"^\d+[.、](?!\d)")
# 「换行 + 编号」（`\n2.`、`\n3、`）也算子句分隔：官方少数天命第 1 条末尾漏了「；」
# （7078 夏因「拥有[灵初被动]和[龙尊觉醒]\n2.大回合开始时，获得2点通灵之魂」），
# 不拆会把第 2 条粘进上一句、既不翻译也不进未建模清单。只在括号外拆，与「；」同一套规则。
_NUMBERED_LINE = re.compile(r"[\r\n]+\s*(?=\d+[.、](?!\d))")
_SPLIT = re.compile(r"[；;]")
_ENTRY = re.compile(r"\[([^\]]+)\]")
_PARAM = re.compile(r"^(\d+(?:\.\d+)?)(%?)$")


def _split_outside_parens(text):
    """只在括号外的分号（以及「换行 + 编号」）处切分：括号内的「；」属于同一条子句的说明。"""
    parts, buf, depth, index = [], [], 0, 0
    while index < len(text):
        if depth == 0:
            numbered = _NUMBERED_LINE.match(text, index)
            if numbered is not None:             # 「换行 + 编号」按一次切分处理，编号本身交给 _NUMBER 去掉
                parts.append("".join(buf))
                buf = []
                index = numbered.end()
                continue
            if _SPLIT.match(text[index]):
                parts.append("".join(buf))
                buf = []
                index += 1
                continue
        ch = text[index]
        if ch in "（(":
            depth += 1
        elif ch in "）)":
            depth = max(0, depth - 1)
        buf.append(ch)
        index += 1
    parts.append("".join(buf))
    return parts


def split_clauses(text):
    out = []
    for seg in _split_outside_parens(text or ""):
        seg = _NUMBER.sub("", seg.strip()).strip()
        if seg:
            out.append(seg)
    return out


def _split_attack(segments):
    """找出公开数据里被全角逗号断成两条的攻击写法，返回 (攻击骨架, 用掉的子句下标)。"""
    for index in range(len(segments) - 1):
        head, tail = segments[index].strip(), segments[index + 1].strip()
        target = _TARGET_ONLY.match(head)
        damage = _DAMAGE_TAIL.match(tail)
        if target is not None and damage is not None:
            return ({"count": int(target.group(1)), "phrase": head,
                     "multiplier": float(damage.group(1)) / 100,
                     "damage_word": "攻击伤害" if damage.group(2) else "伤害",
                     "target_rule": {"kind": "战力最高" if "最高" in head else "战力最低"}},
                    (index, index + 1))
        damage = _TARGET_DAMAGE_TAIL.match(tail)
        if head == "令目标" and damage is not None:
            return ({"count": 1, "phrase": "令目标造成伤害",
                     "multiplier": float(damage.group(1)) / 100,
                     "damage_word": "攻击伤害" if damage.group(2) else "伤害"},
                    (index, index + 1))
    return None, None


def parse_skill(desc, classification=None):
    """技能原文 → {attack, clauses[, alter]}；可选官方分类上下文只作元数据。

    `parse_skill(desc)` 的旧接口与旧结果保持兼容：不传分类时输出键与含义不变。
    传 `classification`（`aoqi_client.protocol.skill_kind_fields` 一类的结果）时另外附上
    `skill_class`（官方六字段原值）、`kind_hint`、`kind_source` 与 `class_note`，
    **分类不产生倍率、不产生目标规则**：倍率与目标仍只从文案解析或专属处理器取得。
    """
    attack, clauses = None, []
    segments = split_clauses(_ALIEN_LINE_BREAK.sub("；", desc or ""))
    alter = None
    alter_at = next((index for index, seg in enumerate(segments) if _ALIEN_PREFIX.match(seg)), None)
    if alter_at is not None:
        tail = [_ALIEN_PREFIX.sub("", seg, count=1) if index == alter_at else seg
                for index, seg in enumerate(segments) if index >= alter_at]
        alter = parse_skill("；".join(tail))      # 递归：异灵部分不再含「异灵：」，只解析一次
        segments = segments[:alter_at]
    # 先处理跨子句的攻击写法；这两条子句不再作为普通子句处理
    attack, used = _split_attack(segments)
    if used is not None:
        segments = [seg for position, seg in enumerate(segments) if position not in used]
    for seg in segments:
        repeat_match = _REPEAT_PREFIX.match(seg)
        repeat = None
        if repeat_match is not None and attack is None:
            repeat = int(repeat_match.group(1))
            seg = seg[repeat_match.end():]
        if attack is None and re.match(r"^辅助己阵所有精灵，", seg):
            attack = {"count": 1, "phrase": "辅助己阵所有精灵", "multiplier": 0.0,
                      "damage_word": "攻击伤害", "target_rule": {"kind": "辅助己阵所有"},
                      "no_attack": True}
            clauses.append(seg)
            continue
        first_rest = _ATTACK_FIRST_REST.search(seg) if attack is None else None
        if first_rest is not None:
            # 首位目标用 multiplier，其他目标用 rest_multiplier（Engine._execute 按目标顺序取）
            attack = {"count": int(first_rest.group(1)), "phrase": "攻击%s位精灵" % first_rest.group(1),
                      "multiplier": float(first_rest.group(2)) / 100, "damage_word": "攻击伤害",
                      "rest_multiplier": float(first_rest.group(3)) / 100}
            rest = (seg[:first_rest.start()] + seg[first_rest.end():]).strip().strip("，,").strip()
            if rest:
                clauses.append(rest)
            continue
        total = _ATTACK_TOTAL.search(seg) if attack is None else None
        fronts_total = _ATTACK_FRONTS_TOTAL.search(seg) if attack is None else None
        row_count = _ATTACK_ROW_COUNT.search(seg) if attack is None else None
        column = _ATTACK_COLUMN.search(seg) if attack is None else None
        lowest_health = _ATTACK_LOWEST_HEALTH.search(seg) if attack is None else None
        able = _ABLE_ATTACK.search(seg) if attack is None else None
        target_and_last = _ATTACK_TARGET_AND_LAST.search(seg) if attack is None else None
        target_adjacent = _ATTACK_TARGET_ADJACENT.search(seg) if attack is None else None
        if target_adjacent is not None:
            total = None             # 「合计造成」也会被通用合计骨架部分命中，这里以相邻写法为准
        m = total or fronts_total or row_count or column or lowest_health or able or target_and_last \
            or target_adjacent or (_ATTACK.search(seg) if attack is None else None)
        rule_attack = _TARGET_RULE_ATTACK.search(seg) if attack is None and m is None else None
        if m is None and rule_attack is None:
            clauses.append(seg)
            continue
        if rule_attack is not None:
            if rule_attack.group("last_count") is not None:
                count, rule_kind = int(rule_attack.group("last_count")), "横排最后"
            elif rule_attack.group("last_enemy_count") is not None:
                count, rule_kind = int(rule_attack.group("last_enemy_count")), "敌阵最后"
            elif rule_attack.group("phrase") == "攻击各横排最靠前的敌人":
                count, rule_kind = 3, "各横排首位"
            elif rule_attack.group("power_count") is not None:
                count = int(rule_attack.group("power_count"))
                rule_kind = "战力最高" if rule_attack.group("power_kind") == "最高" else "战力最低"
            elif rule_attack.group("behind_count") is not None:
                count, rule_kind = int(rule_attack.group("behind_count")), "身后相邻"
            elif rule_attack.group("restrained_count") is not None:
                count, rule_kind = int(rule_attack.group("restrained_count")), "优先克制"
            else:
                count, rule_kind = 1, "优先隐身"
            match = rule_attack
            multiplier = float(rule_attack.group("multiplier")) / 100
            damage_word = "攻击伤害" if rule_attack.group("attack_word") else "伤害"
            phrase = rule_attack.group("phrase")
            target_rule = {"kind": rule_kind}
        elif row_count is not None:
            # 「攻击1横排2位精灵，造成100%攻击伤害」：没有「合计」，每位各按 100% 结算
            count = int(row_count.group(1))
            split_total = None
            multiplier = float(row_count.group(2)) / 100
            damage_word = "攻击伤害" if row_count.group(3) else "伤害"
            match = row_count
            target_rule = {"kind": "横排"}
        elif column is not None:
            # 「攻击1纵列精灵，造成150%攻击伤害」：没有「合计」，每位各按 150% 结算
            count = 3
            split_total = None
            multiplier = float(column.group(1)) / 100
            damage_word = "攻击伤害" if column.group(2) else "伤害"
            match = column
            target_rule = {"kind": "纵列"}
        elif lowest_health is not None:
            # 「攻击生命值最少的N位存活精灵，造成X%攻击伤害」（正理 6862）：每位各按 X% 结算，按当前生命选人
            count = int(lowest_health.group(1))
            split_total = None
            multiplier = float(lowest_health.group(2)) / 100
            damage_word = "攻击伤害" if lowest_health.group(3) else "伤害"
            match = lowest_health
            target_rule = {"kind": "生命值最少"}
        elif able is not None:
            # 「优先攻击1位可以行动的精灵，造成X%攻击伤害」（黯轨 7152）：只选 1 位，优先没有无法行动状态的敌人
            count = 1
            split_total = None
            multiplier = float(able.group(1)) / 100
            damage_word = "攻击伤害" if able.group(2) else "伤害"
            match = able
            target_rule = {"kind": "可行动优先"}
        elif target_and_last is not None:
            # 「攻击目标与敌阵最后1位精灵，造成X%攻击伤害」（诺雅通灵形态 7448/7472）：
            # 默认目标 + 敌阵最后 N 位，每位各按 X% 结算；同一位时只攻击 1 位（引擎侧去重）
            count = 1 + int(target_and_last.group(1))
            split_total = None
            multiplier = float(target_and_last.group(2)) / 100
            damage_word = "攻击伤害" if target_and_last.group(3) else "伤害"
            match = target_and_last
            target_rule = {"kind": "目标与敌阵最后"}
        elif target_adjacent is not None:
            # 「攻击目标及目标相邻的N位精灵，合计造成X%攻击伤害」（潘多拉 7618）：最多 1 + N 位，
            # 引擎按实际受击人数平分 X%（只打到 1 位时吃满）
            count = 1 + int(target_adjacent.group(1))
            split_total = float(target_adjacent.group(2)) / 100
            multiplier = split_total / count
            damage_word = "攻击伤害"
            match = target_adjacent
            target_rule = {"kind": "目标及相邻", "count": int(target_adjacent.group(1))}
        elif fronts_total is not None:
            # 「攻击各横排最靠前的敌人，合计造成900%攻击伤害」（菲娜娜 6686 超杀）：各横排首位最多 3 位，
            # 合计倍率按实际受击段数平分（与「1纵列/1横排」的合计口径一致，见 engine split_total）
            count = 3
            split_total = float(fronts_total.group("total")) / 100
            multiplier = split_total / count
            damage_word = "攻击伤害" if fronts_total.group("attack_word") else "伤害"
            match = fronts_total
            target_rule = {"kind": "各横排首位"}
        elif total is not None:
            count = int(total.group(2) or total.group(3) or _AREA_COUNT[total.group(1)])
            split_total = float(total.group(4)) / 100
            multiplier = split_total / count if count else None
            damage_word = "攻击伤害"
            match = total
            if total.group(1) == "1纵列":
                target_rule = {"kind": "纵列"}
            elif total.group(1).startswith("1横排"):
                # 「攻击1横排2位精灵，合计造成600%攻击伤害」（我自不休 6581 的超杀 206581，官方
                # SkillConfigSimple9999.as:4823-4825 原文）与「攻击1横排精灵，合计造成600%攻击伤害」
                # （影月 6989 的 206989）：官方原文写明攻击范围是 1 横排，与同一条分支里的「1纵列」
                # 是同一套口径 ⇒ 补上横排规则，别退化成无约束的默认选目标（第二十轮桶 A 的
                # nmn-vs-sbn #19、尼莫妮vs女帝 #18）。count 与合计分摊的解析不变。
                target_rule = {"kind": "横排"}
        else:
            count = int(m.group(1))
            split_total = None
            # 只在**当前子句**里判「合计」：后续子句的合计毁灭伤害不属于这条主攻击，
            # 不能把主攻击倍率清成 None（否则 207259 这类技能的攻击倍率会丢失）
            multiplier = None if "合计" in seg else float(m.group(2)) / 100
            damage_word = "攻击伤害" if m.group(3) else "伤害"
            match = m
        if rule_attack is None:
            if fronts_total is not None:
                phrase = "攻击各横排最靠前的敌人"
            elif total is not None:
                phrase = "攻击%s精灵" % total.group(1)
            elif row_count is not None:
                phrase = "攻击1横排%s位精灵" % row_count.group(1)
            elif column is not None:
                phrase = "攻击1纵列精灵"
            elif lowest_health is not None:
                phrase = "攻击生命值最少的%s位存活精灵" % lowest_health.group(1)
            elif able is not None:
                phrase = "优先攻击1位可以行动的精灵"
            elif target_and_last is not None:
                phrase = "攻击目标与敌阵最后%s位精灵" % target_and_last.group(1)
            elif target_adjacent is not None:
                phrase = "攻击目标及目标相邻的%s位精灵" % target_adjacent.group(1)
            else:
                phrase = "攻击%s位精灵" % m.group(1)
        attack = {"count": count, "phrase": phrase,
                  "multiplier": multiplier, "damage_word": damage_word}
        if rule_attack is not None:
            attack["target_rule"] = target_rule
        elif (row_count is not None or column is not None or lowest_health is not None
              or able is not None or target_and_last is not None or target_adjacent is not None
              or fronts_total is not None):
            attack["target_rule"] = target_rule
        elif total is not None and (total.group(1) == "1纵列"
                                    or total.group(1).startswith("1横排")):
            attack["target_rule"] = target_rule
        if total is not None or target_adjacent is not None or fronts_total is not None:
            attack["split_total"] = split_total
        if repeat is not None:
            attack["repeat"] = repeat
        rest = (seg[:match.start()] + seg[match.end():]).strip().strip("，,").strip()
        if rest:
            clauses.append(rest)
    out = {"attack": attack, "clauses": clauses}
    if alter is not None:
        out["alter"] = alter
    if classification is not None:
        out["classification"] = dict(classification)
        out["skill_class"] = classification.get("skill_class")
        out["kind_hint"] = classification.get("kind_hint")
        out["kind_source"] = classification.get("kind_source")
        if attack is not None and classification.get("kind_hint") is None:
            # 官方类别不是普攻/超杀基类（或类别未确定）却有攻击文案：保留两者并说明，
            # 既不删掉文案证据，也不因为文案就把类别改成普攻/超杀（规格 A2）。
            out["class_note"] = ("官方分类未认定普攻/超杀（%s），但文案里有攻击骨架："
                                 "分类只作元数据，不据此改类别或倍率"
                                 % (classification.get("kind_source") or "来源未知"))
    return out


def entry_refs(text):
    out = []
    for m in _ENTRY.finditer(text or ""):
        value = m.group(1)
        name, sep, arg = value.partition("·")
        if not sep or _PARAM.match(arg) is None:
            name, arg = value, None
        item = (name, arg)
        if item not in out:
            out.append(item)
    return out


# 词条参数的单位换算：[坚固防御·200] 的官方说明为「受到的攻击伤害降低200万点」
PARAM_SCALE = {"坚固防御": 10000}


def parse_param(s):
    m = _PARAM.match(s) if isinstance(s, str) else None
    if m is None:
        return None
    value = float(m.group(1))
    return value / 100 if m.group(2) else value
