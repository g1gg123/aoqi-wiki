# -*- coding: utf-8 -*-
"""L0/L1 插件、翻译与装配层的缺口回归锁（t4，2026-11-17）。

来源清单：
- docs/research/2026-11-17-L0实现差距审计.md §1.3（PLG-1 / PLG-2）、§3.2 B12
- docs/research/2026-11-17-L1实现差距审计.md §8-G1（4819 回合初立刻普攻）、§7.2（926761 翻译不改）

覆盖：
1. PLG-1：6496 的「消耗110点[强化之力]」只包住 [回气储备]，[连携] 不受点数影响
   （结构锁 + 池 0 差异锁 + 池 >=110 等价锁 + 付款方现状锁）。
   **依据是官方原文的作用域**（付费括号只包 [回气储备]、[连携] 在括号外），**不是战报**：
   r26-l0-followup/l0-combo-q1-7514-nostack-1/2 里 6496 是模板 3（max_hp 3,733,107 与模板 3
   逐位相等 ⇒ [强化之力]=550 >= 110），池 >=110 时「pay 包两条」的旧形态与拆开的新形态在引擎里
   输出完全相同 ⇒ 这两场证不了拆法（只有持有者池 <110 的合成场景才有差别）。
   同一批战报的「[连携] 落、[回气储备] 不落」是**付款方**的反向线索（收件人付款 7514 池 100 < 110，
   或未建模的「效果降低时失效」），付款方仍待裁定。
2. PLG-2：手写插件里「加状态」这五类按份消耗的状态必须带 charges
   （连携储备/回气储备/待发连携/死亡复生/暴击蓄力；缺 charges 时 StatusBook.consume
   静默不消耗 → 每出手重复转换，见 L0 审计 ENG-3）。现行读数 28 处 / 20 个文件 / 0 违规。
3. G1：4819 普攻 104819 被动 3「每个大回合开始时立刻普攻1次」的翻译形状 + Engine 级行为
   （开战 130 → 回合初普攻 +50 → 180，对齐 r28 l1-passive-q3-6802-150-1 的 #9）。
4. 926761/926956/926705「需消耗目标N点[强化之力]，否则失效」：本轮不改翻译，只锁现状形状与
   「带序号整句 → None」的解析边界（r27 6989-320 与 -ctrl 逐位相等只证明「效果未落」，
   不能区分付款方；见 L1 审计 §7.2）。
5. plugins/ 全目录 load_plugin 往返：load → 再 load 结果逐字段不变（说明文档记录同一命令与计数）。

t11（repair）按 t7 审查订正了本文件里 PLG-1 的证据定级与 PLG-2 的计数口径：代码/断言口径未变，
只改 docstring 与新增一条等价性锁（池 >=110 时旧形态与拆形态等价）。详见
docs/research/2026-11-17-L0L1实现-插件翻译层说明.md §12。
"""
import copy
import json
from pathlib import Path

from aoqi_sim.clauses import translate
from aoqi_sim.engine import Engine
from aoqi_sim.plugins import load_dir, load_plugin
from tests.sim.simbuild import make_input, make_unit


ROOT = Path(__file__).resolve().parents[2]
LIB = load_dir(str(ROOT / "plugins"))
KING = "精灵:6496:幻梦成真"
OLD_KING = KING + "·旧形态"          # 只在测试里注册：t4 改动前的「一条触发器 + pay 包两条」形态

# 4819 普攻 104819 被动 3 的官方原文（逐字取自技能表；括号里是契约未召唤条件）
EVERY_ROUND_NORMAL = "每个大回合开始时立刻普攻1次"
EVERY_ROUND_NORMAL_FULL = (
    "每个大回合开始时立刻普攻1次（若在出手时机，星迹黑龙作为契约精灵未被召唤，则无法普攻）")
# 926761/926956 天命第 3 条（两者 desc 逐字相同；此处已去掉「3.」序号）
ATLAS_LEGEND = (
    "进入战斗时，令自身获得自身100%基础生命值上限的灵盾值，"
    "令自身同横排使用的精灵中双防最大值最低的其他1位精灵获得[擎天庇佑]和[伤害提升·40%]"
    "（需消耗目标220点[强化之力]，否则失效）")
# 926705 天命第 3 条（两条子句各带一份付费括号 → 各付 100 点，不是一次 100 点包两条）
SERPENA_LEGEND = (
    "首次通灵时，令己阵各横排首位精灵永久获得[固伤降低·1000]"
    "（需消耗目标100点[强化之力]，否则失效），"
    "令己阵各横排末位精灵永久获得[暴伤提升·40%]（需消耗目标100点[强化之力]，否则失效）")


# ---------------------------------------------------------------- 工具


def _king_scene(power, plugin_id=KING, registry=None, recipient_power=0):
    """6496（赋能目标=6510）对白板开大：返回跑完第 1 大回合的引擎。

    power 是**持有者（6496）**的强化之力池；recipient_power 是**赋能目标（收件人 0:2）**的池。
    2026-11-17 r30 真机判读后，110 点由收件人付 ⇒ 判定要看 recipient_power。
    """
    king = make_unit(0, 1, 0, speed=300, start_vigour=100, hp=10 ** 6, race_id=6496,
                     plugins=[plugin_id])
    king["panel"]["强化之力"] = power
    ally = make_unit(0, 2, 1, speed=100, start_vigour=0, hp=10 ** 6, race_id=6510,
                     plugins=[{"id": "元素技:506496", "params": {"caster": "0:1"}}])
    ally["panel"]["强化之力"] = recipient_power
    enemy = make_unit(1, 3, 0, speed=250, start_vigour=0, hp=10 ** 6)
    inp = make_input([king, ally, enemy])
    inp["sources"] = {"formation_code": {"element_skills": [
        {"skill_id": 506496, "caster_uid": "0:1", "target_uid": "0:2"}]}}
    eng = Engine(inp, plugins=registry or LIB, handlers={})
    eng.begin()
    eng._play_round(1)
    return eng


def _holder_pays_king_plugin():
    """6496 的**旧形态**（t4 起的口径，已废弃）：触发器级 `pay` ⇒ **持有者 6496 付** 110 点。

    用它来证明 r30 的 E1（收件人池 100、持有者池 550）在旧口径下**会**发[回气储备]，
    而真机是「全链 0 条 `cn.bb_vgs`」⇒ 旧口径被 r30 否证，必须改成收件人付。
    """
    data = copy.deepcopy(LIB[KING])
    data["id"] = OLD_KING
    triggers = []
    for trigger in data["triggers"]:
        if any(eff.get("effect") == "额外出手" and eff.get("kind") == "连携"
               for eff in trigger["do"]):
            continue                          # 连携并进付费那条
        trigger = dict(trigger)
        if any(eff.get("effect") == "付费后执行" for eff in trigger["do"]):
            trigger.pop("pay", None)
            trigger["pay"] = {"kind": "强化之力", "value": 110}
            trigger["do"] = [{"effect": "加状态", "name": "回气储备", "charges": 1,
                              "tags": ["正面", "灵初"]},
                             {"effect": "额外出手", "kind": "连携"}]
        triggers.append(trigger)
    assert len([t for t in triggers if t.get("pay")]) == 1, triggers
    data["triggers"] = triggers
    return load_plugin(data)


def _observe(eng):
    """一次出手链的可比读数：出手序列 + 状态发放 + 付费 + 余额。"""
    return {
        "出手": _actions(eng),
        "回气储备": _granted(eng, "回气储备"),
        "待发连携": _granted(eng, "待发连携"),
        "消耗": [(ev["unit"], ev["value"], ev["before"], ev["paid"])
               for ev in eng.log if ev.get("type") == "消耗"],
        "王余额": eng.powers[("0:1", "强化之力")],
        "收件人余额": eng.powers[("0:2", "强化之力")],
    }


def _granted(eng, name):
    return [ev["unit"] for ev in eng.log
            if ev.get("type") == "状态" and ev.get("name") == name
            and ev.get("outcome") in ("added", "stacked", "refreshed")]


def _actions(eng):
    return [(ev.get("actor"), ev.get("extra"), ev.get("from_queue"))
            for ev in eng.log if ev.get("type") == "出手"]


def _vigour_events(eng, uid):
    return [ev for ev in eng.log
            if ev.get("type") == "气势" and ev.get("unit") == uid and ev.get("source") == "出手"]


# ---------------------------------------------------------------- PLG-1


def test_plg1_6496_structure_pay_wraps_only_the_reserve():
    """PLG-1 结构锁：110 点由**赋能目标**付（`付费后执行` 包住[回气储备]），[连携]那条既无 pay 也不在付费块里。"""
    plugin = LIB[KING]
    assert [t for t in plugin["triggers"] if t.get("pay")] == []      # 触发器级 pay（持有者付）已废弃

    paid_triggers = [t for t in plugin["triggers"]
                     if any(eff.get("effect") == "付费后执行" for eff in t["do"])]
    assert len(paid_triggers) == 1
    paid_trigger = paid_triggers[0]
    assert paid_trigger["target"] == "赋能目标"
    assert len(paid_trigger["do"]) == 1
    paid = paid_trigger["do"][0]
    assert (paid["effect"], paid["kind"], paid["value"]) == ("付费后执行", "强化之力", 110)
    assert [eff["name"] for eff in paid["effects"]] == ["回气储备"]
    assert paid["effects"][0]["charges"] == 1

    link_triggers = [t for t in plugin["triggers"]
                     if any(eff.get("effect") == "额外出手" and eff.get("kind") == "连携"
                            for eff in t["do"])]
    assert len(link_triggers) == 1
    assert "pay" not in link_triggers[0]
    assert not any(eff.get("effect") == "付费后执行" for eff in link_triggers[0]["do"])
    assert [eff.get("effect") for eff in link_triggers[0]["do"]] == ["额外出手"]
    assert link_triggers[0]["target"] == "赋能目标"

    # note 里写清证据等级：r30 真机判别（付款方）+ 历史 r26 线索
    # 注意 load_plugin 的规范化结果不带 note，要从原始 JSON 读
    raw = json.loads((ROOT / "plugins/spirits/S/6496-王者梦之队.json").read_text(encoding="utf-8"))
    note = raw["note"]
    assert "r30" in note and "赋能目标（收件人）" in note
    assert "r26" in note


def test_plg1_6496_link_fires_and_nothing_is_charged_when_recipient_cannot_pay():
    """PLG-1 反向锁（r30 E1）：收件人池 0 / 100 < 110 ⇒ 只发[连携]不发[回气储备]，**一点不扣**。

    r30 真机 E1（7397 池 100）就是这个读数：全链 0 条 `cn.bb_vgs`，但 [连携] 额外出手照发。
    """
    for recipient_power in (0, 100):
        eng = _king_scene(power=550, recipient_power=recipient_power)

        assert _granted(eng, "回气储备") == []
        assert _granted(eng, "待发连携") == ["0:2"]
        assert [(actor, extra) for actor, extra, _queue in _actions(eng) if extra] == [("0:2", "连携")]

        pays = [(ev["unit"], ev["value"], ev["before"], ev["paid"])
                for ev in eng.log if ev.get("type") == "消耗"]
        assert pays == [("0:2", 110, recipient_power, False)]     # 付款方是收件人；付不起一点不扣
        assert eng.powers[("0:2", "强化之力")] == recipient_power
        assert eng.powers[("0:1", "强化之力")] == 550            # 持有者不掏钱


def test_plg1_6496_r30_e1_holder_pool_stays_550():
    """r30 E1 的直接映射：持有者 6496 池 550、收件人池 100 ⇒ 只发[连携]，**王者的 550 一分不动**。

    真机读数（output/11-17-manual/e1-a.json）：全链 0 条 `cn.bb_vgs`、7397 的[连携]额外出手照发；
    而该场 6496 是模板 3（池 550），若按「持有者付款」旧口径，储备本该发出来。这条锁把
    「王者池不变 + 只发连携」钉在合成场景里，防止有人把付款方又改回持有者。
    """
    eng = _king_scene(power=550, recipient_power=100)

    assert _granted(eng, "回气储备") == []
    assert _granted(eng, "待发连携") == ["0:2"]
    assert eng.powers[("0:1", "强化之力")] == 550      # 王者池保持不变
    assert eng.powers[("0:2", "强化之力")] == 100      # 收件人也没被扣（付不起 ⇒ 一点不扣）
    assert [(ev["unit"], ev["paid"]) for ev in eng.log if ev.get("type") == "消耗"] == [("0:2", False)]


def test_plg1_6496_reserve_and_link_both_fire_when_recipient_can_pay():
    """PLG-1 正向锁（r30 E2/E4）：收件人池 >=110 ⇒ 两条都发，且只扣收件人 110 点。"""
    for recipient_power in (150, 320):
        eng = _king_scene(power=550, recipient_power=recipient_power)

        assert _granted(eng, "回气储备") == ["0:2"]
        assert _granted(eng, "待发连携") == ["0:2"]
        assert [(actor, extra) for actor, extra, _queue in _actions(eng) if extra] == [("0:2", "连携")]

        pays = [(ev["unit"], ev["value"], ev["before"], ev["paid"])
                for ev in eng.log if ev.get("type") == "消耗"]
        assert pays == [("0:2", 110, recipient_power, True)]
        assert eng.powers[("0:2", "强化之力")] == recipient_power - 110
        assert eng.powers[("0:1", "强化之力")] == 550            # 持有者一点不少


def test_plg1_6496_holder_pays_form_is_refuted_by_r30_e1():
    """PLG-1 判别锁：旧口径（触发器级 pay＝持有者付）在 r30 E1 的池位下**会**发储备 —— 与真机不符。

    r30 E1 的池位是「持有者 550、收件人 100」。旧形态（持有者付）预测：`[回气储备]` 落、
    扣 6496 110 点；真机实测：全链 0 条 `cn.bb_vgs`（储备没发）。⇒ 旧口径被排除，
    现行实现（收件人付）预测「不发、不扣」，与真机一致。
    """
    registry = dict(LIB)
    registry[OLD_KING] = _holder_pays_king_plugin()

    old = _observe(_king_scene(power=550, plugin_id=OLD_KING, registry=registry,
                              recipient_power=100))
    new = _observe(_king_scene(power=550, plugin_id=KING, registry=registry,
                               recipient_power=100))

    # 旧口径：储备落、扣持有者
    assert old["回气储备"] == ["0:2"]
    assert old["消耗"] == [("0:1", 110, 550, True)]
    assert old["王余额"] == 440
    # 新口径（r30 判读后）：储备不发、无人被扣
    assert new["回气储备"] == []
    assert new["消耗"] == [("0:2", 110, 100, False)]
    assert (new["王余额"], new["收件人余额"]) == (550, 100)
    # 两种形态在「持有者够、收件人不够」这一格上必然不同 —— 这正是 r30 能判别的原因
    assert old != new
    # 而「收件人也够」时两者等价（都是两条都发、只扣 110）
    old_rich = _observe(_king_scene(power=550, plugin_id=OLD_KING, registry=registry,
                                    recipient_power=150))
    new_rich = _observe(_king_scene(power=550, plugin_id=KING, registry=registry,
                                    recipient_power=150))
    assert old_rich["回气储备"] == new_rich["回气储备"] == ["0:2"]
    assert old_rich["待发连携"] == new_rich["待发连携"] == ["0:2"]
    assert old_rich["消耗"] == [("0:1", 110, 550, True)]        # 旧口径仍扣持有者
    assert new_rich["消耗"] == [("0:2", 110, 150, True)]        # 新口径扣收件人
    assert (old_rich["王余额"], new_rich["王余额"]) == (440, 550)


# ---------------------------------------------------------------- PLG-2


def test_plg2_per_charge_statuses_always_declare_charges():
    """PLG-2 锁：plugins/ 里这五类按份消耗的状态必须带 charges（否则每出手重复转换）。

    扫描口径与本文件同一条递归：从每条的 triggers[].do 往下走所有 dict/list（含
    付费后执行/条件执行/按数量加状态 等嵌套），命中「加状态 / 按数量加状态」且 name 属于这五类。
    现行读数（2026-11-17，plugins/ 225 个插件）：**28 处 / 20 个文件（25 个「文件×状态」组合）**，
    回气储备 13 文件 14 处、连携储备 5/5、死亡复生 3/4、暴击蓄力 4/5、待发连携 0；缺 charges **0 处**。
    复跑：见交付说明 §3 的单行命令；原始 JSON 与 load_dir 两种口径都是 28 处。
    """
    names = ("连携储备", "回气储备", "待发连携", "死亡复生", "暴击蓄力")
    found, missing = [], []

    def walk(effects, where):
        for effect in effects:
            if not isinstance(effect, dict):
                continue
            if effect.get("effect") in ("加状态", "按数量加状态") and effect.get("name") in names:
                found.append((where, effect["name"]))
                charges = effect.get("charges")
                if not (isinstance(charges, int) and not isinstance(charges, bool) and charges >= 1):
                    missing.append((where, effect["name"]))
            for value in effect.values():
                if isinstance(value, list):
                    walk([item for item in value if isinstance(item, dict)], where)
                elif isinstance(value, dict):
                    walk([value], where)

    for pid, plugin in LIB.items():
        for trigger in plugin["triggers"]:
            walk(trigger["do"], pid)

    assert missing == []
    # 扫描不能悄悄变空：现行 28 处 / 20 个文件（见 docstring 与交付说明 §3）。
    # 断言取宽松下限，免得正常增删插件就把锁弄红；真正要守的是上面的「0 违规」。
    assert len(found) >= 20
    assert len({pid for pid, _name in found}) >= 10
    assert any(name == "连携储备" for _pid, name in found)


# ---------------------------------------------------------------- G1（4819 回合初立刻普攻）


def test_g1_translate_every_round_normal_attack_grants_preempt():
    """G1 翻译形状锁：该句译成「大回合开始 → 自身 → 加状态[抢占先机]」。"""
    plugin = translate(EVERY_ROUND_NORMAL, "normal", "子句:4819:normal:4", skill_id=104819)
    assert plugin is not None
    assert plugin["source"] == {"kind": "技能子句", "text": EVERY_ROUND_NORMAL, "skill": "normal"}
    assert len(plugin["triggers"]) == 1
    trigger = plugin["triggers"][0]
    assert trigger["when"] == "大回合开始"
    assert trigger["target"] == "自身"
    assert trigger["do"] == [{"effect": "加状态", "name": "抢占先机",
                              "tags": ["灵初", "正面"], "max_stacks": 1}]
    # 翻译出来的插件必须能通过插件校验（Engine 会给内联插件跑一遍 load_plugin）
    assert load_plugin(plugin)["triggers"][0]["do"] == trigger["do"]


def test_g1_parenthetical_condition_goes_into_note_only():
    """G1：括号里「契约精灵未被召唤则无法普攻」不建模，只写进 note，翻译形状不变。"""
    plain = translate(EVERY_ROUND_NORMAL, "normal", "锁")
    full = translate(EVERY_ROUND_NORMAL_FULL, "normal", "锁")
    assert full is not None
    assert full["triggers"] == plain["triggers"]
    assert "未建模" in full["note"]
    assert "星迹黑龙作为契约精灵未被召唤" in full["note"]
    assert "未建模" not in plain["note"]


def test_g1_numbered_whole_sentence_stays_untranslated():
    """G1 解析边界：带「3.」序号的整句不翻译（序号要先由 parse_skill 切掉）。"""
    assert translate("3." + EVERY_ROUND_NORMAL, "normal", "锁", skill_id=104819) is None


def test_g1_round_start_immediate_normal_attack_raises_vigour_130_to_180():
    """G1 行为锁：开战 130 → 大回合开始先插一个立即普攻 → 自身气势 +50 到 180（r28 #9）。"""
    plugin = load_plugin(translate(EVERY_ROUND_NORMAL_FULL, "normal", "子句:4819:normal:4",
                                   skill_id=104819))

    def build(with_plugin):
        unit = make_unit(0, 1, 0, hp=10 ** 6, pa=1000, speed=300, start_vigour=80, race_id=4819)
        unit["skills"]["normal"] = {"id": 104819, "multiplier": 1.0, "clauses": []}
        if with_plugin:
            unit["plugins"] = [{"id": "子句:4819:normal:4", "plugin": plugin}]
        enemy = make_unit(1, 2, 0, hp=10 ** 6, speed=100, start_vigour=0)
        eng = Engine(make_input([unit, enemy]), plugins={}, handlers={})
        eng.begin()
        return eng

    eng = build(True)
    assert eng.units["0:1"].vigour == 130         # 开战 = BASE_VIGOUR(50) + 起始气势(80)
    eng._play_round(1)
    actions = _actions(eng)
    assert actions[0] == ("0:1", None, False)     # 大回合开始的立即普攻排在常规队列之前
    first_gain = _vigour_events(eng, "0:1")[0]
    assert (first_gain["before"], first_gain["after"]) == (130, 180)
    assert not eng.statuses.has("0:1", "抢占先机")   # 用掉 1 份

    control = build(False)
    control._play_round(1)
    assert all(from_queue is not False for _actor, _extra, from_queue in _actions(control))
    assert _vigour_events(control, "0:1")[0]["before"] == 130


# ---------------------------------------------------------------- 926761/926956/926705


def test_926761_translation_shape_is_per_state_cost():
    """926761/926956：**每状态各 220 ⇒ 合计 440**（B 级推定），由收件人付；一条 `付费后执行` 包两个状态。"""
    plugin = translate(ATLAS_LEGEND, "legend", "子句:6761:legend:3")
    assert plugin is not None
    triggers = plugin["triggers"]
    assert [t["when"] for t in triggers] == ["开战", "开战"]
    assert triggers[0]["target"] == "自身"
    assert triggers[0]["do"] == [{"effect": "加灵盾", "base": "owner", "base_hp_rate": 1.0}]

    recipient = triggers[1]
    assert recipient["target"] == "自身同横排使用的精灵中双防最大值最低的其他1位精灵"
    assert len(recipient["do"]) == 1
    paid = recipient["do"][0]
    assert (paid["effect"], paid["kind"], paid["value"]) == ("付费后执行", "强化之力", 440)
    assert len(paid["effects"]) == 2                       # 两个状态各计一次费
    assert [eff["name"] for eff in paid["effects"]] == ["擎天庇佑", "伤害提升"]
    assert paid["effects"][1]["params"] == {"value": 0.4}
    # 收件人付款：付款积木里不能再套 cost（那是施放者付的另一条路径）
    assert "cost" not in paid
    # 规范化后（Engine 挂内联插件时跑的那一步）形状不变：目标、时机与积木逐字段相同
    checked = load_plugin(plugin)["triggers"][1]
    assert (checked["when"], checked["target"], checked["do"]) == (
        recipient["when"], recipient["target"], recipient["do"])


def _atlas_scene(pool, clause=ATLAS_LEGEND, pid="子句:6761:legend:3"):
    """6761（owner）开战把[擎天庇佑]+[伤害提升·40%]发给同横排双防最低的队友：返回 (引擎, 收件人 uid)。"""
    plugin = load_plugin(translate(clause, "legend", pid))
    owner = make_unit(0, 1, 0, hp=1000, pa=1, ma=1, race_id=6761)
    owner["plugins"] = [{"id": pid, "plugin": plugin}]
    protected = make_unit(0, 2, 3, hp=1000, pa=1, ma=1, pd=10, md=10)   # slot 3 ≡ slot 0（同横排），双防最低
    protected["panel"]["强化之力"] = pool
    foe = make_unit(1, 3, 0, hp=1000, pa=1, ma=1)
    eng = Engine(make_input([owner, protected, foe]), plugins={}, handlers={})
    eng.begin()
    return eng, "0:2"


def test_926761_costs_440_so_pools_below_it_get_neither_status():
    """行为锁（B 级推定 440）：收件人池 0 / 320 / 439 ⇒ 两个状态都不发、一点不扣。"""
    for pool in (0, 320, 439):
        eng, uid = _atlas_scene(pool)
        assert _granted(eng, "擎天庇佑") == [], pool
        assert _granted(eng, "伤害提升") == [], pool
        pays = [(ev["unit"], ev["value"], ev["before"], ev["paid"])
                for ev in eng.log if ev.get("type") == "消耗"]
        assert pays == [(uid, 440, pool, False)], pool
        assert eng.powers[(uid, "强化之力")] == pool


def test_926761_costs_440_and_both_statuses_land_when_pool_is_enough():
    """行为锁：收件人池 440 / 450 ⇒ 两个状态都发、扣 440。"""
    for pool in (440, 450):
        eng, uid = _atlas_scene(pool)
        assert _granted(eng, "擎天庇佑") == [uid], pool
        assert _granted(eng, "伤害提升") == [uid], pool
        pays = [(ev["unit"], ev["value"], ev["before"], ev["paid"])
                for ev in eng.log if ev.get("type") == "消耗"]
        assert pays == [(uid, 440, pool, True)], pool
        assert eng.powers[(uid, "强化之力")] == pool - 440


def test_926956_shares_the_same_translation_path():
    """926956 与 926761 的天命第 3 条逐字相同 ⇒ 翻译结果逐字段相同（改一处等于改两处）。"""
    first = translate(ATLAS_LEGEND, "legend", "子句:926761:legend:3")
    second = translate(ATLAS_LEGEND, "legend", "子句:926956:legend:3")
    assert first["triggers"] == second["triggers"]
    assert first["triggers"][1]["do"][0]["value"] == 440


def test_926956_behaves_like_926761_at_the_same_pools():
    """926956 同分支的行为锁：池 439 不发、池 440 两条都发（与 926761 逐字段一致）。"""
    for pool, expect in ((439, False), (440, True)):
        eng, uid = _atlas_scene(pool, clause=ATLAS_LEGEND, pid="子句:926956:legend:3")
        assert (_granted(eng, "擎天庇佑") == [uid]) is expect, pool
        assert (_granted(eng, "伤害提升") == [uid]) is expect, pool
        assert eng.powers[(uid, "强化之力")] == (pool - 440 if expect else pool)


def test_926761_numbered_whole_sentence_stays_untranslated():
    """解析边界：带「3.」序号的整句 → None（别以为它能整句翻）。"""
    assert translate("3." + ATLAS_LEGEND + "；", "legend", "锁", skill_id=926761) is None


def test_926705_pays_once_per_clause_not_once_for_both():
    """926705：两条子句各带一份付费括号 ⇒ 每个效果各 100 点，不是一次 100 点包两条。"""
    plugin = translate(SERPENA_LEGEND, "legend", "子句:6761:legend:3")
    assert plugin is not None
    triggers = plugin["triggers"]
    assert [t["target"] for t in triggers] == ["己阵各横排首位", "己阵各横排末位"]
    for trigger in triggers:
        assert trigger["when"] == "通灵"
        assert trigger["if"]["owner.psychic_nth"] == {"eq": 1}
        assert len(trigger["do"]) == 1
        assert trigger["do"][0]["cost"] == {"kind": "强化之力", "value": 100}
    assert [t["do"][0]["name"] for t in triggers] == ["固伤降低", "暴伤提升"]


# ---------------------------------------------------------------- plugins/ 全目录往返


def test_plugins_directory_roundtrips_through_load_plugin():
    """plugins/ 全目录：load_plugin 往返 0 失败（结构与 JSON 文本两条路径）。"""
    files = sorted((ROOT / "plugins").rglob("*.json"))
    assert len(LIB) == len(files)                  # 每个文件都是一个插件，没有漏读/重复 ID
    for pid, plugin in LIB.items():
        assert load_plugin(plugin, "往返 %s" % pid) == plugin
        text = json.dumps(plugin, ensure_ascii=False)
        assert load_plugin(json.loads(text), "JSON 往返 %s" % pid) == plugin
