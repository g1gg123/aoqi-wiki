"""排位赛本赛季守阵规则（id 20、22、23；规则每季可能更换，状态待验证）。"""
from ..jobs import base_job
from ..rules.target import row_of
from ..status import Status


SCENE_IDS = ("scene:专职强化", "scene:战意强化", "scene:同属干扰")
SOURCE_20 = "排位赛守阵规则 id 20"
SOURCE_22 = "排位赛守阵规则 id 22"
SOURCE_23 = "排位赛守阵规则 id 23"


def register(api):
    """一次启用模块内全部规则；引擎按预设 ID 调 register_scene。"""
    for scene_id in SCENE_IDS:
        register_scene(api, scene_id)


def register_scene(api, scene_id):
    if scene_id == "scene:专职强化":
        api.on("开战", _specialization_start)
        api.on("大回合开始", _specialization_round_start)
        api.on("受击后", _specialization_after_hit)
    elif scene_id == "scene:战意强化":
        api.on("开战", _willpower_start)
        api.on("完整回合结束", _willpower_turn_end)
        api.on("击杀", _willpower_kill)
    elif scene_id == "scene:同属干扰":
        api.on("开战", _same_element_start)
        api.on("受击后", _same_element_after_hit)
        api.on("完整回合结束后", _same_element_turn_end)
    else:
        raise ValueError("未知排位赛守阵规则：%s" % scene_id)


def _lineup(api):
    """上阵精灵按格子、uid 排序；契约参战，神使和异灵等不参与职业判定。"""
    out = []
    for unit in api.units(api.team, alive=False):
        relation = unit.spec.get("relation")
        if relation is None or relation.get("kind") == "契约":
            out.append(unit)
    return sorted(out, key=lambda unit: (unit.slot, unit.uid))


def _specialization_start(api, ctx):
    by_row = {}
    for unit in _lineup(api):
        by_row.setdefault(row_of(unit.slot), []).append(unit)
    api._paiwei_special_guards = {}
    api._paiwei_special_disabled = set()
    if len(by_row) != 3:
        return
    for row, units in by_row.items():
        shields = sorted((unit for unit in units if base_job(unit.spec.get("job")) == "神盾"),
                         key=lambda unit: (unit.slot, unit.uid))
        attackers = [unit for unit in units if base_job(unit.spec.get("job")) in ("神攻", "神速")]
        if shields and len(attackers) >= 2:
            guard = shields[0]
            api._paiwei_special_guards[row] = guard.uid
            for unit in attackers:
                api.add_status(unit.uid, Status("隐身", SOURCE_20, tags=("正面",)), SOURCE_20)


def _specialization_round_start(api, ctx):
    for row, uid in api._paiwei_special_guards.items():
        if row in api._paiwei_special_disabled:
            continue
        guard = api.unit(uid)
        if guard.hp < api.base_hp(uid) * 0.5:
            _disable_special_row(api, row)
            continue
        api.add_shield(uid, api.base_hp(uid), SOURCE_20)


def _specialization_after_hit(api, ctx):
    for row, uid in api._paiwei_special_guards.items():
        if (row not in api._paiwei_special_disabled
                and api.unit(uid).hp < api.base_hp(uid) * 0.5):
            _disable_special_row(api, row)


def _disable_special_row(api, row):
    api._paiwei_special_disabled.add(row)
    for unit in _lineup(api):
        if row_of(unit.slot) != row or base_job(unit.spec.get("job")) not in ("神攻", "神速"):
            continue
        api.remove_status_source(unit.uid, "隐身", SOURCE_20)


def _willpower_start(api, ctx):
    for unit in api.units(api.team, alive=False):
        api.add_shield(unit.uid, 2000000, SOURCE_22)


def _willpower_turn_end(api, ctx):
    if ctx["event_team"] != api.team:
        return
    for unit in api.units(api.team):
        if api.status_source(unit.uid, "战意激增", SOURCE_22) is not None:
            # 本规则状态没有持续时间，保留即为刷新；避免同名状态再次叠层。
            continue
        api.add_status(unit.uid, Status("战意激增", SOURCE_22, params={"value": 1.0}, tags=("正面",)),
                       SOURCE_22)


def _willpower_kill(api, ctx):
    target = ctx["target"]
    if target is None or target.team != api.team:
        return
    for unit in api.units(api.team, alive=False):
        api.remove_status_source(unit.uid, "战意激增", SOURCE_22)


def _same_element_start(api, ctx):
    lineup = _lineup(api)
    api._paiwei_interference_used = False
    if not lineup:
        api._paiwei_interference_element = None
        return
    first, last = lineup[0], lineup[-1]
    baseline = first if api.random() < 0.5 else last
    api._paiwei_interference_element = baseline.element
    for unit in api.units(api.team, alive=False):
        if unit.uid != baseline.uid:
            api.change_element(unit.uid, baseline.element, SOURCE_23)


def _same_element_after_hit(api, ctx):
    actor, target = ctx["actor"], ctx["target"]
    if (api._paiwei_interference_used or actor is None or target is None
            or target.team != api.team or actor.team == api.team):
        return
    same_element = [unit for unit in api.units(1 - api.team)
                    if unit.uid != actor.uid and unit.element == actor.element]
    if len(same_element) >= 3:
        return
    api._paiwei_interference_used = True
    api.change_resource(1 - api.team, "通灵之魂", -2, SOURCE_23)


def _same_element_turn_end(api, ctx):
    # 任一方结束完整回合后重置，钩子在该方完整回合的其他结束效果之后执行。
    api._paiwei_interference_used = False
