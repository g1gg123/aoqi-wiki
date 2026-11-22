"""L2 剩余机制按官方具体描述补全实现的回归锁（2026-11-20）。

覆盖：
1. 集中⑧：解神掌控/解神印记全目标位（含主选与[广域打击]补选）锁定解神目标并完全无视[集中]与[隐身]；
2. 集中⑤：末位追击（ROW_LAST_STATUS / 横排最后）在 count=1 与 count>=2 下统一先定自然横排最后 1 位再套[集中]改写；
3. 集中⑥（多目标侧）：优先状态 / 优先隐身 / 优先克制在 count>=2 时先选满优先目标、余位补足，再逐位套[集中]改写并段；
4. 默认目标 Q1：
   - 排序类多目标（如 206856 生命值最少 3 位）在默认 multi_target_tail=random 下全 N 位按规则延续不随机尾部；
   - 战斗中换位（修改 unit.slot）后默认目标与[集中·横向/纵向]立即按新坐标重算；
   - 同格平局按 uid 升序稳定打破；
5. 灵力迷惑 Q1：多目标 + [广域打击]补选 + repeat > 1 连续攻击全目标位/全轮次均改为攻击自身且逐段独立保留；
6. 广域打击 Q1 & Q2：
   - Q1：ARG 为增加的目标数、不扣减 ARG，持续时长遵循状态 duration（如 duration=2 次出手可连续两次生效后到期；duration=None 兼容一次性移除）；
   - Q2：无规则群体攻击在 multi_target_tail=random 下按扩展总目标尾部抽取（非首补位固定 pick_single）；自带范围规则的群体技能叠加[广域打击]时按自然目标去重并从剩余敌方补选。
"""
from aoqi_sim.engine import Engine, ROW_LAST_STATUS
from aoqi_sim.rules.judge import Judge
from aoqi_sim.rules.target import pick_by_rule, pick_single
from aoqi_sim.status import Status, WIDE_ATTACK_STATUS
from tests.sim.simbuild import make_input, make_unit

BIG = 10 ** 9
ATTACKER = "0:1"


def _make_engine(enemies, attacker_slot=6, seed=0, rules=None, attacker_element=None, restraint=None):
    attacker = make_unit(0, 1, attacker_slot, hp=BIG, atk_p=1000, atk_m=1000)
    if attacker_element is not None:
        attacker["element"] = attacker_element
    inp = make_input([attacker] + enemies, rules=rules or {})
    if restraint is not None:
        inp["scene"]["restraint"] = restraint
    engine = Engine(inp, {}, judge=Judge(seed=seed))
    engine.begin()
    return engine


def _add(engine, uid, name, duration=None, params=None):
    engine.add_status(uid, Status(name, "测试", duration=duration, params=params or {}), "测试")


def _attack_hits(engine, skill, kind="ultimate"):
    before = len(engine.log)
    engine._execute(engine.units[ATTACKER], kind, dict(skill), None, None, None, False, False, None)
    return [(e["target"], e["segment"]) for e in engine.log[before:] if e["type"] == "伤害"]


# ---- 1. 集中⑧：解神优先全目标锁定并无视[集中]与[隐身]（阶段 1 自然配额仍扣除[隐身]） ----

def test_jieshen_locks_all_main_and_wide_targets_ignoring_focus_and_hidden():
    """2026-11-22 真机 A 级口径（l2-focus-n1 4/4 + l2-mihuo-q1 3/3 + l2u-e1-jieshen-3e-ctrl 2/2）：
    阶段 1 按可见敌方池定自然配额（含隐身解神者本身在内的一切[隐身]单位均不计入，全隐除外），
    阶段 2 将全部配额锁定到解神目标并无视[集中]与[隐身]：
    - 3 可见 + 1 隐身解神(1:3) + count=2 + [广域打击·2] ⇒ 3 段全落 1:3，集中持有者 1:2 0 段；
    - 2 可见 + 1 隐身解神(1:3) + count=2 + [广域打击·2] ⇒ 2 段全落 1:3；
    - 4 可见（含 1:3 未隐身） + count=2 + [广域打击·2] ⇒ 4 段全落 1:3。"""
    enemies_4 = [
        make_unit(1, 2, 0, hp=BIG),
        make_unit(1, 3, 1, hp=BIG),
        make_unit(1, 4, 2, hp=BIG),
        make_unit(1, 5, 3, hp=BIG),
    ]
    # 3 可见 + 1 隐身解神（对应 l2-focus-n1 4/4 与 l2-mihuo-q1 3/3）
    engine = _make_engine(enemies_4)
    _add(engine, ATTACKER, "解神印记")
    _add(engine, "1:2", "集中·全体")
    _add(engine, "1:3", "解神掌控")
    _add(engine, "1:3", "隐身")
    _add(engine, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 2})
    hits = _attack_hits(engine, {"id": 207266, "count": 2, "multiplier": 1.0})
    assert hits == [("1:3", 1), ("1:3", 2), ("1:3", 3)]
    assert engine.current_target_count == 3

    # 2 可见 + 1 隐身解神（对应 l2u-e1-jieshen-3e-ctrl 2/2）
    engine_3 = _make_engine(enemies_4[:3])
    _add(engine_3, ATTACKER, "解神印记")
    _add(engine_3, "1:2", "集中·全体")
    _add(engine_3, "1:3", "解神掌控")
    _add(engine_3, "1:3", "隐身")
    _add(engine_3, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 2})
    hits_3 = _attack_hits(engine_3, {"id": 207266, "count": 2, "multiplier": 1.0})
    assert hits_3 == [("1:3", 1), ("1:3", 2)]
    assert engine_3.current_target_count == 2

    # 4 可见（1:3 未隐身，对应 wide-q2-7266-main 3/3）
    engine_vis = _make_engine(enemies_4)
    _add(engine_vis, ATTACKER, "解神印记")
    _add(engine_vis, "1:2", "集中·全体")
    _add(engine_vis, "1:3", "解神掌控")
    _add(engine_vis, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 2})
    hits_vis = _attack_hits(engine_vis, {"id": 207266, "count": 2, "multiplier": 1.0})
    assert hits_vis == [("1:3", 1), ("1:3", 2), ("1:3", 3), ("1:3", 4)]
    assert engine_vis.current_target_count == 4


def test_jieshen_locked_target_count_is_capped_by_alive_enemies():
    """敌阵仅 1 只存活带[解神掌控]（无论是否隐身：全隐时隐身失效）时，count=2 + [广域打击·2] 只打 1 段。"""
    engine = _make_engine([make_unit(1, 3, 1, hp=BIG)])
    _add(engine, ATTACKER, "解神印记")
    _add(engine, "1:3", "解神掌控")
    _add(engine, "1:3", "隐身")
    _add(engine, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 2})
    hits = _attack_hits(engine, {"id": 207266, "count": 2, "multiplier": 1.0})
    assert hits == [("1:3", 1)]


# ---- 2. 集中⑤：末位追击 / 横排最后在 count=1 与 count>=2 口径统一 ----

def test_row_last_single_target_focus_rewrites_instead_of_jumping_behind_holder():
    """count=1：持有者 1:10(slot 1, 横排1) 持[集中·全体]，其身后 slot 7 有 1:11；
    攻击者在 slot 6（横排0），自然横排最后是 1:12(slot 6)。
    新口径：先算自然目标 1:12，再经[集中·全体]改写到 1:10（不会跳去打 1:10 身后的 1:11）。"""
    enemies = [("1:10", 1), ("1:11", 7), ("1:12", 6), ("1:13", 0)]
    assert pick_by_rule({"kind": "横排最后"}, 6, enemies, {}, set(), {}, set()) == "1:12"
    assert pick_by_rule({"kind": "横排最后"}, 6, enemies, {"1:10": "全体"}, set(), {}, set()) == "1:10"
    # 同横排横向集中：1:13(slot 0, 横排0) 持[集中·横向] ⇒ 自然横排最后 1:12(横排0) 被改写到 1:13
    assert pick_by_rule({"kind": "横排最后"}, 6, enemies, {"1:13": "横向"}, set(), {}, set()) == "1:13"
    # 异横排横向集中：1:10(横排1) 持[集中·横向] ⇒ 不影响横排0的自然目标 1:12
    assert pick_by_rule({"kind": "横排最后"}, 6, enemies, {"1:10": "横向"}, set(), {}, set()) == "1:12"


def test_row_last_status_count1_and_count2_have_consistent_focus_priority():
    """[末位追击] 在 count=1 与 count=2 下保持一致优先级：无集中打同横排最后，有集中改写到持有者。"""
    enemies = [
        make_unit(1, 10, 0, hp=BIG),
        make_unit(1, 11, 6, hp=BIG),
        make_unit(1, 12, 1, hp=BIG),
        make_unit(1, 13, 7, hp=BIG),
    ]
    eng1 = _make_engine(enemies, attacker_slot=6)
    _add(eng1, ATTACKER, ROW_LAST_STATUS)
    # 无集中：count=1 打横排0最后 1:11；count=2 先打 1:11，再打剩余横排0最后 1:10
    assert eng1.pick_targets(eng1.units[ATTACKER], {"id": 106906, "count": 1}, 1) == ["1:11"]
    assert eng1.pick_targets(eng1.units[ATTACKER], {"id": 206906, "count": 2}, 2) == ["1:11", "1:10"]
    # 有[集中·全体]在 1:12（横排1前排）：count=1 与 count=2 均改写到 1:12（并段 1/2 段）
    _add(eng1, "1:12", "集中·全体")
    assert eng1.pick_targets(eng1.units[ATTACKER], {"id": 106906, "count": 1}, 1) == ["1:12"]
    assert eng1.pick_targets(eng1.units[ATTACKER], {"id": 206906, "count": 2}, 2) == ["1:12", "1:12"]


# ---- 3. 集中⑥（多目标侧）：三种优先规则在 count>=2 的优先延续与集中并段 ----

def test_priority_status_multi_target_fills_marked_first_then_rewrites_by_focus():
    enemies = [
        make_unit(1, 10, 0, hp=BIG),
        make_unit(1, 11, 1, hp=BIG),
        make_unit(1, 12, 2, hp=BIG),
        make_unit(1, 13, 4, hp=BIG),
        make_unit(1, 14, 7, hp=BIG),
    ]
    skill = {"id": 9901, "count": 3, "target_rule": {"kind": "优先状态", "status": "断业标记"}}
    for seed in range(5):
        engine = _make_engine(enemies, seed=seed)
        _add(engine, "1:12", "断业标记")
        _add(engine, "1:14", "断业标记")
        # 无集中：前 2 位必定是全部 2 个带标记单位，第 3 位从剩余 3 只中补齐
        picked = engine.pick_targets(engine.units[ATTACKER], skill, 3)
        assert set(picked[:2]) == {"1:12", "1:14"}
        assert len(picked) == 3 and len(set(picked)) == 3
        # 有[集中·全体]在 1:13：3 个目标位全部并段到 1:13
        _add(engine, "1:13", "集中·全体")
        assert engine.pick_targets(engine.units[ATTACKER], skill, 3) == ["1:13", "1:13", "1:13"]


def test_priority_hidden_multi_target_picks_all_hidden_first_and_focus_overrides():
    enemies = [
        make_unit(1, 10, 0, hp=BIG),
        make_unit(1, 11, 1, hp=BIG),
        make_unit(1, 12, 2, hp=BIG),
        make_unit(1, 13, 4, hp=BIG),
    ]
    skill = {"id": 9902, "count": 3, "target_rule": {"kind": "优先隐身"}}
    engine = _make_engine(enemies, seed=1)
    _add(engine, "1:11", "隐身")
    _add(engine, "1:13", "隐身")
    # 无集中：先选满 2 只隐身，第 3 位补 1 只可见单位
    picked = engine.pick_targets(engine.units[ATTACKER], skill, 3)
    assert set(picked[:2]) == {"1:11", "1:13"}
    assert picked[2] in ("1:10", "1:12")
    # 有可见的[集中·全体]持有者 1:12：3 个自然位（含 2 只隐身）全部被[集中·全体]改写到 1:12
    _add(engine, "1:12", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], skill, 3) == ["1:12", "1:12", "1:12"]


def test_priority_restraint_multi_target_picks_restrained_first_and_focus_overrides():
    # 属性 1（火）克制 2（草），不克制 3（水）
    enemies = [
        make_unit(1, 10, 0, hp=BIG),
        make_unit(1, 11, 1, hp=BIG),
        make_unit(1, 12, 2, hp=BIG),
        make_unit(1, 13, 4, hp=BIG),
    ]
    enemies[0]["element"], enemies[1]["element"] = 3, 2
    enemies[2]["element"], enemies[3]["element"] = 3, 2
    skill = {"id": 9903, "count": 3, "target_rule": {"kind": "优先克制"}}
    engine = _make_engine(
        enemies, seed=2, attacker_element=1,
        restraint={"coeffs": {"1": {"2": 1.5, "3": 1.0}}, "weak": 0.75, "strong": 1.5},
    )
    picked = engine.pick_targets(engine.units[ATTACKER], skill, 3)
    assert set(picked[:2]) == {"1:11", "1:13"}
    assert picked[2] in ("1:10", "1:12")
    _add(engine, "1:10", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], skill, 3) == ["1:10", "1:10", "1:10"]


# ---- 4. 默认目标 Q1：排序类多目标全 N 位延续 + 战中换位实时重算 + 同格平局 ----

def test_lowest_hp_multi_target_keeps_sorted_top_n_under_random_tail_rule():
    """对应 206856 真机 D7 9/9：生命值最少 3 位在默认 multi_target_tail=random 下仍严格取最低血前 3。"""
    enemies = [
        make_unit(1, 10, 0, hp=5000),
        make_unit(1, 11, 1, hp=1000),
        make_unit(1, 12, 2, hp=4000),
        make_unit(1, 13, 3, hp=2000),
        make_unit(1, 14, 4, hp=3000),
    ]
    skill = {"id": 206856, "count": 3, "target_rule": {"kind": "生命值最少"}}
    for seed in range(10):
        engine = _make_engine(enemies, seed=seed)
        assert engine.pick_targets(engine.units[ATTACKER], skill, 3) == ["1:11", "1:13", "1:14"]


def test_default_target_and_scoped_focus_recompute_immediately_after_slot_swap():
    """战中单位换位（slot 变化）后，默认目标与[集中·横向/纵向]立即按新坐标重算。"""
    enemies = [
        make_unit(1, 10, 0, hp=BIG),   # 横排0 纵深0
        make_unit(1, 11, 1, hp=BIG),   # 横排1 纵深0
        make_unit(1, 12, 3, hp=BIG),   # 横排0 纵深1
    ]
    engine = _make_engine(enemies, attacker_slot=6)  # 横排0
    skill = {"id": 100001, "count": 1}
    assert engine.pick_target(engine.units[ATTACKER], skill) == "1:10"
    # 1:10 与 1:11 交换位置：1:11 来到横排0纵深0 ⇒ 立刻改打 1:11
    engine.units["1:10"].slot, engine.units["1:11"].slot = 1, 0
    assert engine.pick_target(engine.units[ATTACKER], skill) == "1:11"
    # 1:12（横排0）持[集中·横向] ⇒ 改写到 1:12；若 1:12 换到横排2(slot 5) ⇒ 不再改写
    _add(engine, "1:12", "集中·横向")
    assert engine.pick_target(engine.units[ATTACKER], skill) == "1:12"
    engine.units["1:12"].slot = 5
    assert engine.pick_target(engine.units[ATTACKER], skill) == "1:11"


def test_same_cell_tie_breaks_by_uid_ascending():
    """同格存在两个可攻击单位时按 uid 升序稳定打破平局。"""
    assert pick_single(6, [("1:b", 0), ("1:a", 0), ("1:c", 3)]) == "1:a"


# ---- 5. 灵力迷惑 Q1：广域补选与 repeat 多轮全段改打自身 ----

def test_confuse_rewrites_repeat_rounds_and_wide_extra_all_to_self():
    """[灵力迷惑]：repeat=3 连续出手时 3 轮全打自身（不漏第 2/3 轮）；
    多目标 + [广域打击·2] 时主选与补选全部打自身且按总段数保留独立段。"""
    enemies = [make_unit(1, 10, 0, hp=BIG), make_unit(1, 11, 1, hp=BIG),
               make_unit(1, 12, 2, hp=BIG), make_unit(1, 13, 3, hp=BIG)]
    eng_rep = _make_engine(enemies)
    _add(eng_rep, ATTACKER, "灵力迷惑")
    hits_rep = _attack_hits(eng_rep, {"id": 106847, "count": 1, "repeat": 3, "multiplier": 0.01}, kind="normal")
    assert hits_rep == [(ATTACKER, 1), (ATTACKER, 2), (ATTACKER, 3)]

    eng_wide = _make_engine(enemies)
    _add(eng_wide, ATTACKER, "灵力迷惑")
    _add(eng_wide, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 2})
    hits_wide = _attack_hits(eng_wide, {"id": 207266, "count": 2, "multiplier": 0.01})
    assert hits_wide == [(ATTACKER, 1), (ATTACKER, 2), (ATTACKER, 3), (ATTACKER, 4)]


# ---- 6. 广域打击 Q1 & Q2：不扣减 ARG、按 duration 到期、扩展尾部与范围技能补选 ----

def test_wide_attack_multi_action_duration_keeps_full_arg_across_two_actions():
    """广域打击 Q1 官方口径：ARG 是增加的目标数而非点数池。
    duration={'unit': '出手', 'left': 2} 的 [广域打击·2] 在连续两次群体出手均完整 +2 目标，
    第 1 次出手后留 left=1 且 value 仍为 2，第 2 次出手后自然到期清除，第 3 次恢复基础 2 目标。"""
    enemies = [make_unit(1, 10 + i, i, hp=BIG) for i in range(5)]
    engine = _make_engine(enemies, seed=0)
    _add(engine, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 2}, params={"value": 2})
    skill = {"id": 207266, "count": 2, "multiplier": 1.0}

    hits1 = _attack_hits(engine, skill)
    assert len(hits1) == 4
    st = engine.statuses.get(ATTACKER, WIDE_ATTACK_STATUS)
    assert st is not None and st.params["value"] == 2 and st.duration["left"] == 1

    hits2 = _attack_hits(engine, skill)
    assert len(hits2) == 4
    assert engine.statuses.get(ATTACKER, WIDE_ATTACK_STATUS) is None

    hits3 = _attack_hits(engine, skill)
    assert len(hits3) == 2


def test_wide_attack_without_duration_removes_after_single_trigger():
    """兼容无 duration 的 [广域打击]：单次群体攻击触发后立即移除。"""
    enemies = [make_unit(1, 10 + i, i, hp=BIG) for i in range(4)]
    engine = _make_engine(enemies)
    _add(engine, ATTACKER, WIDE_ATTACK_STATUS, duration=None, params={"value": 1})
    skill = {"id": 207266, "count": 2, "multiplier": 1.0}
    assert len(_attack_hits(engine, skill)) == 3
    assert engine.statuses.get(ATTACKER, WIDE_ATTACK_STATUS) is None


def test_wide_attack_q2_general_extra_targets_sample_as_random_tail_not_fixed_pick_single():
    """广域打击 Q2：通用无规则群体技能在 random 模式下，[广域打击·1] 增加的第 3 位作为总目标尾部
    从剩余候选中随机抽（多 seed 下不锁死在次优对位），且首位始终保持 pick_single。"""
    enemies = [make_unit(1, 10 + i, i, hp=BIG) for i in range(6)]
    skill = {"id": 207266, "count": 2, "multiplier": 1.0}
    third_targets = set()
    for seed in range(12):
        engine = _make_engine(enemies, attacker_slot=6, seed=seed)
        _add(engine, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 1})
        hits = _attack_hits(engine, skill)
        uids = [uid for uid, _seg in hits]
        assert len(uids) == 3 and len(set(uids)) == 3
        assert uids[0] == "1:10"  # 首位稳定为对位 pick_single
        third_targets.add(uids[2])
    assert len(third_targets) >= 2


def test_wide_attack_with_row_rule_dedups_natural_row_and_supplements_from_other_rows():
    """自带范围规则（横排）叠加[广域打击·1]：主选先定自然横排并受[集中]并段，
    额外 1 位按自然目标去重从其余横排补选并同样受[集中]并段。"""
    enemies = [
        make_unit(1, 10, 0, hp=BIG),  # 横排0
        make_unit(1, 11, 3, hp=BIG),  # 横排0
        make_unit(1, 12, 1, hp=BIG),  # 横排1
    ]
    engine = _make_engine(enemies, attacker_slot=6)
    _add(engine, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 1})
    row_skill = {"id": 206802, "count": 3, "multiplier": 1.0, "target_rule": {"kind": "横排"}}
    # 无集中：横排0 2 位 + 额外补选横排1的 1:12 ⇒ 3 位互不相同
    hits = _attack_hits(engine, row_skill)
    assert set(uid for uid, _seg in hits) == {"1:10", "1:11", "1:12"}

    # 有[集中·全体]在 1:12：横排0的 2 个自然位 + 额外补选的 1:12 ⇒ 3 段全并到 1:12
    engine2 = _make_engine(enemies, attacker_slot=6)
    _add(engine2, "1:12", "集中·全体")
    _add(engine2, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 1})
    hits2 = _attack_hits(engine2, row_skill)
    assert hits2 == [("1:12", 1), ("1:12", 2), ("1:12", 3)]


# ---- 7. 边界回归锁：末位追击×范围技能、优先规则×隐身、解神×无关隐身/多解神、完整回合广域、范围随机补选 ----

def test_row_last_status_overrides_range_multi_target_skill_and_applies_focus():
    """集中⑤ 边界：[末位追击] 叠加自带 `横排` 范围规则的多目标技能时，仍覆盖为横排最后并套[集中]改写。"""
    enemies = [
        make_unit(1, 10, 0, hp=BIG),   # 横排0 前排
        make_unit(1, 11, 6, hp=BIG),   # 横排0 最后
        make_unit(1, 12, 1, hp=BIG),   # 横排1 前排
        make_unit(1, 13, 7, hp=BIG),   # 横排1 最后
    ]
    engine = _make_engine(enemies, attacker_slot=6)
    _add(engine, ATTACKER, ROW_LAST_STATUS)
    row_skill = {"id": 206802, "count": 2, "target_rule": {"kind": "横排"}}
    # 无集中：走横排最后（1:11 先，再 1:10），而不是横排从前向后 [1:10, 1:11]
    assert engine.pick_targets(engine.units[ATTACKER], row_skill, 2) == ["1:11", "1:10"]
    # 有[集中·全体]在 1:12：2 位全并段到 1:12
    _add(engine, "1:12", "集中·全体")
    assert engine.pick_targets(engine.units[ATTACKER], row_skill, 2) == ["1:12", "1:12"]


def test_priority_status_and_restraint_respect_hidden_unless_all_hidden():
    """集中⑥ × 隐身边界：`优先状态` 与 `优先克制` 在非全员隐身时不得越过[隐身]选隐身单位；全隐时隐身失效。"""
    enemies = [
        make_unit(1, 10, 0, hp=BIG),
        make_unit(1, 11, 1, hp=BIG),
        make_unit(1, 12, 2, hp=BIG),
    ]
    enemies[0]["element"], enemies[1]["element"], enemies[2]["element"] = 3, 2, 3
    # 优先状态：1:11 带标记但隐身，1:10/1:12 可见 ⇒ count=1/2 均不选隐身的 1:11
    eng_st = _make_engine(enemies, attacker_slot=6, seed=0)
    _add(eng_st, "1:11", "断业标记")
    _add(eng_st, "1:11", "隐身")
    st_skill = {"id": 9911, "count": 2, "target_rule": {"kind": "优先状态", "status": "断业标记"}}
    assert eng_st.pick_target(eng_st.units[ATTACKER], st_skill) == "1:10"
    assert set(eng_st.pick_targets(eng_st.units[ATTACKER], st_skill, 2)) == {"1:10", "1:12"}
    # 全员隐身 ⇒ 隐身失效，重新优先命中 1:11
    _add(eng_st, "1:10", "隐身")
    _add(eng_st, "1:12", "隐身")
    assert eng_st.pick_target(eng_st.units[ATTACKER], st_skill) == "1:11"
    picked_all_hidden = eng_st.pick_targets(eng_st.units[ATTACKER], st_skill, 2)
    assert picked_all_hidden[0] == "1:11" and len(picked_all_hidden) == 2

    # 优先克制：1:11 被克制但隐身，1:10/1:12 可见 ⇒ count=1/2 均不选隐身的 1:11
    eng_re = _make_engine(
        enemies, attacker_slot=6, seed=0, attacker_element=1,
        restraint={"coeffs": {"1": {"2": 1.5, "3": 1.0}}, "weak": 0.75, "strong": 1.5},
    )
    _add(eng_re, "1:11", "隐身")
    re_skill = {"id": 9912, "count": 2, "target_rule": {"kind": "优先克制"}}
    assert eng_re.pick_target(eng_re.units[ATTACKER], re_skill) == "1:10"
    assert set(eng_re.pick_targets(eng_re.units[ATTACKER], re_skill, 2)) == {"1:10", "1:12"}
    # 全员隐身 ⇒ 隐身失效，重新优先命中被克制的 1:11
    _add(eng_re, "1:10", "隐身")
    _add(eng_re, "1:12", "隐身")
    assert eng_re.pick_target(eng_re.units[ATTACKER], re_skill) == "1:11"
    picked_re_all_hidden = eng_re.pick_targets(eng_re.units[ATTACKER], re_skill, 2)
    assert picked_re_all_hidden[0] == "1:11" and len(picked_re_all_hidden) == 2


def test_jieshen_does_not_count_unrelated_hidden_enemy_and_covers_multiple_jieshen_targets():
    """集中⑧ 边界（2026-11-22 真机口径）：
    1) 任何[隐身]敌方（含隐身解神者与无关隐身者）均不计入阶段 1 自然目标配额（非全隐时）：
       - 1 隐身解神 + 1 可见 + 1 无关隐身 ⇒ 可见数=1 ⇒ count=3 只打 1 段；
       - 1 可见解神 + 1 可见 + 1 无关隐身 ⇒ 可见数=2 ⇒ count=3 打 2 段；
    2) 敌阵存在多只解神目标时依次覆盖各解神目标、余位锁定主解神目标，普通敌方 0 段。"""
    enemies = [
        make_unit(1, 10, 0, hp=BIG),  # 解神掌控
        make_unit(1, 11, 1, hp=BIG),  # 可见普通
        make_unit(1, 12, 2, hp=BIG),  # 无关隐身普通
    ]
    eng1 = _make_engine(enemies, attacker_slot=6)
    _add(eng1, ATTACKER, "解神印记")
    _add(eng1, "1:10", "解神掌控")
    _add(eng1, "1:10", "隐身")
    _add(eng1, "1:12", "隐身")
    assert eng1.pick_targets(eng1.units[ATTACKER], {"id": 9921, "count": 3}, 3) == ["1:10"]

    eng1_vis = _make_engine(enemies, attacker_slot=6)
    _add(eng1_vis, ATTACKER, "解神印记")
    _add(eng1_vis, "1:10", "解神掌控")
    _add(eng1_vis, "1:12", "隐身")
    assert eng1_vis.pick_targets(eng1_vis.units[ATTACKER], {"id": 9921, "count": 3}, 3) == ["1:10", "1:10"]

    # 敌阵 2 只带[解神印记]（1:10 在横排0，1:12 在横排2）+ 1 只普通可见（1:11）+ [集中·全体]在 1:11
    eng2 = _make_engine(enemies, attacker_slot=6)
    _add(eng2, ATTACKER, "解神掌控")
    _add(eng2, "1:10", "解神印记")
    _add(eng2, "1:12", "解神印记")
    _add(eng2, "1:11", "集中·全体")
    assert eng2.pick_targets(eng2.units[ATTACKER], {"id": 9922, "count": 3}, 3) == ["1:10", "1:12", "1:10"]


def test_wide_attack_full_turn_duration_persists_across_combo_actions_and_expires_on_turn_end():
    """广域打击 Q1 边界（对应信仰之力 duration={'unit':'完整回合','left':1}）：
    同一完整回合内连续两次群体出手均完整 +1 目标，完整回合结束时到期移除，下回合恢复基础目标数。"""
    enemies = [make_unit(1, 10 + i, i, hp=BIG) for i in range(5)]
    engine = _make_engine(enemies, seed=0)
    _add(engine, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "完整回合", "left": 1}, params={"value": 1})
    skill = {"id": 207266, "count": 2, "multiplier": 1.0}

    assert len(_attack_hits(engine, skill)) == 3
    assert engine.statuses.get(ATTACKER, WIDE_ATTACK_STATUS) is not None
    assert len(_attack_hits(engine, skill)) == 3
    assert engine.statuses.get(ATTACKER, WIDE_ATTACK_STATUS) is not None

    engine.end_turn(0)
    assert engine.statuses.get(ATTACKER, WIDE_ATTACK_STATUS) is None
    assert len(_attack_hits(engine, skill)) == 2


def test_wide_attack_with_row_rule_samples_random_tail_from_remaining_rows():
    """广域打击 Q2 边界：范围技能（横排）叠加[广域打击·1]在多只其余横排敌方下，
    multi_target_tail=random 按剩余候选随机抽尾部，不锁死在固定一格。"""
    enemies = [
        make_unit(1, 10, 0, hp=BIG),  # 横排0
        make_unit(1, 11, 3, hp=BIG),  # 横排0
        make_unit(1, 12, 1, hp=BIG),  # 横排1
        make_unit(1, 13, 2, hp=BIG),  # 横排2
        make_unit(1, 14, 4, hp=BIG),  # 横排1
        make_unit(1, 15, 5, hp=BIG),  # 横排2
    ]
    row_skill = {"id": 206802, "count": 3, "multiplier": 1.0, "target_rule": {"kind": "横排"}}
    extra_seen = set()
    for seed in range(12):
        engine = _make_engine(enemies, attacker_slot=6, seed=seed)
        _add(engine, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 1})
        hits = _attack_hits(engine, row_skill)
        uids = [uid for uid, _seg in hits]
        assert uids[:2] == ["1:10", "1:11"]
        assert len(uids) == 3 and uids[2] in {"1:12", "1:13", "1:14", "1:15"}
        extra_seen.add(uids[2])
    assert len(extra_seen) >= 2


# ---- 8. 2026-11-22 真机 39 场回归锁：连续出手×灵力迷惑、奇迹连打×灵力迷惑、float 广域打击与双份累加 ----

def test_confuse_persists_across_consecutive_repeat_actions_and_expires_after_last_hit():
    """灵力迷惑 Q1 真机 A 级（E2a l2u-e2a-mihuo-7607-6645 3/3）：
    6645 超杀「连续出手 3 次」整串视为 1 次「出手」；持有持续 1 次出手的[灵力迷惑]时，
    第 1/2/3 击全部自击，且仅在第 3 击结束后到期移除[灵力迷惑]。"""
    from aoqi_sim.plugins import load_dir
    plugins = load_dir("plugins")
    attacker = make_unit(0, 6645, 6, hp=BIG, atk_p=1000, atk_m=1000, race_id=6645, base_race_id=6645)
    attacker["plugins"] = ["精灵:6645:御界次元"]
    attacker["skills"]["ultimate"] = {"id": 206645, "count": 1, "multiplier": 0.01}
    attacker["vigour"] = 100
    enemy = make_unit(1, 10, 0, hp=BIG)
    engine = Engine(make_input([attacker, enemy]), plugins, judge=Judge(seed=0))
    engine.begin()
    uid = "0:6645"
    _add(engine, uid, "灵力迷惑", duration={"unit": "出手", "left": 1})

    before = len(engine.log)
    engine.execute(engine.units[uid], "ultimate", engine.skill_for(engine.units[uid], "ultimate"), from_queue=True)
    engine._drain_extra()
    damages = [e for e in engine.log[before:] if e["type"] == "伤害"]
    assert len(damages) == 3
    assert [e["target"] for e in damages] == [uid, uid, uid]
    assert not engine.statuses.has(uid, "灵力迷惑")


def test_confuse_expires_after_first_miracle_segment_in_miracle_chain():
    """灵力迷惑 Q1 真机 A 级（E2b l2u-e2b-mihuo-7076-7266 2/2）：
    [奇迹连打]每段奇迹独立计为 1 次「出手」；持有持续 1 次出手的[灵力迷惑]时，
    第 1 段奇迹自击并在段末到期清除[灵力迷惑]，第 2 段奇迹恢复正常攻击敌方。"""
    from aoqi_sim.plugins import load_dir
    plugins = load_dir("plugins")
    attacker = make_unit(0, 7269, 6, hp=BIG, atk_p=1000, atk_m=1000, race_id=7269, base_race_id=7269)
    attacker["skills"]["ultimate"] = {"id": 207269, "count": 1, "multiplier": 0.01}
    attacker["vigour"] = 100
    enemies = [make_unit(1, 10, 0, hp=BIG), make_unit(1, 11, 1, hp=BIG)]
    engine = Engine(make_input([attacker] + enemies), plugins, judge=Judge(seed=0))
    engine.begin()
    uid = "0:7269"
    _add(engine, uid, "奇迹连打")
    engine.miracle_own[uid] = "炎"
    engine.miracle_release[0] = ["炎", "光"]
    engine.miracle_held[uid] = {"炎", "光"}
    _add(engine, uid, "灵力迷惑", duration={"unit": "出手", "left": 1})

    before = len(engine.log)
    engine.execute(engine.units[uid], "ultimate", engine.skill_for(engine.units[uid], "ultimate"), from_queue=True)
    seg_hits = []
    cur = None
    for e in engine.log[before:]:
        if e["type"] == "奇迹段":
            cur = e["miracle"]
        elif e["type"] == "伤害":
            seg_hits.append((cur, e["target"]))
    # 第 1 段（炎之奇迹，count=1）全打自己；第 2 段（光之奇迹，count=2）全打敌方
    assert [t for m, t in seg_hits if m == "炎"] == [uid]
    light_targets = [t for m, t in seg_hits if m == "光"]
    assert len(light_targets) == 2 and all(t in ("1:10", "1:11") for t in light_targets)
    assert not engine.statuses.has(uid, "灵力迷惑")


def test_wide_attack_accepts_float_value_from_clauses_and_stacks_additive():
    """广域打击 float 值修复与同技多份按份叠加（2026-11-22 E4b 6840 34/34 全 4 目标 + 2026-11-23 E6c 6868 2/2 全 4 目标）：
    1) clauses.py 解析 [广域打击·1] 得到 params={'value': 1.0}（float），count=3 须完整补选到 4 位；
    2) 6868 206868 满 4 层 [轮回灵力] 同时挂出两份 max_stacks=1 的 [广域打击·1]（与 clauses.py 实际产物一致），
       StatusBook.add 须按份独立存储而非按 max_stacks=1 截断覆盖，count=2 须补选 +2 到 4 位，出手末一并到期清除；
    3) 异值异时长两份（[广域打击·1] 持续 1 次出手 + [广域打击·2] 持续 2 次出手）第 1 击累加 +3（2+3=5 位），
       第 2 击仅剩 [广域打击·2] 补选 +2（2+2=4 位），第 3 击全部到期恢复 2 位。"""
    enemies = [make_unit(1, 10 + i, i, hp=BIG) for i in range(5)]
    eng1 = _make_engine(enemies, seed=0)
    _add(eng1, ATTACKER, WIDE_ATTACK_STATUS, duration={"unit": "出手", "left": 1}, params={"value": 1.0})
    hits1 = _attack_hits(eng1, {"id": 206840, "count": 3, "multiplier": 1.0})
    assert len(hits1) == 4 and len({u for u, _ in hits1}) == 4

    # 精确复现 6868 206868 子句产物：max_stacks=1、value=1.0、两份不同 source（子句:6868:ultimate:1 / :2）
    eng2 = _make_engine(enemies, seed=0)
    eng2.add_status(ATTACKER, Status(
        WIDE_ATTACK_STATUS, "插件 子句:6868:ultimate:1", max_stacks=1,
        duration={"unit": "出手", "left": 1}, tags=("正面",), params={"value": 1.0},
    ), "插件 子句:6868:ultimate:1")
    eng2.add_status(ATTACKER, Status(
        WIDE_ATTACK_STATUS, "插件 子句:6868:ultimate:2", max_stacks=1,
        duration={"unit": "出手", "left": 1}, tags=("正面",), params={"value": 1.0},
    ), "插件 子句:6868:ultimate:2")
    assert len(eng2.statuses.get_all(ATTACKER, WIDE_ATTACK_STATUS)) == 2
    hits2 = _attack_hits(eng2, {"id": 206868, "count": 2, "multiplier": 1.0})
    assert len(hits2) == 4 and len({u for u, _ in hits2}) == 4
    assert eng2.statuses.get_all(ATTACKER, WIDE_ATTACK_STATUS) == []

    # 异值异时长并行独立计时：第 1 击 2+1+2=5 位，第 2 击 2+2=4 位，第 3 击 2 位
    eng3 = _make_engine(enemies, seed=0)
    eng3.add_status(ATTACKER, Status(
        WIDE_ATTACK_STATUS, "srcA", max_stacks=1,
        duration={"unit": "出手", "left": 1}, tags=("正面",), params={"value": 1.0},
    ), "srcA")
    eng3.add_status(ATTACKER, Status(
        WIDE_ATTACK_STATUS, "srcB", max_stacks=1,
        duration={"unit": "出手", "left": 2}, tags=("正面",), params={"value": 2},
    ), "srcB")
    h_a = _attack_hits(eng3, {"id": 206868, "count": 2, "multiplier": 1.0})
    assert len(h_a) == 5 and len({u for u, _ in h_a}) == 5
    h_b = _attack_hits(eng3, {"id": 206868, "count": 2, "multiplier": 1.0})
    assert len(h_b) == 4 and len({u for u, _ in h_b}) == 4
    h_c = _attack_hits(eng3, {"id": 206868, "count": 2, "multiplier": 1.0})
    assert len(h_c) == 2 and len({u for u, _ in h_c}) == 2
