"""排位守阵防御之力（「查看守阵」响应 `16_6_2` 顶层 `bi`）→ 场景处理器。

排位守阵的玩家在游戏里只能选一条防御之力；官方表 `QCBuffConfig.BUFF_DETAIL` 共 26 条，
加载成 `src["qc_buffs"]`（`{id: {id, name, desc, handler}}`）。战报里看不出启用了哪条，
所以一律由守阵记录的 `buff_id` 或命令行 `--defense-buff` 指定。

**只接本赛季（2026-11-27）排位守阵出现的三条：22 战意强化、24 强敌限制、26 繁花成阵。**
官方表里的其他条目（含上赛季的 20 专职强化、23 同属干扰、25 多职协同）一律不接、不建模、
不登记未建模清单，只给一条警告。`scene_paiwei.py` 里旧的 20/23/25 处理器原样保留（历史回放还能用
`--scene-handler` 单独挂），只是不再被预设和本表引用。

本模块只是 id → 处理器名的对照表与来源记录，纯函数、不依赖引擎。处理器本体在
`aoqi_sim/handlers/scene_paiwei.py`。本赛季规格
`docs/superpowers/specs/2026-11-28-排位新赛季防御之力-design.md` 第 4 节。
"""

# 本赛季排位守阵的防御之力（2026-11-27 换季）；换季时改这里。
DEFENSE_BUFF_HANDLERS = {
    22: "scene:战意强化",
    24: "scene:强敌限制",
    26: "scene:繁花成阵",
}


def defense_buff_handler(buff_id):
    """防御之力 id → 场景处理器名；不在本赛季表里返回 None。buff_id 不是整数（含 bool）时抛 ValueError。"""
    if isinstance(buff_id, bool) or not isinstance(buff_id, int):
        raise ValueError("防御之力 id 应为整数（不含布尔值）：%r" % (buff_id,))
    return DEFENSE_BUFF_HANDLERS.get(buff_id)


def defense_buff_text(buff_id, name=None):
    """「防御之力 25（多职协同）」这类人读文案（警告与来源记录共用）。"""
    if name:
        return "防御之力 %s（%s）" % (buff_id, name)
    return "防御之力 %s" % buff_id


def defense_buff_name(qc_buffs, buff_id):
    """官方表 `qc_buffs` 里该条的名称；表缺失、没有该条或名称为空时返回 None（不写死文字兜底）。"""
    if not isinstance(qc_buffs, dict):
        return None
    row = qc_buffs.get(buff_id)
    if row is None:
        row = qc_buffs.get(str(buff_id))          # 键可能是 int 或 str，两种都试
    if isinstance(row, dict):
        name = row.get("name")
        if isinstance(name, str) and name:
            return name
    return None


def defense_buff_scene(buff_id, team, qc_buffs=None):
    """→ (handlers 列表, 来源记录 dict, 警告列表)。

    来源记录：{"team": team, "id": buff_id, "name": 官方名或 None, "handler": 处理器名或 None}
    buff_id 为 None：返回 ([], 来源记录（id/name/handler 都为 None）, [])，不警告。
    不在本赛季表里：handlers 为空，警告「防御之力 N（名称）不是本赛季的防御之力，模拟里不生效」。
    不写 `sources.unmodeled`，来源记录也没有 `modeled`/`reason` 字段（规格第 2 节）。
    """
    if isinstance(team, bool) or team not in (0, 1):
        raise ValueError("防御之力所属阵营应为 0 或 1：%r" % (team,))
    if buff_id is None:
        return [], {"team": team, "id": None, "name": None, "handler": None}, []
    name = defense_buff_name(qc_buffs, buff_id)
    handler = defense_buff_handler(buff_id)
    record = {"team": team, "id": buff_id, "name": name, "handler": handler}
    if handler is None:
        return [], record, ["%s不是本赛季的防御之力，模拟里不生效" % defense_buff_text(buff_id, name)]
    return [handler], record, []
