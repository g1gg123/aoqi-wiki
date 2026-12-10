"""通用对战引擎（骨架）：固定主循环 + 时机钩子 + 插件积木。

流程：开战 → 大回合（大回合开始 → 双方按常规队列轮流出手 → 大回合结束）→ 胜负。
具体规则由 aoqi_sim.rules 中的可替换模块决定，多数仍待研究，见 RULE_STATUS。
"""
import copy
from contextlib import contextmanager
import math
import re
from collections import defaultdict

from .assemble import companion_inherited_plugins
from .companion import CompanionError, companion_spec
from .damage import KINDS, attack_kind, clone_attack_kind
from .effects import NEEDS_TARGET, PluginError, apply_effect
from . import miracle as miracle_rules
from . import psychic_runtime
from .handlers import HandlerAPI, handler_for, load_handlers, load_scene_handlers
from .initial import BASE_VIGOUR
from .jobs import base_job
from .model import CONTRACT_KINDS, STATS, InputError, normalize_input
from .mods import LATE_ZONES, ULTIMATE_COUNTER, enhanced_destroy_reduction, status_mods, status_zone_mods, when_ok
from .plugins import (ATTACKED_COUNTER, ROUND_ATTACKED_COUNTER, ROUND_SKILL_COUNTER,
                      TRANSFORM_STATUS, _race_ids, granted_status_of, load_plugin,
                      matches, select)
from .rules import RULE_STATUS, merge_rules
from .rules.choice import choose_skill, vigour_after
from .rules.hit import hit_damage
from .rules.judge import Judge
from .rules.order import TurnQueue, first_side, queue_members
from .rules.target import (apply_focus, depth_of, pick_by_rule, pick_rest_random, pick_single,
                           pick_with_status)
from .status import (CLEAR_ON_ROUND, PER_ACTION, REMOVE_ON_UNBLOCKED_HIT, TRANSFORMED_STATUSES,
                     WIDE_ATTACK_STATUS, Status, StatusBook, is_no_action_status)

# ---- 时代包（EraPack）：微内核从 self.era 读时代策略 ----
# 灵初专属常量的权威定义已迁到 aoqi_sim/eras/lingchu.py；本模块仍 re-export 同名常量，
# 外部（inputs.py / lineup.py / replay.py / handlers/ / tools/ / 既有测试）的
# `from aoqi_sim.engine import WHITEBOARD_RACES`、`engine.SOUL_GAIN_REDUCERS` 一类写法完全不变。
from .era import default_era_id, get_era, list_eras
from .eras.lingchu import (COMBO_GRANT_LIMIT, DEATH_CLEARED_STATUSES, FORMATION_AFFIXES,
                           ROUND_RESET_PREFIXES, SHENSHEN_ROUND_COUNTER, SHENSHEN_ROUND_LIMIT,
                           SHENSHEN_SHIELD, SOUL_GAIN_REDUCERS, WHITEBOARD_RACES)
# ---- 物理瘦身（Track C）：纯数值公式与单位状态已迁出，这里原位 re-export ----
# 外部（replay.py / mods.py / handlers/ / tools/ / 既有测试）对下列名字的 import 与属性访问全部不变。
from .combat_math import (WHITEBOARD_FLOOR_BASE, WHITEBOARD_FLOOR_PERCENT, _f32, _int_or_none,
                          apply_ops, break_extra, damage_components, first_element_part,
                          predict_with_conditions, source_zone_components, whiteboard_floor_damage)
from .unit_state import UnitState

REPEAT_PREFIX = "连续出手:"                  # 待执行额外出手里「连续出手」带上原技能类别，如 连续出手:ultimate
# 变身为某单位的状态名（参数 source 为来源单位 uid，revert 为「出手」时在持有者本次出手结束后变回）
MORPH_STATUS = "变身"
# 持有者死亡时清除的状态（`LINGCHU_ERA.death_cleared_statuses`）
# 每完整回合全阵「获得[连携]」的次数上限（`LINGCHU_ERA.combo_grant_limit`；官方 EntryConfigXML【连携】
# 「1个完整回合内全阵精灵最多合计获得4次[连携]」，而【连携储备】转换也算一次「获得」，共用这 4 次）
# ——以上两类取值已迁到 aoqi_sim/eras/lingchu.py，本模块只 re-export。
# 技能子句插件 ID（常规槽为 子句:<raceId>:<normal|ultimate>:N，技能簿为 子句:<raceId>:<skill_id>:N）：
# 变身时复制来源单位的、关闭持有者自身的；不匹配 legend（天命）子句。
SKILL_CLAUSE_ID = re.compile(r"^子句:\d+:(?:normal|ultimate|\d+):")
# 异灵超杀的额外出手类型（规格第二节 A2）：不消耗异灵自身的气势
ALIEN_EXTRA = "异灵超杀"
MAX_EVENTS = 20000
MAX_DEPTH = 30
# Engine.consume_status 会碰到的状态名清单（2026-11-17 二轮修复登记，纠正「只扫储备类 5 名」的错误前提）：
# 前 10 个在调用点写字面量，最后 2 个由积木参数传名（「结算欣欣蒸荣」）。这份清单只用于「按次数消耗」审查，
# 不驱动引擎逻辑；新增 consume_status 调用点时必须同步这里（tests/sim/test_l0_mechanisms.py 有防漂移锁，
# 会从 engine.py / effects.py 源码扫显式传名的调用点逐一比对）。
CONSUMED_STATUS_NAMES = (
    "回气储备", "连携储备", "待发连携", "异灵超杀", "瞬杀", "元素火种",
    "金玉团子", "气势之种", "灵盾之种", "危机信号",
    "欣欣蒸荣", "圣庭之种",
)
# 写入效果给予者（giver）的白名单事件类型
GIVER_EVENT_TYPES = frozenset(("状态", "状态结束", "灵盾", "灵盾减少", "回血", "气势", "伤害", "变身", "伴生"))
# [血冠之力]首次达到 3 点给国王的选目标覆盖（持续 1 个完整回合）：按默认目标的横排打纵深最大的 1 位
ROW_LAST_STATUS = "末位追击"
# 噬神灵界（灵初专属）：盾值 / 每大回合上限 / 计数名，引擎从 `LINGCHU_ERA.metadata` 读（默认回退这三个常量）
# 每个大回合开始时清零的计数名前缀（`LINGCHU_ERA.round_reset_prefixes`）
# 令「获得通灵之魂」减少的阵营资源（`LINGCHU_ERA.soul_gain_reducers`）
# 白板精英 raceId（`LINGCHU_ERA.whiteboard_races`）
# 白板保底伤害的攻击修正/百分数（3600 / 5）与 whiteboard_floor_damage 已迁到 aoqi_sim/combat_math.py
# （Track C 物理瘦身）：本模块顶部 import 原位 re-export，engine.WHITEBOARD_FLOOR_BASE 等写法不变。


class SimulationError(RuntimeError):
    pass


class _BattleOver(Exception):
    def __init__(self, winner, reason):
        Exception.__init__(self, reason)
        self.winner, self.reason = winner, reason


# ---- 物理瘦身（Track C）：单位状态与纯数值公式已迁出，这里原位 re-export ----
# UnitState  → aoqi_sim/unit_state.py（面板/加成/读数口，行为逐字一致）
# _f32 / _int_or_none / whiteboard_floor_damage → aoqi_sim/combat_math.py
# from aoqi_sim.engine import UnitState / _f32 / whiteboard_floor_damage 全部仍然有效。


# M1（R2-A1）：复合属性查表键的解析已提升为 `combat_math.first_element_part`，这里保留同名别名，
# 既有引用（`from aoqi_sim.engine import _first_element_part`、单测与引擎内部调用点）全部仍然有效。
_first_element_part = first_element_part


class Engine(object):
    def __init__(self, battle_input, plugins, judge=None, max_events=MAX_EVENTS, handlers=None, scene_handlers=None,
                 block_observer=None):
        self.input, self.warnings = normalize_input(battle_input)
        scene = self.input["scene"]
        # 时代包（EraPack）：输入顶层可选的 "era"（如 "example_next"），缺省 "lingchu" ——
        # 既有输入不带该字段时行为完全不变；未知时代直接报错，不做静默回退。
        self.era_id = self.input.get("era") or default_era_id()
        try:
            self.era = get_era(self.era_id)
        except KeyError:
            raise InputError("未注册的时代包：%s（已注册：%s）"
                             % (self.era_id, "、".join(list_eras())))
        # 三层规则合并：DEFAULT_RULES -> era.default_rules -> scene.rules（场景覆盖优先，
        # 仍走 rules.merge_rules 的逐键覆盖与取值校验；灵初 era.default_rules 为空 ⇒ 结果不变）。
        merged_rules = dict(self.era.default_rules or {})
        merged_rules.update(scene["rules"] or {})
        self.rules = merge_rules(merged_rules)
        # 灵初专属机制（噬神灵界）的三个口径：由时代包 metadata 给出，缺省回退模块常量
        meta = self.era.metadata or {}
        self._shenshen_shield = meta.get("shenshen_shield", SHENSHEN_SHIELD)
        self._shenshen_round_limit = meta.get("shenshen_round_limit", SHENSHEN_ROUND_LIMIT)
        self._shenshen_round_counter = meta.get("shenshen_round_counter", SHENSHEN_ROUND_COUNTER)
        self.judge = judge or Judge(scene["seed"])
        self.max_events = max_events
        # 惰性缓存：按阵营的「开战固定生命加成」之和（见 opening_hp_bonus）与逐单位反推出的基础生命值上限
        self._opening_hp_bonus = None
        self._derived_base_hp = {}
        self._transform_origin_race = {}          # [变身契约] 变身前的种族（出手结束还原用）
        # [战意激增] 的实例记账（Phase 3 batch1 §2.6 / Phase 4 P2-1）：出手开始时身上的那份参与本次倍率、
        # 出手末消耗；「攻击前」期间新获得的几份由 strike 补进**每一段**的倍率（只按 id 排除出手前已有份）。
        self._willpower_at_action_start = set()
        # 是否正处于「一次出手的攻击段结算」中：只有这种上下文才补「攻击前」新获得的[战意激增]，
        # 单独调用 strike（单测、毁灭伤害旁路）不受影响。
        self._willpower_in_action = 0
        # 已化身为通灵形态的单位（官方「化身为通灵形态」；见 change_race 的 source == "通灵形态"）
        self.psychic_form_uids = set()
        # 重放：[命运骤临]「立刻通灵」的待发预测（阵营 → 通灵师 uid），到己方下个完整回合末发「通灵预测」
        self.pending_forced_psychics = {}
        # 重放的安全身份同步明细（不写 log，见 sync_identity）
        self.identity_syncs = []
        # 状态簿必须在建立单位**之前**就绪：UnitState.stat() 会经 status_mods() 读 self.statuses，
        # 而单位的时代资源（ResourceSpec.stat_scale）在 _new_unit 里就要按属性算初值。
        # 2026-11-25 复核修复：此前 self.statuses 在单位循环之后才创建 ⇒ 任何带 stat_scale 的
        # EraPack 都会在 Engine(...) 构造期抛 AttributeError（灵初 resource_specs 为空，不受影响）。
        self.statuses = StatusBook()
        self.units = {}
        for spec in self.input["units"]:
            self._new_unit(spec)
        self.resources = {0: {}, 1: {}}
        # 时代阵营资源（EraPack.resource_specs 里 scope="team" 的那些）：{阵营: {资源名: 当前值}}。
        # 与开战输入里的 scene.resources 分开存放（后者是灵初的通灵之魂/闪避灵力等既有资源）。
        self.team_era_resources = {0: {}, 1: {}}
        self.psychic_total = {0: 0, 1: 0}          # 阵营整场累计消耗的通灵之魂（通灵累计消耗条件使用）
        self.turn_actors = {0: [], 1: []}
        self.team_action_history = {0: [], 1: []}     # 各阵营整场的出手单位顺序（不随完整回合清空）
        self._vigour_paid = set()                  # 本次出手里已经拿过「受击回气」的目标（多段只加一次）
        for team in (0, 1):
            for name, r in scene["resources"][str(team)].items():
                self.resources[team][name] = {"value": r.get("value", 0), "max": r.get("max")}
        # 每个阵营「曾经持有过某状态」的单位（获得时记录，死亡或状态被移除后仍保留）：
        # 供条件 team.status_all_dead（「己阵所有带有[X]的精灵都死亡」）判断
        self.status_holders = {0: {}, 1: {}}
        self.unit_counters = defaultdict(int)     # (uid, 名称) → 计数：战意、龙魂等
        self.block_observer = block_observer      # 重放读取扣除前的格挡之力；默认不收集
        self.dodge_observer = None                # 重放比较注入前的闪避概率；默认不收集
        self.immune_observer = None               # 重放只比较免疫标记；不注入免疫结果
        self.execute_target_stack = []            # 每层出手实际受击的唯一目标
        self.execute_preserve_status_stack = []   # 每层出手中被绕过或被免疫优先挡下的防御状态
        # 每层出手里「各目标最后一段受击事件」与「受击钩子里被打死的目标」（第十七轮：受击按出手×目标扣）
        self.execute_hit_record_stack = []
        self.shared_status_sequence = 0            # 同来源每次发放全阵共享状态的序号
        self.shared_status_pools = {}              # (来源, 序号) → 状态名、剩余次数、持有者
        self.crit_threshold_units = set()
        # 「变为克制…的属性（持续1次出手）」（灵初亚咪 7390 天命）：登记属性改写，出手结束后变回
        self.pending_element_restores = []
        # 奇迹五王（aoqi_sim/miracle.py）：阵营释放顺序表、单位持有的奇迹与专属奇迹、当前段的奇迹与额外效果次数。
        # 释放顺序表只记已经共缔过的奇迹（[灵初·奇迹共缔]），段序 = 释放顺序表里本单位持有的奇迹
        self.miracle_release = {0: [], 1: []}
        self.miracle_held = defaultdict(set)
        self.miracle_own = {}
        self.current_miracle = None
        self.current_miracle_extra = 0
        # 变身为他人（规格第三节）：被关闭的插件绑定下标、每个持有者当前开启的变身绑定与自身技能子句绑定。
        # 绑定列表只追加、不删除（限次计数按下标记录），关闭时记入 _binding_off，见 begin_morph / _sync_morphs
        self._binding_off = set()
        self._morph_on = {}
        self._morph_off = {}
        self._morph_index = {}
        # 最近一段直接攻击的预测伤害（[杀神戮魂]「等于本次攻击伤害50%」在独立运行时用它兜底）
        self.last_predicted_damage = None
        self.complete_turns = 0                   # 双方完整回合合计
        # 「每个大回合可成功触发N次」（修诺 7700）：概率积木的判定次数与成功次数，供 limit.success 只在成功时计额度
        self.roll_attempts = 0
        self.roll_success = 0
        self.team_turns = {0: 0, 1: 0}            # 各阵营自己的完整回合数
        # 本大回合内各阵营已完成第几个自己阵营的完整回合（音织 6722 英雄技 306722 的
        # 「第1、3个己阵完整回合结束时」用它判定；每个大回合开始时清零，见 begin_round）
        self.round_team_turns = {0: 0, 1: 0}
        self.last_turn_side = None                 # 上一个开始完整回合的阵营（闪避灵力只在换边时扣）
        self.round_element_ults = defaultdict(int)  # (阵营, 属性) → 本大回合超杀次数（大回合开始清零）
        self._in_start = False                    # 正在执行开战钩子（见 _snapshot_hold）
        self.powers = {}                          # (uid, 强化之力/抵抗之力) → 本大回合剩余
        self.current_kind = None                  # 当前（最近一次）出手的技能类别
        # 出手开始时的「是否已变身」快照（第 2 批 C）：owner.transformed 条件在有出手上下文时读它，
        # 避免同一次「出手结算后」钩子里先挂上的[变身契约]让后面的子句误以为本次已变身。
        self.action_transformed = {}              # uid → bool（只在这次出手期间存在）
        self.current_vigour_before = None         # 当前这次出手开始时的气势，额外出手各自重新记录
        self.current_skill_id = None              # 当前（最近一次）出手的技能 ID
        self.current_targets = []                 # 当前出手的目标 uid（含出手前钩子）
        self.current_skill = None                 # 当前（最近一次）出手的技能条目
        # 本次出手的实际每段倍率（只读，供 [血冠眷属] 这类「获得等于本次攻击伤害倍率的资源」读取；
        # 含技能倍率提升与出手前的强化倍率；辅助技等没有直接攻击的出手为 None）。不改伤害结算
        self.current_action_multiplier = None
        self.current_target_count = 0             # 本次出手的实际受击目标数量（重放时可取战报值）
        self.current_action_critical = False       # 本次完整出手是否至少触发一次暴击
        self.current_action_no_attack = False      # 本次出手是否为纯辅助无攻击形态技能（圣剑/圣盾形态）
        self.team_round_effects = []               # 独立计数的阵营回合末效果实例
        self.current_from_queue = False           # 当前出手是否来自常规队列（否则是连续出手）
        # 本次出手全部克制攻击段的「技能倍率 × 克制 × 暴击 × 格挡」合计（2026-12-04 Wave 15 F2 起；
        # 旧口径只加技能倍率。每次 `_execute` 开头复位 ⇒ 余数不跨出手）
        self.current_restrained_multiplier = 0.0
        # 本次出手里「未被免疫/闪避/格挡」的目标 uid（「出手目标数大于等于4」类条件的口径，规格 §3.4 C4）
        self._effective_targets = set()
        self.reported_conditions = set()          # 已经报过「不支持」的（条件, 单位），避免重复刷屏
        self.reported_restraint = set()            # 属性克制的同一原因、同一单位只报一次
        # 按极限战斗力选目标、候选全部缺 power_max 的统一提示（第 2 批 F3）：同一场同一条只写一次
        self.power_fallback_reported = set()
        self.combo_used = {0: 0, 1: 0}            # 本完整回合已「获得[连携]」的次数（直接授予与储备转换共用）
        self.first_team = None                    # 整场的先手方（第一个大回合决定）
        # 2026-12-03（A-2）：受击方 uid → 本场累计承受的「毁灭伤害等效倍率百分数」。
        # 只给 `value_from_destroy` 积木读取（307616 碧穹王誓的「攻击伤害与毁灭伤害」合计），
        # 不改变任何既有判定。
        self.destroy_points = {}
        self.pending_extra = []                   # 待执行的额外出手 [(uid, 类型)]
        self.acting_extra = None                  # 正在执行的额外出手类型
        self.plugin_registry = plugins or {}
        self.bindings = self._bind(self.plugin_registry)
        self.psychic_external = False             # 重放按战报触发通灵时为真：通灵管理器只收魂、不自行触发
        # 重放时用战报玩家层魂数播种过的阵营：通灵技的「开战」收魂不再执行第二次（E 系列第 2 轮 R5）
        self.psychic_souls_from_report = set()
        # 重放按战报同步随机选人结果（2026-10-27）：{显示串 buffId: [引擎 uid, …]}，只在这一条记录执行期间挂着，
        # 纯模拟时始终为 None。取值方见 plugins._random_pick；收集方见 replay._report_status_gains
        self.report_status_gains = None
        self.report_status_record = None          # 当前挂着的战报同步属于哪条记录（诊断文案用）
        self.report_status_sync_notes = []        # 战报获得者与候选对不上时的中文诊断（重放收进 diagnostics）
        self.psychic_report_callback = None        # 重放在回合末预测后、状态递减前应用战报通灵事件
        # 通灵管理器排在专属处理器前面：同一完整回合末先判定通灵（研究：雷的诏令排在通灵之后）
        self._handler_registry = load_handlers() if handlers is None else handlers
        self._psychic_bind_notes = []             # 通灵师一个都没绑上的阵营，begin() 里报 unsupported
        self.handler_bindings = self._bind_psychics() + self._bind_handlers(self._handler_registry)
        registry = load_scene_handlers() if scene_handlers is None else scene_handlers
        for team in (0, 1):
            for sid in scene["handlers"][str(team)]:
                if sid not in registry:
                    raise InputError("阵营 %d 的场景处理器 %s 不存在" % (team, sid))
                api = HandlerAPI(self, None, team=team)
                register_scene = getattr(registry[sid], "register_scene", None)
                if register_scene is None:
                    registry[sid].register(api)
                else:
                    register_scene(api, sid)
                self.handler_bindings.append(api)
        self.counters = defaultdict(int)
        # 「不同精灵」计数器（积木 改计数 的 unique_actor）：(阵营, 计数名) → 已计入的行动者 uid 集合。
        # 2026-11-24 M4-5 G3：英雄技 307602「己阵累计**4位不同精灵**释放超杀」需要按行动者去重，
        # 旧写法按次数累计，同一只连放 4 次也会触发。名单只在同名计数被 set 重置时清空。
        self.counter_actors = {}
        self.round = 0
        self.turn = 0
        self.queue = TurnQueue()
        self.halt_on_end = True
        self._ended = False
        self.depth = 0
        self.log = []
        self.unsupported_list = []
        self._formation_affix_applied = False
        self._formation_units = set()
        # 当前效果主体栈（技能结算压出手者、插件触发器压插件持有者、词条附带效果压状态持有者）
        self.giver_stack = []
        # 本次出手里阵亡的单位（见 execute 与 _trigger_links）
        self.deaths_this_action = set()
        # 只有重放（战报会在记录末复活该单位）才让「本次出手里刚阵亡」的持有者排[待发连携]；
        # 纯模拟里阵亡单位不会被这样复活，放行只会白占每完整回合 4 次的连携额度（E 系列第 2 轮验收）
        self.links_allow_fresh_dead = False
        # 排队中的额外完整回合开启原因与来源：(side, uid[, phase]) → [{"opener": opener, "source": source}, ...]
        # 2026-11-17 ENG-4：同一单位同一大回合可能有多个立即回合（[抢占先机] + 其它额外回合），
        # 这里按排队顺序各存一条、逐个弹出；用单键覆盖会让[抢占先机]的记账落到别的立即回合上。
        self._pending_turn_openers = {}
        self._current_opener_source = None
        # 本次完整回合是不是[抢占先机]的强制普攻回合：只由 _play_round 按当轮 opener 写入（None = 不在模拟回合内）。
        # 不在模拟回合内（重放 / 直接调用 choose_kind）保持现有语义，避免改变重放与单测口径。
        self._preempt_turn = None
        # 本大回合 begin_round 已就绪可立即普攻的[抢占先机]持有者；大回合途中新获得的不加入本集合，留待下一大回合
        self._preempt_armed_uids = set()
        # 时代子系统的初始化钩子（灵初三个子系统都是空实现 ⇒ 不产生任何事件、不改任何状态）
        self._emit_era("on_init")

    @contextmanager
    def _giver_scope(self, uid):
        """效果主体作用域：技能结算压出手者、插件触发器压插件持有者、词条附带效果压状态持有者。"""
        self.giver_stack.append(uid)
        try:
            yield
        finally:
            self.giver_stack.pop()

    def _giver(self):
        return self.giver_stack[-1] if self.giver_stack else None

    def _mark_turn_opener(self, side, uid, opener, source=None, phase=None):
        key = (side, uid, phase) if phase else (side, uid)
        self._pending_turn_openers.setdefault(key, []).append({"opener": opener, "source": source})

    def _take_turn_opener(self, side, uid, phase=None):
        """按排队顺序取出一个 opener 记账（同一单位同一大回合的多个立即回合各取各的，ENG-4）。"""
        key = (side, uid, phase) if phase else (side, uid)
        entries = self._pending_turn_openers.get(key)
        if not entries:
            return None
        info = entries.pop(0)
        if not entries:
            self._pending_turn_openers.pop(key, None)
        return info

    def _turn_opener(self, side, uid):
        if self.queue.extra:
            info = self._take_turn_opener(side, uid) or {"opener": "额外完整回合", "source": None}
            self._current_opener_source = info.get("source")
            return info["opener"]
        info = self._take_turn_opener(side, uid, "front")
        if info is not None:
            self._current_opener_source = info.get("source")
            return info["opener"]
        if uid not in self.queue.queues.get(side, []):
            info = self._take_turn_opener(side, uid, "back")
            if info is not None:
                self._current_opener_source = info.get("source")
                return info["opener"]
        info = self._take_turn_opener(side, uid)
        if info is not None:
            self._current_opener_source = info.get("source")
            return info["opener"]
        self._current_opener_source = None
        return "regular"

    def _new_unit(self, spec):
        """按单位输入（开战输入或伴生单位模板）建立战斗状态：英雄技的定值/比例修正、状态修正的读取函数。"""
        hero = self.input["heroes"].get(str(spec["team"]))
        u = UnitState(spec, hero)
        if hero:
            for k in STATS:
                u.flat[k] += hero.get("stats") or 0
            u.hero_up = float(hero.get("damage_up") or 0.0)
            u.hero_down = float(hero.get("damage_taken_down") or 0.0)
            if self.rules["hero_rates"] == "add":
                u.flat["伤害提升"] += u.hero_up
                u.flat["受伤减少"] += u.hero_down
        zoned = self.rules["source_zones"] == "mul"
        u.status_mods = (lambda uid: lambda: status_mods(self.statuses.all(uid), zoned=zoned))(u.uid)
        if zoned:
            u.status_zone_mods = (lambda uid: lambda: status_zone_mods(self.statuses.all(uid)))(u.uid)
        self.units[u.uid] = u
        # 单位侧时代资源的初值（开战时静默播种，事件由 begin() 的 _init_era_resources 统一发）
        self._seed_unit_era_resources(u)
        return u

    def _bind(self, plugins):
        """绑定插件：返回 [(插件, 阵营, 持有者 uid 或 None, 参数)]。"""
        out = []
        for spec in self.input["units"]:
            out.extend(self._bind_spec(spec, plugins))
        for team in (0, 1):
            for pid in self.input["scene"]["plugins"][str(team)]:
                if pid not in plugins:
                    raise InputError("阵营 %d 的场景插件 %s 不存在" % (team, pid))
                out.append((plugins[pid], team, None, self._params(plugins[pid], {}, "阵营 %d" % team)))
        return out

    def _bind_spec(self, spec, plugins=None):
        """一只单位的插件绑定：单位插件可写成 {"id", "params"}；带 "plugin" 的是内联插件，按插件格式校验后直接使用。"""
        plugins = self.plugin_registry if plugins is None else plugins
        out = []
        for item in spec["plugins"]:
            pid, given = (item, {}) if isinstance(item, str) else (item["id"], item.get("params") or {})
            if isinstance(item, dict) and "plugin" in item:
                try:
                    plugin = load_plugin(item["plugin"], "单位 %s 的内联插件" % spec["uid"])
                except PluginError as e:
                    raise InputError(str(e)) from None
                if plugin["id"] != pid:
                    raise InputError("单位 %s 的内联插件 ID %s 与 %s 不一致" % (spec["uid"], plugin["id"], pid))
            elif pid in plugins:
                plugin = plugins[pid]
            elif pid.startswith("元素技:") and ":plugin" not in pid and pid.count(":") == 1:
                # 2026-11-23（F19）：元素技「2.」段由 plugins/element/ 实现，inputs 按白名单挂
                # 「元素技:<技能号>」。插件暂缺时只记一条警告，不让整场装配失败。
                self.warnings.append("单位 %s 的元素技插件 %s 不存在，本次只改属性" % (spec["uid"], pid))
                continue
            else:
                raise InputError("单位 %s 引用了不存在的插件 %s" % (spec["uid"], pid))
            try:
                params = self._params(plugin, given, "单位 %s" % spec["uid"])
            except InputError:
                # activate_on_gain 的词条在「获得状态时」才绑定（见 add_status）；参数要到发放时才能
                # 确定（例如[圣庭之种]的 caster = 发放这个状态的精灵）。装配期静态绑定拿不到发放者，
                # 又不允许把参数改成可选，所以这里跳过静态绑定，等获得状态时用 status.giver 填参。
                if plugin.get("activate_on_gain"):
                    self.warnings.append("单位 %s 的词条 %s 需要发放状态时才能确定的参数，改为获得状态时绑定"
                                         % (spec["uid"], pid))
                    continue
                # G3（2026-11-24 裁定）：元素技 / 赋能技插件缺施放者时只记 warning 并跳过，
                # 不允许 params.caster=None 让整场开战抛 InputError 崩掉（装配层已优先跳过，
                # 这里是外部输入 / 旧输入的最后一道保险）。
                declared = plugin.get("params") or {}
                if "caster" in declared and given.get("caster") is None:
                    self.warnings.append("单位 %s 的插件 %s 缺少施放者 caster，本次跳过"
                                         % (spec["uid"], pid))
                    continue
                raise
            out.append((plugin, spec["team"], spec["uid"], params))
        return out

    def _bind_psychics(self):
        """有通灵技规则（spec["psychic"]）的单位绑定通用通灵管理器，按 (格子, uid) 顺序。

        阵营的生效通灵技已知（scene.active_psychic）时只绑定这一位：未选中的通灵师不收魂、不通灵
        （试用 2026-10-07 B1/B2：法纳斯 + 伏妖，只有选中的一方通灵）。未知时全部绑定。
        绑定的 uid 记在 bound_psychics 里，供「己阵/敌阵生效通灵师」这类选择器使用。
        生效通灵技已设定却一个通灵师都没绑上时（阵型代码写了皮肤号又无法归一，或该阵营没有通灵师）
        要报 unsupported：此前是静默跳过，整场 0 次通灵却毫无提示。"""
        out = []
        self.bound_psychics = {0: [], 1: []}
        # 通灵管理器是灵初时代专属：新世代（enable_lingchu_psychic=False）整体不启用，
        # 既不绑定处理器也不报「没有匹配的通灵师」，零开销跳过。
        if not self.era.enable_lingchu_psychic:
            return out
        active = (self.input.get("scene") or {}).get("active_psychic") or {}
        for spec in sorted(self.input["units"], key=lambda s: (s["slot"], s["uid"])):
            chosen = active.get(str(spec.get("team")))
            if spec.get("psychic") and chosen is not None and _int_or_none(spec["psychic"].get("skill_id")) != chosen:
                continue
            if spec.get("psychic"):
                api = HandlerAPI(self, spec["uid"])
                psychic_runtime.register(api, spec["psychic"])
                out.append(api)
                self.bound_psychics[spec["team"]].append(spec["uid"])
        for team in (0, 1):
            chosen = active.get(str(team))
            if chosen is not None and not self.bound_psychics[team]:
                # 此时 log / unsupported_list 还没初始化（在 __init__ 后段），先记下来、begin() 开战时再报：
                # 此前是静默跳过，整场 0 次通灵却毫无提示。
                self._psychic_bind_notes.append((team, chosen))
        return out

    def trigger_psychic(self, team, uid, source, consumed=None):
        """触发通灵：消耗该阵营全部真实通灵之魂，计数，触发「通灵」时机（上下文带本次消耗量）。

        consumed 为战报给出的消耗量（重放用）；不给时取引擎当前真实值。返回记录的事件。
        """
        value = self.resources.get(team, {}).get("通灵之魂", {}).get("value", 0)
        if value:
            self.change_resource(team, "通灵之魂", -value, "通灵消耗")
        consumed = value if consumed is None else consumed
        self.psychic_total[team] += consumed  # 重放时累计战报消耗量，正常模拟时累计实际消耗量
        self.unit_counters[(uid, "通灵次数")] += 1   # 先计数：本次「通灵」时机里 owner.psychic_nth 已含本次
        event = {"type": "通灵", "unit": uid, "team": team, "consumed": consumed, "engine_value": value,
                 "nth": self.unit_counters[(uid, "通灵次数")], "source": source}
        self._emit(event)
        self.fire("通灵", actor=self.units[uid], target=None, event_team=team, event_psychic=consumed)
        return event

    def _bind_handlers(self, registry):
        """按 (格子, uid) 顺序为单位登记专属处理器；raceId 不在注册表中时报错。"""
        out = []
        for spec in sorted(self.input["units"], key=lambda s: (s["slot"], s["uid"])):
            for h in spec["handlers"]:
                mod = registry.get(int(h.split(":")[1])) or handler_for(spec, registry)
                if mod is None:
                    raise InputError("单位 %s 的处理器 %s 不存在" % (spec["uid"], h))
                api = HandlerAPI(self, spec["uid"])
                mod.register(api)
                out.append(api)
        return out

    @staticmethod
    def _params(plugin, given, who):
        declared = plugin.get("params") or {}
        unknown = sorted(set(given) - set(declared))
        if unknown:
            raise InputError("%s 的插件 %s 没有参数 %s" % (who, plugin["id"], "、".join(unknown)))
        out = dict(declared)
        out.update(given)
        for k, v in sorted(out.items()):
            if v is None:
                raise InputError("%s 的插件 %s 缺少参数 %s" % (who, plugin["id"], k))
        return out

    # ---- 主循环 ----
    def run(self):
        scene = self.input["scene"]
        try:
            self.begin()
            self._check_end()
            for n in range(1, scene["max_rounds"] + 1):
                self._play_round(n)
            winner, reason = 1 - scene["challenger"], "回合上限"
        except _BattleOver as over:
            winner, reason = over.winner, over.reason
        if not self._ended:
            self._emit({"type": "结束", "winner": winner, "reason": reason})
        return {"winner": winner, "reason": reason, "rounds": self.round, "log": self.log,
                "unsupported": self.unsupported_list, "warnings": self.warnings,
                # 2026-12-03（B-3）：透出整场先手方（0/1），供推荐器统计 first_side_rate；
                # 战斗没走到大回合时为 None（不猜）。
                "first_side": self.first_team,
                "final": {uid: {"hp": u.hp, "max_hp": u.max_hp, "shield": u.shield, "vigour": u.vigour,
                                "alive": u.alive} for uid, u in self.units.items()},
                "rules": self.rules, "rule_status": RULE_STATUS}

    def end_battle(self, winner, reason):
        """场景主动结束；重放只记录首次应结束的位置，继续按战报执行。"""
        if not self._ended:
            self._emit({"type": "战斗结束" if self.halt_on_end else "战斗应结束",
                        "winner": winner, "reason": reason})
            self._ended = True
        if self.halt_on_end:
            raise _BattleOver(winner, reason)

    POWERS = ("强化之力", "抵抗之力")

    def _refill_powers(self):
        """强化之力、抵抗之力恢复到面板值：开战与每个大回合开始时（强化之力是否恢复待验证）。"""
        for u in self.units.values():
            for kind in self.POWERS:
                self.powers[(u.uid, kind)] = u.panel.get(kind) or 0

    def pay_power(self, uid, kind, value, source):
        """够则扣除并返回 True，不够返回 False；都记录事件。"""
        left = self.powers.get((uid, kind), 0)
        paid = left >= value
        if paid:
            self.powers[(uid, kind)] = left - value
        self._emit({"type": "消耗", "unit": uid, "what": kind, "value": value, "before": left,
                    "paid": paid, "source": source})
        return paid

    def begin(self):
        for team, chosen in self._psychic_bind_notes:
            self.unsupported("阵营 %d 的生效通灵技 %s 没有匹配的通灵师，本场不会通灵"
                             % (team, chosen), "通灵技")
        self._psychic_bind_notes = []
        self._emit({"type": "开战"})
        self._apply_formation_affixes()
        self._refill_powers()
        # 时代资源的开战初始化（灵初 resource_specs 为空 ⇒ 直接返回，不产生任何事件）
        self._init_era_resources()
        # 按养成面板判断，不含关卡与阵型加成（同类的防暴率≥200% 规则已核对：关卡加成不计入）
        self.crit_threshold_units = {u.uid for u in self.units.values() if (u.panel.get("暴击率") or 0) >= 1.5}
        for team in (0, 1):
            # 异灵不参与龙尊：只按本体分配权能（2026-10-09 秩序异灵修正规格 A5 的双保险）
            dragons = [u for u in self.units.values() if u.team == team and "龙尊" in u.tags
                       and (u.spec.get("relation") or {}).get("kind") != "异灵"]
            missing_power = [u for u in dragons
                             if not (isinstance(u.spec.get("power_max"), (int, float))
                                     and not isinstance(u.spec.get("power_max"), bool))]
            if not missing_power:
                dragons = sorted(dragons, key=lambda u: (-u.spec["power_max"], u.slot, u.uid))[:2]
            elif len(dragons) > 2:
                # 官方口径是「极限战力最高的 2 位」，缺数据时只能退回全部持有：3 只及以上才与口径不同
                self.unsupported("阵营 %d 有 %d 只龙尊但缺少极限战斗力，[龙尊权能] 按全部持有处理"
                                 % (team, len(dragons)), "龙尊觉醒")
            for u in dragons:
                self.add_status(u.uid, Status("龙尊权能", "龙尊觉醒", tags=("正面",)), "龙尊觉醒")
        # 携带/天觉召唤/书灵是灵初时代专属：由 era.enable_lingchu_carry 门控，
        # 保持原有「书灵 → 开战钩子 → 天觉召唤」的精确顺序与事件流（零回归）。
        self._in_start = True
        try:
            if self.era.enable_lingchu_carry:
                from . import carry_runtime
                carry_runtime.before_opening(self)
            self.fire("开战")
            if self.era.enable_lingchu_carry:
                from . import carry_runtime
                carry_runtime.after_opening(self)
        finally:
            self._in_start = False
        self._emit_era("on_battle_start")
        # 格挡之力只在开战按面板换算一次，放在开战钩子之后：团队格挡这类开战属性加成要算进来
        # （条件修正的格挡率不参与换算，它只在具体结算里生效）。
        for u in self.units.values():
            points = math.floor(((u.panel.get("格挡率") or 0) + u.mod("格挡率")) * 600)
            if points > 0:
                self.add_counter(u.uid, "格挡之力", points, "格挡率")

    def _apply_formation_affixes(self):
        """开战时应用双方阵型加成；力量加值落到随后恢复的阵营资源面板。"""
        if self._formation_affix_applied:
            return
        affixes = self.input["scene"]["formation_affix"]
        for team in (0, 1):
            affix = affixes[str(team)]
            if affix is None:
                self.unsupported("阵营 %d 的阵型加成未提供，按无属性加成计" % team, "阵型加成")
                continue
            if affix == 0:
                continue
            for unit in self.units.values():
                if unit.team != team:
                    continue
                self._apply_unit_formation_affix(unit)
        self._formation_affix_applied = True

    def _apply_unit_formation_affix(self, unit):
        """单单位应用本方阵型，不继承主人修正，也不重复处理已在场单位。

        比例类加成（1/2/3 档）按 `floor(面板[属性] × 比例)` 折成**定值**加到 flat 上：
        b1-ji-right-2 精灵试用 2026-10-26 反推发现游戏取整，逐点相等；规则
        `formation_affix_rounding="exact"` 时退回旧算法（比例加到 rate 上）。
        """
        if unit.uid in self._formation_units:
            return
        self._formation_units.add(unit.uid)
        affix = self.input["scene"]["formation_affix"][str(unit.team)]
        for stat, value, mode in (self.era.formation_affixes or {}).get(affix, ()):
            if mode == "power":
                unit.panel[stat] = (unit.panel.get(stat) or 0) + value
                self._emit({"type": "效果", "effect": "属性加成", "unit": unit.uid, "key": stat,
                            "value": value, "mode": "flat", "source": "阵型加成"})
            elif mode == "rate" and self.rules["formation_affix_rounding"] == "floor":
                base = unit.panel.get(stat) or 0
                self.add_bonus(unit.uid, stat, math.floor(base * value), "flat", "阵型加成")
            else:
                self.add_bonus(unit.uid, stat, value, mode, "阵型加成")

    def initialize_entry(self, unit):
        """开战后登场的独立单位补齐通用初始化；格挡仍在全部开战钩子后统一折算。

        天觉按普通契约的阵型作用范围处理，尚无天觉单独作用范围的真实战报证据。
        暴击阈值读取自身养成面板，阵型的暴击定值保存在 flat 中，不参与资格判断。
        """
        self._apply_unit_formation_affix(unit)
        for kind in self.POWERS:
            self.powers[(unit.uid, kind)] = unit.panel.get(kind) or 0
        if (unit.panel.get("暴击率") or 0) >= 1.5:
            self.crit_threshold_units.add(unit.uid)

    def _max_vigour(self, unit):
        """目标自身的气势满值：输入显式给出 `max_vigour` 时用它，否则回退规则阈值。

        r29-l1-passive-q3（2026-11-16）实证：服务端判「满气势」用的是**目标自身**的
        `maxPower`（客户端 getter `ultSuperSkillNo > 0 ? 150 : 100`），不是全局 100。
        `6802-4450-1` R1 `act 11` 灵初 6802 命中气势 `130 ∈ [100, 150)` 的 4450
        （`maxPower=150`）仍 `att_vgs='50'`、`avg=180`；同场 R3 `act 42` 命中气势 `150`
        的 4450 则 `att_vgs='0'`、`avg=150`。`6802-5025-1/2` 同样在 `130` 给 `+50 → 180`。
        未显式设置 `max_vigour` 的既有输入（95 场与单测）一律回退 `ult_threshold`，
        行为逐位不变。
        """
        value = unit.spec.get("max_vigour")
        if value is not None:
            return value
        return self.rules["ult_threshold"]

    def _round_restore_target(self, uid):
        """大回合开始「回满气势」的恢复目标：自身满气势 + 插件声明的额外恢复（气贯星河 +20）。

        E 系列第 2 轮（2026-10-21）证据：第 2、3 大回合开始时 7580/7616/7573 战报气势 120、
        7560（有[灵初被动]但实际没有气贯星河）100；已经 120/130 的单位不再增加。说明气贯星河的「额外获得 20 点」
        并入了灵初被动的回满目标，而不是在回满（100）之后再叠加——否则会得到 140（e10-b #17/#36、
        e11-a #18/#32、e11-b #17/#18/#31/#32、e5 #34/#58、e8 #24/#40、恶 #17）。待验证。
        满气势本身按目标自己的 `_max_vigour`（r29：`maxPower=150` 的单位回满到 150）。
        """
        target = self._max_vigour(self.units[uid]) if uid in self.units else self.rules["ult_threshold"]
        for plugin, _team, holder, params in self.bindings:
            if holder != uid:
                continue
            bonus = plugin.get("restore_vigour_bonus")
            if isinstance(bonus, str) and bonus.startswith("$"):
                bonus = params.get(bonus[1:])
            if isinstance(bonus, (int, float)) and not isinstance(bonus, bool):
                target += bonus
        return target

    def begin_round(self, n):
        """大回合开始：按存活单位建队，灵初被动回满气势，再触发钩子（钩子可以改队列）。返回先手方。"""
        self.round = n
        self._emit({"type": "大回合开始"})
        if self.era.enable_lingchu_carry:
            from . import carry_runtime
            carry_runtime.begin_round(self)
        self._reset_era_resources("round_begin")
        self.round_element_ults.clear()
        # 2026-12-03（A-2）：按大回合清零未消费的毁灭等效倍率累计，避免跨大回合泄漏
        self.destroy_points.clear()
        # 「本大回合内第几个己阵完整回合」按大回合重新数（[净化]类「第1、3个己阵完整回合结束时」）
        self.round_team_turns = {0: 0, 1: 0}
        for u in self.units.values():
            self.unit_counters[(u.uid, "本大回合超杀次数")] = 0
            self.unit_counters[(u.uid, "本大回合出手次数")] = 0
            self.unit_counters[(u.uid, self._shenshen_round_counter)] = 0
        prefix, suffix = ROUND_SKILL_COUNTER.split("%d")
        for key in list(self.unit_counters):
            if key[1].startswith(prefix) and key[1].endswith(suffix):
                self.unit_counters[key] = 0
        self._refill_powers()
        # 每大回合清零的单位/阵营计数（[净穹灵力]的移除额度、[无极灵力]的层数标记）
        for key in list(self.unit_counters):
            if key[1].startswith(tuple(self.era.round_reset_prefixes or ())):
                self.unit_counters[key] = 0
        # 「每个大回合开始时层数清空」的状态：带 CLEAR_ON_ROUND 参数的状态整份移除，层数随之归零
        # （第 4 批 G2，[无极灵力]）。用状态参数声明、由这里统一处理，不在引擎里写状态名特判。
        for uid in list(self.units):
            for status in list(self.statuses.all(uid)):
                if (status.params or {}).get(CLEAR_ON_ROUND):
                    self.remove_status_instance(uid, status, "大回合开始清空")
        if self.first_team is None:              # 先手方在第一个大回合按全员速度决定，整场不变（2 种阵容配置实测）
            # 与 `lineup.TEAM_SPEED_KINDS` 同一谓词：只计主体（relation 为 None）。克隆虽然开战就存在，
            # 但战报玩家层 `sp` 不含克隆——16 场真实 PVP 里 7 组先手因此被翻转（2026-11-29 复核）。
            speed = {t: sum(u.speed or 0 for u in self.units.values()
                            if u.team == t and u.alive
                            and (u.spec["relation"] or {}).get("kind") is None) for t in (0, 1)}
            self.first_team = first_side(speed, self.rules["first"], self.input["scene"]["challenger"])
        first = self.first_team
        self.queue.start_round(queue_members(self.units.values()), self.rules["order"], first)
        if n > 1:                                # 灵初被动：大回合开始时回满气势（第 1 个大回合除外）
            for u in sorted(self.units.values(), key=lambda x: (x.team, x.slot, x.uid)):
                if not (u.alive and self.statuses.has(u.uid, "灵初被动")):
                    continue
                target = self._round_restore_target(u.uid)
                if u.vigour < target:
                    self.change_vigour(u.uid, target - u.vigour, "灵初被动")
        for u in self.units.values():
            if not u.alive:
                continue
            vigour_supplies = self.statuses.get_all(u.uid, "气势补给")
            for supply in vigour_supplies:
                amount = supply.params.get("value", 0)
                if "rate" in supply.params:
                    amount = math.floor(self.rules["ult_threshold"] * supply.params["rate"])
                if amount:
                    self.change_vigour(u.uid, amount, "气势补给")
            if vigour_supplies:
                self.remove_status(u.uid, "气势补给", "气势补给")
        # [生命补给] 独立于存活判定：战报实证 `ebi=200209` 的「死→活」共 66 例
        # （bi_44722972598 #49/#50 的 0:2188/1:1350/1:988、bi_44723244304 #40/#41 的
        #  0:2188/0:2092/1:2239/1:1756，涵盖 25%/75%/定值 100 万三类），
        # 都发生在「大回合开始时」且当事人当时已阵亡 ⇒ 生命补给按 revive=True 结算。
        # 气势补给仍只对存活单位生效（两者按同一份状态发放，但结算口径不同）。
        for u in self.units.values():
            supplies = self.statuses.get_all(u.uid, "生命补给")
            if not supplies:
                continue
            for supply in supplies:
                if "rate" in supply.params:
                    # 百分数按面板生命（精灵试用：苍芜灵王 6790 上限 = 面板 × 3，[生命补给·50%] 回 floor(面板 × 50%)）
                    base = self.known_base_hp(u.uid)
                    if base is None:
                        self.unsupported("%s 没有面板生命，无法计算生命补给" % u.uid, "生命补给")
                        continue
                    amount = math.floor(base * supply.params["rate"])
                else:
                    amount = supply.params.get("value", 0)
                self.heal(u.uid, amount, "生命补给", revive=not u.alive)
            self.remove_status(u.uid, "生命补给", "生命补给")
        self._preempt_armed_uids.clear()
        self.fire("大回合开始")
        self._emit_era("on_round_begin", n)
        # [抢占先机]：大回合开始时立刻普攻 1 次（大回合开始钩子里获得的当回合生效，其他时机获得的留到下 1 个
        # 大回合开始；2026-11-15 r26-l0-preempt-v3 实证：回合中由[钥启神光]获得的[抢占先机]在本回合后续常规回合
        # 仍放超杀而不提前消耗，留到下一大回合开始时插队普攻）；按完整回合计，立即开始、优先于常规队列。
        # **份数未建模（2026-11-17 ENG-1，待裁定）**：同一大回合开始持 ≥2 份时仍只排 1 个立即回合（状态整份移除）；
        # 机制卡 L0-抢占先机 §2 明写「纯模拟保持『立即回合优先、一次普攻』，未建模、待验证」，219 场语料里
        # 没有任何单位持有 31126/31127 ⇒ 在拿到「持 2 份 → 打 2 次立即普攻」的真机记录或官方原文直证前不改行为。
        # **立即回合的先后口径（2026-11-24，P3 靶点 A 修复）**：immediate 是跨阵营 FIFO，且优先于常规队列，
        # 所以「双方同一时点都拿到立即回合时谁先」必须有一个与阵营编号无关的口径。此前这里按
        # (team, slot, uid) 遍历 ⇒ 队 0 的立即回合永远排在队 1 前面，与先手方无关：纯阵营编号偏置。
        # 实证（f21-f3-c 完全对称 2v2 镜像局）：原实现翻 challenger / order / 队伍标签后仍然
        # 29/30 判队 0 胜；队 0 的[集中·全体]在第 2 个己阵完整回合前叠到 3 层，队 1 的那份被对方
        # 完整回合递减到 0 后重新挂成 2 层 ⇒ 从第 1 个大回合起两队就不对称了。
        # 现口径与本大回合常规队列一致：**先手方（first）的立即回合在前**，同方内仍按 (slot, uid)。
        # 只改「同时获得时谁先」，不新增机制假设，不动[抢占先机]的份数口径。
        for team in (first, 1 - first):
            for u in sorted(self.units.values(), key=lambda x: (x.slot, x.uid)):
                if u.team != team or not u.alive:
                    continue
                if self.statuses.has(u.uid, "抢占先机"):
                    # 交替指针口径（Phase 2 项 2）：[抢占先机] 的立即回合**只有在该单位不是
                    # 本方常规队列队首时**才不推进交替指针（真·插队）；它本来就是队首时按常规回合
                    # 处理、照常推进。两侧真机证据都要能对上，才不是拿一个反例换另一个：
                    # ① 不推进（插队）：f21-e14-e15 record 9 = 0:3372 拿到[抢占先机]额外回合
                    #    （queue_after 里仍留在队 0 第 6 位、不消耗队位），record 10 紧接着仍是
                    #    队 0 的 0:3375 常规回合（队首弹出）⇒ 插队没有把指针交给对方。
                    # ② 推进（队首）：r28-l1-final/l1-passive-q3-6802-150-1 的 #9/#13/#15 —
                    #    4819 大回合开始拿到[抢占先机]立刻普攻（130→180，pr1），随后 #13 是
                    #    6802（另一队，pr1），#15 才回到 4819 超杀（180→0，pr2）⇒ 队首单位的
                    #    立即回合照常推进，与常规回合同义。该链由 test_l1_engine_gaps 锁定。
                    queue = self.queue.queues.get(team) or []
                    self.queue.grant_now(team, u.uid, advance=bool(queue) and queue[0] == u.uid)
                    self._preempt_armed_uids.add(u.uid)
                    self._mark_turn_opener(team, u.uid, "抢占先机", "抢占先机")
                    self._emit({"type": "效果", "effect": "额外回合", "unit": u.uid, "team": team,
                                "when": "大回合开始", "source": "抢占先机"})
        return first

    def end_round(self):
        self._emit({"type": "大回合结束"})
        self.fire("大回合结束")
        self._restore_pending_elements("大回合")
        for uid in sorted(self.units):
            changed = self.statuses.get(uid, "属性被改")
            original = changed.params.get("orig") if changed is not None else None
            self._tick(uid, "大回合")
            if changed is not None and not self.statuses.has(uid, "属性被改"):
                self.change_element(uid, original, "属性被改到期")
        self._emit_era("on_round_end", self.round)

    def end_turn(self, side):
        """一方的一个完整回合结束：结束钩子 → 所有结束钩子结算后的钩子 → 该方状态按「完整回合」递减 → 连携计数清零。"""
        self.team_turns[side] += 1
        self.round_team_turns[side] = self.round_team_turns.get(side, 0) + 1
        # 「持续N个完整回合（双方完整回合都计）」的状态先递减：钩子里新获得的这类状态因此能活到下一个完整回合结束
        for unit in sorted(self.units.values(), key=lambda x: (x.slot, x.uid)):
            self._tick(unit.uid, "双方完整回合")
        self.fire("完整回合结束", event_team=side)
        self.fire("完整回合结束后", event_team=side)
        for item in list(self.team_round_effects):
            if item["team"] != side:
                continue
            self.change_resource(side, item["resource"], item["value"], item["source"])
            item["turns"] -= 1
            if item["turns"] <= 0:
                self.team_round_effects.remove(item)
        if self.psychic_report_callback is not None:
            self.psychic_report_callback(side)
        self.complete_turns += 1
        if self.complete_turns in (10, 20):
            for uid in sorted(self.crit_threshold_units):
                if self.units[uid].alive:
                    self.add_bonus(uid, "暴击率", 0.2, "flat", "暴击率阈值")
        for u in sorted(self.units.values(), key=lambda x: (x.slot, x.uid)):
            self._tick(u.uid, "完整回合" if u.team == side else "对方完整回合")
        self.combo_used[side] = 0
        self.turn_actors[side].clear()
        self._emit({"type": "完整回合结束", "team": side, "team_turn": self.team_turns[side]})
        self._emit_era("on_turn_end", side, self.team_turns[side])

    def begin_turn(self, side, uid=None, opener=None):
        """一方完整回合开始前：先触发「完整回合开始」时机（[命运渺远]解除计数用它递减），
        再只在从对方切换到这一方时消耗闪避灵力（己阵连续的完整回合，含额外完整回合、
        契约精灵的回合，不再重复扣）；为零时不生成无意义的资源事件。

        依据：以战报玩家层 buff 200141「通用-闪避灵力」挂上/移除时刻为准，试用 trial-28～31 七场里
        「换边才扣」6 场 0 处不符、1 场 5 处；「每个常规完整回合都扣」在无契约版一场 46 处不符。"""
        if opener is None:
            opener = self._turn_opener(side, uid)
            opener_source = getattr(self, "_current_opener_source", None)
        elif opener == "regular":
            opener_source = None
            # 只丢掉与这一个常规回合对应的一条记账：重放把[抢占先机]的立即回合当成大回合首条常规记录
            # （replay 在 begin_round 之后清空 queue.immediate），所以「队首是抢占先机」这条到此作废；
            # 其余记账（通灵立即出手等）要留给后面真正的额外回合取来源，不能整键清空（F1/F5，2026-11-17）。
            head = (self._pending_turn_openers.get((side, uid)) or [None])[0]
            if head is not None and head.get("opener") == "抢占先机":
                self._take_turn_opener(side, uid)
        else:
            # 到这里有两种来源：_play_round 已经用 _turn_opener 取过记账（来源写进 _current_opener_source）；
            # 重放则自己合成 opener（replay.py 传「额外完整回合（战报）」）而从不调用 _turn_opener，
            # 此时按队首记账回退取来源——但队首若是[抢占先机]就必须留着给它的那个回合（ENG-4，F1）。
            opener_source = getattr(self, "_current_opener_source", None)
            if opener_source is None and self._preempt_turn is None:
                head = (self._pending_turn_openers.get((side, uid)) or [None])[0]
                if head is not None and head.get("opener") != "抢占先机":
                    opener_source = self._take_turn_opener(side, uid).get("source")
        # 行动轮（完整回合）开始的资源重置：写在事件之前，让 on_turn_begin 读到清零后的值
        self._reset_era_resources("turn_begin", team=side, uid=uid)
        # 本回合的 opener 记到引擎上：psychic_runtime._is_immediate_turn 要靠它区分「立即出手回合」
        # （通灵「然后立刻出手1次」/ [抢占先机]，不是完整回合）与「额外完整回合」（大回合初/完整回合后/
        # 大回合末，仍然是完整回合，照常结算「己阵完整回合结束后」的收魂规则）。
        # 2026-12-02 Wave5 靶点 1：bi_44723024834 真机记录 31（6986 「完整回合后额外完整回合」结束时
        # proa=12, prob=6, vc=6）证明这类额外完整回合要收魂；引擎原先只因它走 immediate 队列就早退不收。
        self.current_turn_opener = opener or "regular"
        self._emit({"type": "完整回合开始", "team": side, "team_turn": self.team_turns[side] + 1,
                    "opener": opener or "regular", "opener_source": opener_source})
        # 「完整回合内受到攻击次数」（[生灵赐福]判定）：每个完整回合开始清零；同一完整回合里的
        # 多段攻击、连携、连击都累加（女娲超杀自带 2 次[连携]），待验证
        for unit in self.units.values():
            self.unit_counters[(unit.uid, ROUND_ATTACKED_COUNTER)] = 0
        self.fire("完整回合开始", event_team=side)
        self._emit_era("on_turn_begin", side, self.team_turns[side] + 1)
        if side == self.last_turn_side:
            return
        self.last_turn_side = side
        value = self.resources.get(side, {}).get("闪避灵力", {}).get("value", 0)
        if value > 0:
            cost = max(400, math.floor(value * 0.5))
            self.change_resource(side, "闪避灵力", -cost, "完整回合开始前")

    def new_shared_status_pool(self, source, name, count, unit=None):
        """为一次「加状态」积木执行建立独立共享次数池。

        unit：扣次单位（「加状态」的 shared_unit 字段）。None = 旧行为（按状态自身的 duration 在
        「受击」/「受到攻击」时机扣）；写「出手」时该池只由「消耗状态」积木扣（见 consume_status），
        受击类时机一律不扣 —— 2026-11-24 M4-5 G2：英雄技 306840「持续3次出手，全阵共享触发次数」
        若按受击扣次，神攻精灵挨一次打就会平白消耗全阵的出手额度。
        """
        self.shared_status_sequence += 1
        key = (source, self.shared_status_sequence)
        self.shared_status_pools[key] = {"source": source, "name": name, "remaining": count,
                                         "holders": set(), "unit": unit}
        return key

    def add_shared_status_holder(self, key, uid):
        pool = self.shared_status_pools.get(key)
        if pool is not None:
            pool["holders"].add(uid)

    def discard_empty_shared_status_pool(self, key):
        pool = self.shared_status_pools.get(key)
        if pool is not None and not pool["holders"]:
            self.shared_status_pools.pop(key, None)

    def _forget_shared_status_holder(self, key, uid):
        pool = self.shared_status_pools.get(key)
        if pool is None:
            return
        pool["holders"].discard(uid)
        if not pool["holders"]:
            self.shared_status_pools.pop(key, None)

    def _remove_shared_pool(self, key):
        pool = self.shared_status_pools.pop(key, None)
        if pool is None:
            return
        for uid in sorted(pool["holders"]):
            if self.statuses.remove_shared(uid, key):
                self._emit({"type": "状态结束", "unit": uid, "name": pool["name"],
                            "source": pool["source"]})

    def _consume_shared_statuses(self, uid, unit, preserve=(), only_pools=None):
        """按共享状态自身的持续单位消耗次数池。

        only_pools：只扣这些 key 的池（出手末按出手扣时传「最后一段受击结算完时的池集合」，
        出手之后新建立的池不会被凭空扣一次）。
        """
        preserve = set(preserve)
        keys = {status.shared_key for status in self.statuses.all(uid)
                if status.shared_key is not None and status.name not in preserve
                and (only_pools is None or status.shared_key in only_pools)
                and ((unit == "受击" and (status.duration is None
                                         or status.duration["unit"] == "受击"))
                     or (unit == "受到攻击" and status.duration is not None
                         and status.duration["unit"] == "受到攻击"))}
        consumed = []
        for key in sorted(keys):
            pool = self.shared_status_pools.get(key)
            if pool is None:
                self.statuses.remove_shared(uid, key)
                consumed.append({"source": key[0], "index": key[1], "remaining": 0})
                continue
            if pool.get("unit") is not None and pool["unit"] != unit:
                # 该池声明了别的扣次单位（时渊之力=出手）：受击/受到攻击时机不扣（2026-11-24 M4-5 G2）
                continue
            pool["remaining"] -= 1
            consumed.append({"source": key[0], "index": key[1], "remaining": pool["remaining"]})
            if pool["remaining"] <= 0:
                self._remove_shared_pool(key)
        return consumed

    def _finish_received_attack(self, uid, preserve=(), hook_dead=False, status_ids=None, pool_keys=None,
                                settled=()):
        """一次出手的所有段结算后，按目标消耗「受击」「受到攻击」类次数并递减时长。

        第十七轮（2026-11-09）改口径：「持续N次受击」的消耗单位由「每段」改为「每次出手 × 每个目标」——
        同一出手对同一目标多段只消耗 1 次（依据 L3-2a / l3nr-a1 / l3nr-c2，见
        `docs/research/2026-11-09-第十七轮-引擎机制-实现说明.md`）；与「持续N次攻击」= 按出手、
        以及 `_on_hit_vigour` 的「受击按出手计」保持一致。规则项 `hit_tick="per_segment"` 可一键回到旧口径。

        hook_dead：该目标的最后一段在「受击」钩子里被打死（旧代码在 `strike` 里早退、不递减「受击」）。
        旧口径下被伤害打死的目标照常递减（`strike` 在 `_apply_damage` 之后才递减），所以这里只在
        「钩子内死亡」这一格保持不递减，其余（含本段被打死、闪避）照常递减。

        status_ids / pool_keys：该目标**最后一段受击结算完**时的「受击类状态实例 id 集合」与「共享池 key 集合」
        （见 `_note_hit_baseline`）。出手之后（「出手后」「出手结算后」钩子）才挂上的「持续N次受击」不在其中 ⇒
        不会在本次出手末被凭空消耗一次（旧代码的按段递减同样碰不到它们）。None = 不做过滤。

        返回本次「受击」共享池的消耗记录（`per_segment` 口径或钩子内死亡时为 None）。
        """
        consumed = None
        if self.rules["hit_tick"] == "per_action" and not hook_dead:
            self._tick(uid, "受击", preserve=preserve, only=status_ids)
            # 共享池扣次：同一出手里跨到下一个不同目标时已由 `_settle_shared_pool_on_target_switch`
            # 当场扣过（2026-11-22 l3f-4a 真机：跨目标立刻破池），这里只补扣还没结算的目标。
            if uid not in set(settled):
                consumed = self._consume_shared_statuses(uid, "受击", preserve=preserve,
                                                         only_pools=pool_keys)
        self._consume_shared_statuses(uid, "受到攻击", preserve=preserve)
        self._tick(uid, "受到攻击", preserve=preserve)
        return consumed

    def _note_hit_baseline(self, uid):
        """记下该目标「本段受击结算完」时的受击类状态实例与共享池，供出手末的按出手扣使用。"""
        if not self.execute_hit_record_stack:
            return
        frame = self.execute_hit_record_stack[-1]
        frame["status_ids"][uid] = {id(status) for status in self.statuses.all(uid)}
        frame["pool_keys"][uid] = set(self.shared_status_pools)

    def _settle_shared_pool_on_target_switch(self, uid):
        """同一出手内跨到「下一个不同目标」时，前一个目标的「受击」共享池扣次**立即结算**。

        真机 A 级铁证（2026-11-22 `l3f-4a-pool1-multiseg-1/2`，2/2 场一致）：R1 `#5` `7056` 授予全阵女性
        1 次共享 `[免疫]`（持有者 `7056` + `7410`）；R1 `#6` `6802` 单次出手 `206802` 打中 `7056`（t0）与
        `7410`（t1）：**`t0 7056 isIm=1`（吃掉共享池）、`t1 7410 isIm=0`（当次出手内立刻破池掉盾**
        `-896,189`/`-920,750`）**。⇒ `remaining=1` 的池不能在整次出手末尾才扣，否则同一出手会同时免疫
        两个目标（旧行为：两个目标都 isIm=1）。

        口径：**同一目标的连续多段仍合并为 1 次**（该目标不再出现于后续段时才结算一次）；
        `per_segment` 回退口径、出手之外的单独 `strike`（`_consume_hit_segment` 当场扣）都不受影响。
        「受击」类**状态时长**递减仍留在出手末的 `_finish_received_attack`（只把共享池扣次提前）。
        """
        if self.rules["hit_tick"] != "per_action" or not self.execute_hit_record_stack:
            return
        frame = self.execute_hit_record_stack[-1]
        if uid in frame["shared_settled"] or uid in frame["hook_dead"]:
            return                      # 已结算；或该目标在「受击」钩子里被打死（沿用旧的不递减格）
        if uid not in frame["pool_keys"]:
            return                      # 本次出手还没有结算过该目标的受击段
        frame["shared_settled"].add(uid)
        preserve = ()
        if self.execute_preserve_status_stack:
            preserve = self.execute_preserve_status_stack[-1].get(uid, ())
        consumed = self._consume_shared_statuses(uid, "受击", preserve=preserve,
                                                 only_pools=frame["pool_keys"].get(uid))
        event = frame["events"].get(uid)
        if event is not None:
            event["shared_pool"] = consumed

    def _hit_tick_per_action(self):
        """「受击」是否按出手×目标扣：规则项为 per_action，且当前在出手帧内（出手外的单次 strike 自成一次出手）。"""
        return self.rules["hit_tick"] == "per_action" and bool(self.execute_target_stack)

    def _note_hit_segment(self, uid, event, consumed):
        """登记一次受击段：按出手扣时把消耗留到出手末回填，按段扣时直接写进本段事件。

        `shared_pool` 只在**该目标本次出手最后一段**的事件上回填（旧口径是每段各写一次剩余次数）。
        """
        if event is None:
            return
        if consumed is not None:
            event["shared_pool"] = consumed
            return
        if self.execute_hit_record_stack:
            self.execute_hit_record_stack[-1]["events"][uid] = event

    def _note_hit_hook_death(self, uid):
        """标记该目标的受击段在「受击」钩子里就死了（旧代码这一段不递减「受击」）。"""
        if self.execute_hit_record_stack:
            self.execute_hit_record_stack[-1]["hook_dead"].add(uid)

    def _consume_hit_segment(self, uid, preserve=()):
        """一个受击段的「受击」类次数消耗。

        出手帧内且规则为 per_action 时不在这里扣（留给出手末的 `_finish_received_attack`，返回 None）；
        其余情况（规则 per_segment，或出手外的单次 `strike`／插件直接调用）当场按段扣并返回消耗记录。
        """
        if self._hit_tick_per_action():
            return None
        self._tick(uid, "受击", preserve=preserve)
        return self._consume_shared_statuses(uid, "受击", preserve=preserve)

    def _mark_attacked(self, uid):
        """标记该单位受到过一次直接攻击（含被闪避、被免疫的段）；只记第一次。

        「己阵精灵受到攻击后」与「己阵已受到攻击的精灵」都按这个标记选人（国王 6906 的[血冠之力]）。
        另外每段各累加一次「完整回合内受到攻击次数」（[生灵赐福]判定），在每个完整回合开始清零。
        """
        self.add_counter(uid, ROUND_ATTACKED_COUNTER, 1, "受击")
        if self.unit_counters[(uid, ATTACKED_COUNTER)] > 0:
            return
        self.add_counter(uid, ATTACKED_COUNTER, 1, "受击")

    def _preserve_received_attack_status(self, uid, name, preserve):
        if not self.execute_preserve_status_stack:
            return
        statuses = self.execute_preserve_status_stack[-1].setdefault(uid, set())
        if preserve:
            statuses.add(name)
        else:
            statuses.discard(name)
            if not statuses:
                self.execute_preserve_status_stack[-1].pop(uid, None)

    def _remove_unblocked_hit_statuses(self, uid, event_hit):
        """受击后移除带 REMOVE_ON_UNBLOCKED_HIT 参数的状态（第 4 批 G1-1）。

        原文「受到攻击后，若没有触发格挡或免疫，则移除[集中·全体]」：本次受击既没格挡也没免疫时移除；
        闪避沿用引擎现有口径（闪避也计一次受击）。只移除带该参数的那一份，其他来源的状态不受影响。
        """
        if not event_hit or event_hit.get("block") or event_hit.get("immune"):
            return
        for status in list(self.statuses.all(uid)):
            if (status.params or {}).get(REMOVE_ON_UNBLOCKED_HIT):
                self.remove_status(uid, status.name, "受击后未格挡未免疫")

    def _tick(self, uid, unit, preserve=(), only=None, skip_piece_wise=False):
        # 被[终湮灵力]绕过或被[免疫]优先挡下的效果不消耗受击次数；其余状态照常递减。
        # only：只递减这些状态实例（出手末按出手扣时传「最后一段受击结算完时」的实例 id 集合）。
        # preserve 按名字逐份挂起：按份建模的同名状态（第十九轮起 [免伤] 每次获得各存一份）在被挡下的那次
        # 受击里必须每一份都保住，只挂起首份会让第二份照常被 tick 吃掉。单份状态与旧写法逐位相同。
        # skip_piece_wise：只递减非按份状态（免疫无法行动分支先跑一次，按份状态留给出手末）。
        suspended = []
        for name in preserve:
            for status in self.statuses.get_all(uid, name):
                suspended.append((status, status.duration))
                status.duration = None
        try:
            expired = self.statuses.tick(uid, unit, only=only, skip_piece_wise=skip_piece_wise)
        finally:
            for status, duration in suspended:
                status.duration = duration
        for name in expired:
            # L3-1：到期由持续时间递减触发，这里标出原因（其他移除路径的「状态结束」不带 reason）
            self._emit({"type": "状态结束", "unit": uid, "name": name, "reason": "到期"})
        self._sync_morphs()

    def _play_round(self, n):
        self.begin_round(n)
        while True:
            side, uid = self.queue.take_turn()
            if side is None:
                break
            self.turn = self.queue.turns[side]
            opener = self._turn_opener(side, uid)
            # 只有 opener 真的是「抢占先机」的这一个完整回合才强制普攻：同一单位同大回合若先有一个
            # 别的立即回合（大回合开始钩子排的额外回合），它的 opener 不是抢占先机，不能替它消耗状态（ENG-4）。
            self._preempt_turn = opener == "抢占先机"
            self.begin_turn(side, uid, opener=opener)
            u = self.units[uid]
            try:
                if u.alive and not self._skip_action(uid):
                    self._act(u, from_queue=not self.queue.extra)
                    self._drain_extra()
            finally:
                if opener == "抢占先机":
                    self._preempt_armed_uids.discard(uid)
                self._preempt_turn = None
            # 本方一个回合结束；被控制跳过出手也计 1 个完整回合
            # （精灵试用 ft-vs-wspl：薇斯佩拉首回合 ses=-1 被跳过，下一回合 pr=2）
            self.end_turn(side)
        self.end_round()
        self._check_end()

    def _has_pending_consecutive_repeat(self, uid):
        """该单位是否还有尚未执行的技能本体「连续出手」（如 6645 普攻×2 / 超杀×3）后续击次。"""
        return any(
            actor_uid == uid and kind.startswith(REPEAT_PREFIX) and ":" not in kind[len(REPEAT_PREFIX):]
            for actor_uid, kind in self.pending_extra
        )

    def _drain_extra(self):
        """依次执行本次出手后排队的额外出手（连击、连携），其中再排入的也一并执行。"""
        while self.pending_extra:
            uid, kind = self.take_extra()
            u = self.units[uid]
            repeat = kind[len(REPEAT_PREFIX):].split(":", 1) if kind.startswith(REPEAT_PREFIX) else None
            extra = repeat[1] if repeat is not None and len(repeat) > 1 else "连续出手"
            servant_action = repeat is not None and extra in ("跟随出手", "随从超杀") and self._is_servant(u)
            if (u.alive or servant_action) and not self._skip_action(uid):
                if kind.startswith(REPEAT_PREFIX):  # 连续出手：沿用原技能类别，不按气势重选
                    skill_kind = repeat[0]
                    vigour_before = u.vigour if extra == ALIEN_EXTRA else None
                    self.execute(u, skill_kind, self.skill_for(u, skill_kind), extra=extra)
                    if vigour_before is not None:    # 异灵超杀不消耗异灵自身的气势（规格第二节 A2）
                        u.vigour = vigour_before
                else:
                    self._act(u, extra=kind)

    def _skip_action(self, uid):
        for name in self.statuses.names(uid):
            status = self.statuses.get(uid, name)
            if is_no_action_status(status):
                if self.statuses.has(uid, "免疫无法行动"):     # 免疫无法行动：不跳过出手，状态照旧递减
                    self._emit({"type": "免疫", "unit": uid, "what": name, "source": "免疫无法行动"})
                    # 按份建模的[灵力枷锁]在这一次完整出手里也只消耗 1 份：递减退给本次出手结束的
                    # `_tick(uid,"出手")`（否则这里吃 1 份、出手末再吃 1 份，一次出手跳 2 次）。
                    self._tick(uid, "出手", skip_piece_wise=True)
                    return False
                self._emit({"type": "跳过出手", "unit": uid, "reason": name})
                # 被跳过也计 1 个完整回合，只消耗 1 份[灵力枷锁]（2026-11-22 l6-02：2 份各跳 1 次）
                self._tick(uid, "出手")
                return True
        return False

    def choose_kind(self, u, consume=True):
        """按气势、回气储备与超杀封印决定本次出手的技能类别。"""
        if (u.uid in self._preempt_armed_uids and self.statuses.has(u.uid, "抢占先机")
                and self._preempt_turn in (None, True)):
            # 抢占先机的那次出手固定普攻、用掉状态（不消耗回气储备）；回合中非大回合开始获得的留待下一大回合。
            # `_preempt_turn` 为 False 时说明当前是同一单位本大回合的另一个立即回合（ENG-4），不在这里消耗。
            # 不在模拟回合内（重放 / 直接调用）时为 None，保持原有语义。
            if consume:
                self._preempt_armed_uids.discard(u.uid)
                self.remove_status(u.uid, "抢占先机", "抢占先机")
            return "normal"
        vigour = u.vigour
        if self.statuses.has(u.uid, "回气储备") and u.vigour < 100:
            vigour = 100
            if consume:
                self.change_vigour(u.uid, 100 - u.vigour, "回气储备")
                self.consume_status(u.uid, "回气储备", "回气储备")
        max_vigour = self._max_vigour(u)
        rules = self.rules
        if max_vigour != self.rules["ult_threshold"]:
            # 超杀门槛按单位自身满气势（r29：maxPower=150 的单位 130 仍是普攻、150 才是超杀）
            rules = {**self.rules, "ult_threshold": max_vigour}
        kind = choose_skill(vigour, u.spec["skills"], rules)
        if kind == "ultimate" and self.statuses.has(u.uid, "超杀封印"):
            kind = "normal"
            self._emit({"type": "效果", "effect": "超杀封印", "unit": u.uid, "note": "只能释放普攻"})
        return kind

    def _act(self, u, from_queue=False, extra=None):
        kind = self.choose_kind(u)
        self.execute(u, kind, self.skill_for(u, kind), from_queue=from_queue, extra=extra)

    def _attackable(self, unit):
        """能否被选为攻击目标：异灵（trial-32-D / trial-34-zx6855）与 ar=2 携带神使（2026-11-19 全语料
        is_chaser=True 7012/7076 skill isse=True 0/212 实证）均不进入受击候选池。"""
        return ((unit.spec.get("relation") or {}).get("kind")
                not in tuple(self.era.non_living_kinds or ()))

    def pick_target(self, u, skill, report=True, exclude=(), allow_hidden_fallback=True,
                    ignore_focus=False):
        """单体技能的默认目标：[集中]（全体/横向/纵向）、[隐身]与技能选目标规则（rules/target）。没有可选目标时返回 None。

        `allow_hidden_fallback=False`：可见单位都被排除时返回 None，不再退回选[隐身]单位。
        仅由 `pick_targets` 在「开选前敌阵并非全员隐身」的多目标场景传 False（t24）；
        默认 True 保持单目标与既有调用的原行为（见 docs/research/2026-11-04-引擎两处选目标与连携额度修正.md）。
        `ignore_focus=True`：忽略 [集中]（换算出「自然目标」），供 `pick_targets` 的通用多目标分支
        先算自然目标、再逐位套改写（2026-11-07 第十二轮，候选 A）。默认 False，其余调用逐位不变。
        """
        excluded = set(exclude or ())
        enemies = [(e.uid, e.slot) for e in self.units.values()
                   if e.team != u.team and e.alive and e.uid not in excluded and self._attackable(e)]
        if self.statuses.has(u.uid, "解神掌控"):
            marked = [enemy for enemy in enemies if self.statuses.has(enemy[0], "解神印记")]
            if marked:
                return pick_single(u.slot, marked)
        if self.statuses.has(u.uid, "解神印记"):
            controlled = [enemy for enemy in enemies if self.statuses.has(enemy[0], "解神掌控")]
            if controlled:
                return pick_single(u.slot, controlled)
        focus = {}                               # [集中·全体]/[集中·横向]/[集中·纵向] → 改写范围
        if not ignore_focus:                     # ignore_focus=True 时只算自然目标（不含 [集中] 改写）
            for uid, slot in enemies:
                for name in self.statuses.names(uid):
                    if name.startswith("集中"):
                        scope = name.partition("·")[2]
                        focus[uid] = scope if scope in ("横向", "纵向") else "全体"
        hidden = {uid for uid, slot in enemies if self.statuses.has(uid, "隐身")}
        target_rule = skill.get("target_rule")
        overridden = False
        if self.statuses.get(u.uid, ROW_LAST_STATUS) is not None:
            # [血冠之力]首次达到 3 点给国王的「优先攻击同横排最后1位精灵」（持续 1 个完整回合）：
            # 覆盖技能原有的选目标规则，按默认目标的横排取纵深最大的 1 位（rules/target 的「横排最后」）。
            target_rule = {"kind": "横排最后"}
            overridden = True
        if target_rule:
            power, restrained, health, marked, no_action = {}, set(), {}, set(), set()
            for uid, slot in enemies:
                enemy = self.units[uid]
                value = enemy.spec.get("power_max")
                power[uid] = value if isinstance(value, (int, float)) and not isinstance(value, bool) else None
                health[uid] = enemy.hp
                if self.restraint_coef(u, enemy, report=False) > 1:
                    restrained.add(uid)
                if target_rule.get("status") and self.statuses.has(uid, target_rule["status"]):
                    marked.add(uid)
                if any(is_no_action_status(self.statuses.get(uid, name)) for name in self.statuses.names(uid)):
                    no_action.add(uid)
            all_missing_power = bool(power) and all(value is None for value in power.values())
            tuid = pick_by_rule(target_rule, u.slot, enemies, focus, hidden, power, restrained,
                                health=health, marked=marked, no_action=no_action,
                                report_unsupported=self.report_power_fallback,
                                allow_hidden_fallback=allow_hidden_fallback)
            if tuid is not None:
                return tuid
            if report and not overridden and not (
                    target_rule.get("kind") in ("战力最高", "战力最低") and all_missing_power):
                # 全部候选缺极限战斗力时，pick_by_rule 已统一报过「退回按格子顺序」（第 2 批 F3），
                # 这里只保留「部分候选缺数据」的旧提示。
                self.unsupported("技能 %s 的选目标规则需要极限战斗力，按默认规则选目标" % skill["id"],
                                 "技能 %s" % skill["id"])
        return pick_with_status(u.slot, enemies, focus, hidden,
                                allow_hidden_fallback=allow_hidden_fallback)

    def _jieshen_priority_targets(self, u):
        """敌阵中与当前出手者形成[解神掌控]/[解神印记]锁定的存活可攻击单位列表（不受 exclude/隐身过滤）。

        官方词条原文：「优先攻击敌阵带有[解神印记]/[解神掌控]的精灵（无视[集中]与[隐身]的效果）」。
        2026-11-18 真机 `l2-focus-n1` 4/4 同形：多目标与[广域打击]补选全部落到解神目标，[集中]持有者 0 段。
        """
        has_ctrl = self.statuses.has(u.uid, "解神掌控")
        has_mark = self.statuses.has(u.uid, "解神印记")
        if not (has_ctrl or has_mark):
            return []
        result = []
        seen = set()
        for enemy in self.units.values():
            if enemy.team == u.team or not enemy.alive or not self._attackable(enemy):
                continue
            matched = ((has_ctrl and self.statuses.has(enemy.uid, "解神印记")) or
                       (has_mark and self.statuses.has(enemy.uid, "解神掌控")))
            if matched and enemy.uid not in seen:
                seen.add(enemy.uid)
                result.append((enemy.uid, enemy.slot))
        return result

    def _jieshen_early_return_would_fire(self, u, exclude=()):
        """兼容辅助：敌阵是否存在可触发[解神掌控]/[解神印记]优先锁定的存活可攻击单位。"""
        excluded = set(exclude or ())
        return any(uid not in excluded for uid, _slot in self._jieshen_priority_targets(u))

    def _effective_target_rule(self, u, skill):
        """本次出手生效的选目标规则（考虑 [末位追击] 状态覆盖）。"""
        if self.statuses.get(u.uid, ROW_LAST_STATUS) is not None:
            return {"kind": "横排最后"}
        rule = skill.get("target_rule")
        return rule if isinstance(rule, dict) else None

    def _has_priority_rule_match(self, u, rule, excluded, allow_hidden_fallback):
        """检查剩余可攻击敌方中是否还有命中优先筛选规则（优先状态/优先隐身/优先克制/可行动优先）的单位。"""
        kind = rule.get("kind")
        enemies = [enemy for enemy in self.units.values()
                   if enemy.team != u.team and enemy.alive and enemy.uid not in excluded
                   and self._attackable(enemy)]
        if not enemies:
            return False
        if kind == "优先隐身":
            return any(self.statuses.has(enemy.uid, "隐身") for enemy in enemies)
        visible_enemies = [enemy for enemy in enemies if not self.statuses.has(enemy.uid, "隐身")]
        pool = visible_enemies or (enemies if allow_hidden_fallback else [])
        if not pool:
            return False
        if kind == "优先状态":
            status_name = rule.get("status")
            return bool(status_name) and any(self.statuses.has(enemy.uid, status_name) for enemy in pool)
        if kind == "优先克制":
            return any(self.restraint_coef(u, enemy, report=False) > 1 for enemy in pool)
        if kind == "可行动优先":
            return any(
                not any(is_no_action_status(self.statuses.get(enemy.uid, name))
                        for name in self.statuses.names(enemy.uid))
                for enemy in pool)
        return False

    def _natural_targets(self, u, skill, count, exclude, allow_hidden_fallback, report=True, as_tail=False):
        """多目标技能的**自然目标**（[集中] 改写前）：

        * **无规则通用多目标**：首位按 `pick_target(..., ignore_focus=True)`（即对位 `pick_single`），
          第 2..N 位按规则项 `multi_target_tail` 选（默认 `random` 在剩余可攻击候选里等概率无放回随机，
          `sequential` 顺序补选）。当 `as_tail=True`（`[广域打击]` 扩展尾部）且 `multi_target_tail=="random"`
          时，无规则及范围类技能的新增目标位直接作为总目标的尾部从剩余可攻击候选中等概率无放回抽取（2026-11-20 官方口径）。
        * **排序类规则**（`生命值最少`/`战力最高`/`战力最低`/`敌阵最后`/`横排最后`/`身后相邻`）：
          全 N 位逐位按规则排序选出（符合 206856 真机 D7 9/9 命中当前生命最低前 3 位实证）。
        * **优先筛选类规则**（`优先状态`/`优先隐身`/`优先克制`/`可行动优先`）：
          先尽量按规则选满符合优先条件的单位，剩余空位再按 `multi_target_tail` 从其余可攻击候选中补齐
          （统一 count=1 与 count>=2 口径，之后由上游统一经 `_apply_focus_to_natural` 改写）。
        """
        if count <= 0:
            return []
        excluded = tuple(exclude or ())
        rule = self._effective_target_rule(u, skill)
        rule_kind = rule.get("kind") if rule else None
        tail_mode = self.rules.get("multi_target_tail", "random")
        range_kinds = ("各横排首位", "纵列", "横排", "目标及相邻", "目标与敌阵最后")
        # [广域打击] 扩展无规则通用多目标及范围类技能的额外位：在 random 口径下直接作为总目标的随机尾部抽取
        if as_tail and (rule_kind is None or rule_kind in range_kinds) and tail_mode != "sequential":
            enemies = [(enemy.uid, enemy.slot) for enemy in self.units.values()
                       if enemy.team != u.team and enemy.alive and self._attackable(enemy)]
            hidden = {uid for uid, _slot in enemies if self.statuses.has(uid, "隐身")}
            return pick_rest_random(enemies, hidden, self.judge.rng, count,
                                    exclude=excluded,
                                    allow_hidden_fallback=allow_hidden_fallback)
        first = self.pick_target(u, skill, report=report, exclude=excluded,
                                 allow_hidden_fallback=allow_hidden_fallback,
                                 ignore_focus=True)
        if first is None:
            return []
        if count <= 1:
            return [first]
        ordered_kinds = ("生命值最少", "战力最高", "战力最低", "敌阵最后", "横排最后", "身后相邻")
        priority_kinds = ("优先状态", "优先隐身", "优先克制", "可行动优先")
        if tail_mode == "sequential" or rule_kind in ordered_kinds:
            natural = [first]
            for _index in range(1, count):
                target = self.pick_target(u, skill, report=False,
                                          exclude=excluded + tuple(natural),
                                          allow_hidden_fallback=allow_hidden_fallback,
                                          ignore_focus=True)
                if target is None:
                    break
                natural.append(target)
            return natural
        natural = [first]
        if rule_kind in priority_kinds:
            while len(natural) < count and self._has_priority_rule_match(
                    u, rule, set(excluded) | set(natural), allow_hidden_fallback):
                target = self.pick_target(u, skill, report=False,
                                          exclude=excluded + tuple(natural),
                                          allow_hidden_fallback=allow_hidden_fallback,
                                          ignore_focus=True)
                if target is None:
                    break
                natural.append(target)
        remaining = count - len(natural)
        if remaining <= 0:
            return natural
        enemies = [(enemy.uid, enemy.slot) for enemy in self.units.values()
                   if enemy.team != u.team and enemy.alive and self._attackable(enemy)]
        # [隐身] 池与多目标分支同源（全部可攻击存活敌方）：开选前还有可见单位时后续位不许退回选隐身
        hidden = {uid for uid, slot in enemies if self.statuses.has(uid, "隐身")}
        rest = pick_rest_random(enemies, hidden, self.judge.rng, remaining,
                                exclude=excluded + tuple(natural),
                                allow_hidden_fallback=allow_hidden_fallback)
        return natural + rest

    def _apply_focus_to_natural(self, u, natural, allow_hidden_fallback):
        """对一组已定下来的自然目标逐位套用 [集中] 改写与并段（无集中持有者时原样返回）。

        候选池为敌阵全部可攻击存活单位（不受外层 exclude 过滤，第十四轮 N1 口径）。
        """
        if not natural:
            return []
        enemies = [(enemy.uid, enemy.slot) for enemy in self.units.values()
                   if enemy.team != u.team and enemy.alive and self._attackable(enemy)]
        focus = {}
        for uid, slot in enemies:
            for name in self.statuses.names(uid):
                if name.startswith("集中"):
                    sc = name.partition("·")[2]
                    focus[uid] = sc if sc in ("横向", "纵向") else "全体"
        if not focus:
            return natural
        hidden = {uid for uid, slot in enemies if self.statuses.has(uid, "隐身")}
        return [apply_focus(u.slot, enemies, focus, hidden, base,
                            allow_hidden_fallback=allow_hidden_fallback)
                for base in natural]

    def pick_targets(self, u, skill, count, report=True, exclude=(), natural_out=None, as_tail=False):
        """按单体技能原有选目标规则逐个补选不同的存活敌方。

        多目标技能**开选前**算一次「敌阵是否全员隐身」，并把它作为后续每个目标位的
        `allow_hidden_fallback`（t24，依据第二批试用 B4b 的 r7-b4-pair-1/2 #8 与 t20 §9.4）：
        只要开选前还有可见单位，后续目标位在可见单位被排除后就返回 None（少打一位），
        不再退回去打[隐身]单位；开选前全员隐身（r7-b4-solo 那两条）仍走旧口径。

        `natural_out`：可选列表。两阶段改写分支（通用多目标、解神全目标锁定、以及已接入两阶段
        改写的范围集合分支）拼完**自然目标（[集中] 改写前）**后 extend 进去，供 [广域打击] 的补选
        按自然目标去重（2026-11-07 第十三轮 F1）。单目标（`count == 1` 且无 `exclude`）不回填。

        `exclude` 的两种用途是**分开**的（2026-11-08 第十四轮 N1）：它只用于**自然目标挑选去重**，
        **不参与**构造 [集中] 改写候选池（第二阶段的 `enemies`）与解神锁定池。

        `as_tail=True`：供 `[广域打击]` 补选扩展总目标数使用——按官方原文「群体攻击时，攻击目标数量
        增加 ARG」，跳过固定范围子分支的重复框选，对无规则通用多目标直接按 `multi_target_tail` 从
        剩余可攻击候选中抽取新增尾部，并统一经 [集中] / 解神锁定改写（2026-11-20 官方口径）。
        """
        if count <= 0:
            return []
        allow_hidden_fallback = all(
            self.statuses.has(enemy.uid, "隐身") for enemy in self.units.values()
            if enemy.team != u.team and enemy.alive and self._attackable(enemy))
        # 2026-11-22 真机 A 级口径（集中⑧：l2-focus-n1 4/4 + l2-mihuo-q1 3/3 + l2u-e1-jieshen-3e-ctrl 2/2）：
        # [解神掌控]/[解神印记]「优先攻击敌阵带有对应状态的精灵（无视[集中]与[隐身]的效果）」：
        # 1. 阶段 1（自然目标配额）：仍按常规可见敌方池（排除所有[隐身]敌方，含带解神者本身；全隐时
        #    allow_hidden_fallback=True 隐身失效照常计入）定自然目标数 n，避免隐身解神单位凭空增加段数
        #    （真机 207266 count=2+[广域打击·2]：2可见+1隐身7545→2段，3可见+1隐身7545→3段，4可见→4段）；
        # 2. 阶段 2（解神改写）：将已定出的 n 个目标位（含主选与[广域打击]补选）全部锁定到解神目标，
        #    无视[集中]与[隐身]；多只解神目标时依次覆盖各解神目标，超出部分锁定主解神目标。
        jieshen = self._jieshen_priority_targets(u)
        if jieshen:
            excluded = set(exclude or ())
            jieshen_uids = {uid for uid, _slot in jieshen}
            avail_natural = sorted(
                [(enemy.uid, enemy.slot) for enemy in self.units.values()
                 if enemy.team != u.team and enemy.alive and enemy.uid not in excluded
                 and self._attackable(enemy)
                 and (allow_hidden_fallback or not self.statuses.has(enemy.uid, "隐身"))],
                key=lambda e: (e[1], e[0]),
            )
            n = min(count, len(avail_natural))
            if n <= 0:
                return []
            prioritized = [uid for uid, _slot in avail_natural if uid in jieshen_uids]
            others = [uid for uid, _slot in avail_natural if uid not in jieshen_uids]
            natural = (prioritized + others)[:n]
            if natural_out is not None and (count > 1 or exclude):
                natural_out.extend(natural)
            locked = pick_single(u.slot, jieshen)
            remaining_jieshen = [item for item in jieshen if item[0] not in excluded]
            result = []
            while remaining_jieshen and len(result) < n:
                picked_uid = pick_single(u.slot, remaining_jieshen)
                result.append(picked_uid)
                remaining_jieshen = [item for item in remaining_jieshen if item[0] != picked_uid]
            while len(result) < n:
                result.append(locked)
            return result

        rule = self._effective_target_rule(u, skill) or {}
        if not as_tail and rule.get("kind") == "各横排首位":
            # 2026-11-18/19 真机实证（206686 2/2 独吃 3 段）：与纵列/横排一致，先算自然各横排首位，
            # 再对每个自然目标逐位套用 apply_focus 改写并段。
            excluded = set(exclude or ())
            enemies = [(enemy.uid, enemy.slot) for enemy in self.units.values()
                       if enemy.team != u.team and enemy.alive and self._attackable(enemy)]
            hidden = {uid for uid, slot in enemies if self.statuses.has(uid, "隐身")}
            natural = []
            for row in range(3):
                row_pool = [enemy for enemy in enemies if enemy[1] % 3 == row and enemy[0] not in excluded]
                candidates = [enemy for enemy in row_pool if enemy[0] not in hidden] or (
                    row_pool if allow_hidden_fallback else [])
                if not candidates:
                    continue
                front = min(candidates, key=lambda enemy: (enemy[1] // 3, enemy[0]))
                natural.append(front[0])
                excluded.add(front[0])
                if len(natural) >= count:
                    break
            if natural_out is not None:
                natural_out.extend(natural)
            return self._apply_focus_to_natural(u, natural, allow_hidden_fallback)
        if not as_tail and rule.get("kind") in ("纵列", "横排"):
            # 2026-11-11 第二十轮（依据第十八轮 J6-row=A 与第二十轮 28条定位桶 A 尼莫妮vs女帝 #20 实测）：
            # 横排与纵列同样接入两阶段「自然目标 + apply_focus 逐位改写与并段」。
            first = self.pick_target(u, skill, report=report, exclude=exclude,
                                     allow_hidden_fallback=allow_hidden_fallback,
                                     ignore_focus=True)
            if first is None:
                return []
            first_slot = self.units[first].slot
            # 格子编号按项目的横排/纵列口径分组：纵列用 slot//3，横排用 slot%3。
            same_line = (lambda slot: slot // 3 == first_slot // 3) if rule["kind"] == "纵列" else (
                lambda slot: slot % 3 == first_slot % 3)
            excluded = set(exclude or ())
            candidates = sorted((enemy for enemy in self.units.values()
                                 if enemy.team != u.team and enemy.alive and enemy.uid not in excluded
                                 and self._attackable(enemy) and same_line(enemy.slot)
                                 and (allow_hidden_fallback or not self.statuses.has(enemy.uid, "隐身"))),
                                key=lambda enemy: (enemy.slot, enemy.uid))
            natural = [enemy.uid for enemy in candidates[:count]]
            if natural_out is not None:
                natural_out.extend(natural)
            return self._apply_focus_to_natural(u, natural, allow_hidden_fallback)
        if not as_tail and rule.get("kind") == "目标及相邻":
            # 「攻击目标及目标相邻的2位精灵，合计造成900%攻击伤害」（潘多拉 7618）：
            # 2026-11-18/19 真机实证（207618 4/4 独吃 3 段）：两阶段——先用 ignore_focus=True 选自然默认目标
            # 与其相邻自然目标（最多 limit 位），再对每个自然目标逐位套用 apply_focus 改写并段。
            # 2026-11-23 口径修正：相邻 = **同一纵深内紧挨着的两格**（x±1，即 slot±1 且 slot//3 不变），
            # 不再是上下左右四邻。依据 e2e 的 207618 用例：敌阵 slot 3/4/5 同属 y=1 的一整排，
            # 「目标(slot 3) 及相邻的 2 位」= 4、5 → 3 段各 300%，与骨架 count=3 / split_total=9.0 一致；
            # 四邻读法在场上只有 1 个邻居时只剩 2 段，与官方「相邻的2位」不符。
            default = self.pick_target(u, skill, report=report, exclude=exclude,
                                       allow_hidden_fallback=allow_hidden_fallback,
                                       ignore_focus=True)
            if default is None:
                return []
            excluded = set(exclude or ())
            base = self.units[default].slot
            base_x, base_y = base % 3, base // 3

            def _usable(enemy):
                return (enemy.team != u.team and enemy.alive and enemy.uid not in excluded
                        and enemy.uid != default and self._attackable(enemy)
                        and (allow_hidden_fallback or not self.statuses.has(enemy.uid, "隐身")))

            # 候选分两批，合起来按 (批, 距离, 格子, uid) 取前 limit 位：
            #   ① 同一横排（y 相同）的其他格——按横向格距，覆盖「打中间那位、左右两位都是相邻」；
            #   ② 同一纵列（x 相同）且**紧挨着**的上下两格（格距 1）——只在横排不足时补位。
            # 依据两种站位：e2e 的 7618 用例（敌阵 slot 3/4/5，slot 3 → 4、5 各 300%）与用户 2026-10-28 的
            # 口径（打 5 号位、上下相邻的 4 号与 8 号在场 → 三位各 300%）。
            pool = []
            for enemy in self.units.values():
                if not _usable(enemy):
                    continue
                x, y = enemy.slot % 3, enemy.slot // 3
                if y == base_y and x != base_x:
                    pool.append((0, abs(x - base_x), enemy.slot, enemy.uid, enemy))
                elif x == base_x and abs(y - base_y) == 1:
                    pool.append((1, 1, enemy.slot, enemy.uid, enemy))
            pool.sort(key=lambda item: item[:4])
            limit = int(rule.get("count", 2))
            natural = [default] + [item[4].uid for item in pool[:limit]]
            if natural_out is not None:
                natural_out.extend(natural)
            return self._apply_focus_to_natural(u, natural, allow_hidden_fallback)
        if not as_tail and rule.get("kind") == "目标与敌阵最后":
            # 「攻击目标与敌阵最后1位精灵」（诺雅通灵形态 7448/7472）：
            # 2026-11-18 真机实证（3/3 改写并段）：两阶段——先用 ignore_focus=True 选自然默认目标与敌阵最后 1 位
            # （两者同一位时不重复），再对每个自然目标逐位套用 apply_focus 改写并段。
            default = self.pick_target(u, skill, report=report, exclude=exclude,
                                       allow_hidden_fallback=allow_hidden_fallback,
                                       ignore_focus=True)
            if default is None:
                return []
            excluded = set(exclude or ())
            avail = [(enemy.uid, enemy.slot) for enemy in self.units.values()
                     if enemy.team != u.team and enemy.alive and enemy.uid not in excluded
                     and self._attackable(enemy)]
            visible = [enemy for enemy in avail if not self.statuses.has(enemy[0], "隐身")]
            candidates = visible or (avail if allow_hidden_fallback else [])
            natural = [default]
            if candidates:
                deepest = max(depth_of(enemy[1]) for enemy in candidates)
                pool = [enemy for enemy in candidates if depth_of(enemy[1]) == deepest]
                last = min(pool, key=lambda enemy: (-enemy[1], enemy[0]))[0]
                if last != default:
                    natural.append(last)
            if natural_out is not None:
                natural_out.extend(natural)
            return self._apply_focus_to_natural(u, natural, allow_hidden_fallback)
        if count == 1 and not exclude and not as_tail:
            target = self.pick_target(u, skill, report=report, exclude=(),
                                      allow_hidden_fallback=allow_hidden_fallback)
            return [target] if target is not None else []
        natural = self._natural_targets(u, skill, count, exclude, allow_hidden_fallback,
                                        report=report, as_tail=as_tail)
        if natural_out is not None:              # 供 [广域打击] 补选按自然目标去重（第十三轮 F1）
            natural_out.extend(natural)
        return self._apply_focus_to_natural(u, natural, allow_hidden_fallback)

    def _settle_borrowed_crit(self, unit):
        """完成金玉团子的借用暴击清算；没暴击时借入数值从行动者身上消失。"""
        amount = self.counter(unit.uid, "金玉借出暴击率")
        if amount <= 0:
            return
        if not self.current_action_critical:
            self.add_bonus(unit.uid, "暴击率", -amount, "flat", "金玉团子")
        self.add_counter(unit.uid, "金玉借出暴击率", -amount, "金玉团子")

    def _contract_unit(self, u):
        """本单位的契约精灵（[变身契约] 用：契约关系由装配侧建立）。没有时返回 None。"""
        return next((c for c in sorted(self.units.values(), key=lambda c: (c.slot, c.uid))
                     if (c.spec.get("relation") or {}).get("kind") in CONTRACT_KINDS
                     and c.spec["relation"].get("owner") == u.uid), None)

    def skill_for(self, u, kind):
        if self.statuses.has(u.uid, "龙形态") and u.spec.get("form_skills"):
            return self._reinforced_skill(u, u.spec["form_skills"][kind])
        """本次出手用的技能：「变身为某单位」期间用来源单位的同类技能（规格第三节），「变身为契约精灵」期间用契约
        精灵的同类技能（极 7532，待验证），否则用自己的。"""
        morph = self.statuses.get(u.uid, MORPH_STATUS)
        if morph is not None and morph.params.get("source") in self.units:
            source = self.units[morph.params["source"]]
            return self._reinforced_skill(u, dict(source.spec["skills"][kind]))
        if self.statuses.has(u.uid, TRANSFORM_STATUS):
            contract = self._contract_unit(u)
            if contract is not None:
                return self._reinforced_skill(u, contract.spec["skills"][kind])
            self.unsupported("%s 变身为契约精灵，但没有契约精灵，按自身技能出手" % u.uid, TRANSFORM_STATUS)
        skill = u.spec["skills"][kind]
        # 形态状态（参数 form_skill_offset/no_attack）：技能号换成形态技能号；no_attack 时只辅助、不攻击
        # （阿瑞斯 7397 圣盾形态 → 7398，技能 107398/207398；用户说明圣盾形态不打人，只给队友上 buff）
        for status in self.statuses.all(u.uid):
            params = status.params or {}
            if "form_skill_offset" in params or params.get("no_attack"):
                skill = dict(skill)
                if isinstance(skill.get("id"), int):
                    skill["id"] = skill["id"] + int(params.get("form_skill_offset", 0))
                if params.get("no_attack"):
                    skill["no_attack"] = True
                break
        return self._reinforced_skill(u, skill)

    def _reinforced_skill(self, unit, skill):
        """按[强化出手]保存的攻击骨架复制技能；技能号和其他字段保持原样。"""
        status = self.statuses.get(unit.uid, "强化出手")
        attack = status.params.get("skill") if status is not None else None
        if not isinstance(attack, dict):
            return skill
        result = dict(skill)
        for key in ("count", "target_rule", "multiplier", "split_total", "rest_multiplier",
                    "phrase", "damage_word"):
            result.pop(key, None)
        result.update(attack)
        return result

    # ---- 奇迹五王（aoqi_sim/miracle.py）----
    def prepare_action(self, u):
        """出手开始（决定段序之前）：[灵初·奇迹共缔]等 [出手开始] 时机的效果；每个单位的共缔由插件限次只结算一次。

        同时清空「本次出手的受击回气已给过」集合：同一次出手对同一目标多段只 +50 一次
        （口径见 `_on_hit_vigour`）。
        """
        self._vigour_paid.clear()
        self.fire("出手开始", actor=u)

    def miracle_plan(self, u):
        """超杀按持有的奇迹拆段的段序：持有词条[奇迹连打]的单位，按阵营释放顺序表取其持有的奇迹；否则为空。"""
        if not self.era.enable_lingchu_miracle:
            return []                             # 非灵初世代：奇迹五王整体不启用，零开销跳过
        if not self.statuses.has(u.uid, miracle_rules.MIRACLE_STATUS) or self.statuses.has(u.uid, MORPH_STATUS):
            return []                             # 变身中用的是来源单位的技能，不按自己的奇迹拆段
        held = self.miracle_held.get(u.uid, set())
        return [name for name in self.miracle_release[u.team] if name in held]

    def grant_own_miracle(self, uid, name, source):
        """开战持有自己的专属奇迹（词条「X之奇迹」）：持有但尚未释放，不进释放顺序表。"""
        if not self.era.enable_lingchu_miracle:
            return
        self.miracle_own[uid] = name
        self.miracle_held[uid].add(name)
        self._emit({"type": "效果", "effect": "奇迹持有", "unit": uid, "miracle": name, "source": source})

    def bond_miracle(self, uid, source):
        """[灵初·奇迹共缔]：自己的专属奇迹追加到本阵营释放顺序表末尾，并让己阵其他五王获得它（不论存活与否）。"""
        if not self.era.enable_lingchu_miracle:
            return
        own = self.miracle_own.get(uid)
        if own is None:
            self.unsupported("灵初奇迹共缔的单位没有专属奇迹", source)
            return
        team = self.units[uid].team
        if own not in self.miracle_release[team]:
            self.miracle_release[team].append(own)
        self.miracle_held[uid].add(own)
        for mate in sorted(self.units.values(), key=lambda x: (x.slot, x.uid)):
            if mate.team == team and mate.uid != uid and mate.uid in self.miracle_own:
                self.miracle_held[mate.uid].add(own)
        self._emit({"type": "效果", "effect": "奇迹共缔", "unit": uid, "miracle": own,
                    "release": list(self.miracle_release[team]), "source": source})

    def _execute_miracle_segment(self, u, name, index, total, skill, targets, judgments, applied, from_queue,
                                 extra, target_count):
        """执行奇迹连打的一段：攻击骨架取该奇迹所属五王的超杀，上下文带本段奇迹名与额外效果次数 c。

        非末段结算后气势回到 100（「奇迹团队回气势」），下一段仍是超杀；末段照常按超杀清零。
        """
        seg = miracle_rules.build_segment_skill(skill, name)
        own = self.miracle_own.get(u.uid)
        held = len(self.miracle_held.get(u.uid, ()))
        prev = (self.current_miracle, self.current_miracle_extra)
        self.current_miracle = name
        self.current_miracle_extra = miracle_rules.extra_count(index, total, name, own, held)
        self._emit({"type": "奇迹段", "unit": u.uid, "miracle": name, "index": index + 1, "total": total,
                    "extra": self.current_miracle_extra})
        try:
            predicted = self._execute_action(u, "ultimate", seg, targets, judgments, applied, from_queue, extra,
                                             target_count)
        finally:
            self.current_miracle, self.current_miracle_extra = prev
        if index < total - 1 and u.alive and u.vigour < 100:
            self.change_vigour(u.uid, 100 - u.vigour, "奇迹连打")
        return predicted

    def _execute_miracle_chain(self, u, names, skill, targets, from_queue, extra, target_count):
        """按段序连续执行奇迹连打：第 1 段沿用本次出手的来源，之后各段是紧跟其后的额外出手（不进常规队列）。

        段与段之间不插入其他行动；本次出手引出的连携、连击等额外出手在整串结束后才处理（由 _drain_extra 执行）。
        owner 中途死亡则不再执行后面的段（待验证）。
        """
        predicted = []
        total = len(names)
        try:
            for index, name in enumerate(names):
                if index > 0 and not u.alive:
                    self._emit({"type": "效果", "effect": "奇迹连打中止", "unit": u.uid,
                                "remaining": total - index, "source": "奇迹连打"})
                    break
                first = index == 0
                predicted.extend(self._execute_miracle_segment(
                    u, name, index, total, skill, targets if first else None, None, None,
                    from_queue if first else False, extra if first else miracle_rules.EXTRA_KIND,
                    target_count if first else None))
        finally:
            self.close_miracle_chain(u.uid)
        return predicted

    def close_miracle_chain(self, uid):
        """一串奇迹连打结束（含中途死亡中止、重放逐段执行的段串）：触发「奇迹连打结束」时机。

        [元素变化·进攻]等「整串消耗一次」的效果在这里结算（规格第一节第 3 条）；段内的变色已在各段结束时变回。
        """
        if not self.era.enable_lingchu_miracle:
            return
        self.fire("奇迹连打结束", actor=self.units[uid])

    def execute(self, u, kind, skill, targets=None, judgments=None, applied=None, from_queue=False, extra=None,
                target_count=None, miracle_segment=None):
        """执行一次出手，返回每段预测伤害（算不出时为 None）。

        先触发[出手开始]时机（奇迹共缔）。超杀且持有[奇迹连打]时按持有的奇迹拆成多段（见 _execute_miracle_chain）；
        重放逐段传入 miracle_segment=(奇迹名, 段序从 0 起, 段数)，此时只执行这一段。
        """
        # 出手开始时记录「是否已变身」快照（第 2 批 C）：同一次「出手结算后」钩子里先结算的插件可能刚挂上
        # [变身契约]，排在后面的、从契约继承来的「出手后」子句读快照就不会把这次出手当成已变身。
        # 变身状态快照覆盖 TRANSFORMED_STATUSES 中除 MORPH_STATUS 外的全部形态（变身契约 / 龙形态 / 圣剑形态 / 圣盾形态）；
        # MORPH_STATUS（变身）可能在随后的 prepare_action（出手开始）被 6248 潮汐之力解除，故仍由调用方结合实时状态判定。
        transformed_at_start = any(self.statuses.has(u.uid, name)
                                   for name in TRANSFORMED_STATUSES if name != MORPH_STATUS)
        # 本次出手里刚阵亡的单位（[待发连携]结算用：同记录阵亡、下一条记录被复活的持有者也要把连携排上，
        # E 系列第 2 轮 R6）
        self.deaths_this_action = set()

        previous_snapshot = self.action_transformed.get(u.uid)
        self.action_transformed[u.uid] = transformed_at_start
        try:
            return self._execute_with_snapshot(u, kind, skill, targets, judgments, applied, from_queue, extra,
                                               target_count, miracle_segment)
        finally:
            if previous_snapshot is None:
                self.action_transformed.pop(u.uid, None)
            else:
                self.action_transformed[u.uid] = previous_snapshot

    def _execute_with_snapshot(self, u, kind, skill, targets, judgments, applied, from_queue, extra,
                               target_count, miracle_segment):
        """execute 的主体；出手快照已由 execute 压栈（见那里的注释）。"""
        self.prepare_action(u)
        if miracle_segment is not None:
            name, index, total = miracle_segment
            return self._execute_miracle_segment(u, name, index, total, skill, targets, judgments, applied,
                                                 from_queue, extra, target_count)
        if kind == "ultimate" and applied is None and judgments is None:
            names = self.miracle_plan(u)
            if names:
                return self._execute_miracle_chain(u, names, skill, targets, from_queue, extra, target_count)
        return self._execute_action(u, kind, skill, targets, judgments, applied, from_queue, extra, target_count)

    def _execute_action(self, u, kind, skill, targets=None, judgments=None, applied=None, from_queue=False,
                        extra=None, target_count=None):
        """执行一次出手（一段），返回每段预测伤害（算不出时为 None）。

        kind：normal / ultimate / other（other 不结算基础气势）。targets 为 None 时由选目标规则决定；
        judgments、applied 与 targets 一一对应，只供重放使用（判定与实际扣除取自战报）。
        extra：额外出手的类型（连击、二段连击、连携），常规出手为 None。target_count 为重放战报中的
        受击目标总数；省略时按 targets 数量计算。
        """
        # 时代子系统的「出手前」钩子：新世代可以在这里消耗/生成时代资源（灵初子系统全部空实现 ⇒ 无事件）
        action_ctx = {"kind": kind, "skill": skill, "targets": list(targets or ()),
                      "from_queue": from_queue, "extra": extra, "target_count": target_count}
        self._emit_era("on_action_before", u.uid, action_ctx)
        reinforced = self.statuses.get(u.uid, "强化出手")
        if reinforced is not None:
            skill = self._reinforced_skill(u, skill)
            self.remove_status_source(u.uid, "强化出手", reinforced.source, "强化出手")
            # 「下一次出手强化」的 pre：出手前授予的状态（6521 的[战意激增·450%]，规格 §3.1 E2）
            pre = (reinforced.params or {}).get("pre")
            if isinstance(pre, dict) and pre.get("name"):
                self.add_status(u.uid, Status(pre["name"], "强化出手", stacks=pre.get("stacks", 1),
                                              charges=pre.get("charges"),
                                              duration=pre.get("duration"),
                                              params=dict(pre.get("params") or {})), "强化出手")
        self._effective_targets = set()
        prev, self.acting_extra = self.acting_extra, extra
        prev_no_attack, self.current_action_no_attack = self.current_action_no_attack, bool(skill.get("no_attack"))
        prev_vigour_before = self.current_vigour_before
        prev_crit_bonus = u.active_crit_bonus
        prev_multiplier = u.active_multiplier
        u.active_crit_bonus = 0.0
        u.active_multiplier = 0.0
        self.turn_actors[u.team].append(u.uid)
        self.team_action_history[u.team].append(u.uid)
        # 「变身为契约精灵（持续1次完整出手）」：出手开始时已变身的，整次出手（含出手结算后钩子）结束后变回；
        # 本次出手中才获得的留到下一次出手
        transformed = self.statuses.has(u.uid, TRANSFORM_STATUS)
        # 「变身为契约精灵」的这次出手属性跟随契约（E 系列 D，2026-10-21）：恶 第 7、10 条 7532 变身成
        # 契约 6883 时属性 25 神光、变回 27 神无极。只在本单位这次出手期间生效，结束后恢复原属性；
        # 若本次出手另有[元素变化]改写，_restore_pending_elements 先按它恢复，再由这里兜底。
        transform_contract = self._contract_unit(u) if transformed else None
        restore_element = None
        if transform_contract is not None and transform_contract.element is not None \
                and transform_contract.element != u.element:
            restore_element = u.element
            self.change_element(u.uid, transform_contract.element, TRANSFORM_STATUS)
        # [变身契约] 的种族同样只看本次出手：战报在 207629「出手后变身为契约精灵」的同一/下一条
        # 记录给出 transform（1:2200 7629→6877，属性 ca=[27] 不变；出手结束变回 7629，
        # 11-25-13-22 记录 16/17、29/32、53）。
        restore_race = None
        if transform_contract is not None:
            contract_race = transform_contract.spec.get("race_id")
            if contract_race is not None:
                restore_race = self._transform_origin_race.get(u.uid, u.spec.get("race_id"))
                # 身份可能已被重放侧的「安全同步」提前补上：引擎这一步仍要留事件（emit_unchanged），
                # 否则重放无法把战报的 transform 观察配到「引擎已执行」的变身。
                self.change_race(u.uid, contract_race, TRANSFORM_STATUS, form=True, emit_unchanged=True)
        morph = self.statuses.get(u.uid, MORPH_STATUS)
        morph_revert = morph is not None and morph.params.get("revert") == "出手"
        hit_targets = set()
        preserved_statuses = {}
        hit_record = {"events": {}, "hook_dead": set(), "status_ids": {}, "pool_keys": {},
                      "shared_settled": set()}
        self.execute_target_stack.append(hit_targets)
        self.execute_preserve_status_stack.append(preserved_statuses)
        self.execute_hit_record_stack.append(hit_record)
        with self._giver_scope(u.uid):
            try:
                return self._execute(u, kind, skill, targets, judgments, applied, from_queue, extra, target_count)
            finally:
                self.execute_target_stack.pop()
                self.execute_preserve_status_stack.pop()
                self.execute_hit_record_stack.pop()
                try:
                    for target_uid in sorted(hit_targets):
                        consumed = self._finish_received_attack(
                            target_uid, preserved_statuses.get(target_uid, ()),
                            hook_dead=target_uid in hit_record["hook_dead"],
                            status_ids=hit_record["status_ids"].get(target_uid),
                            pool_keys=hit_record["pool_keys"].get(target_uid),
                            settled=hit_record["shared_settled"])
                        event = hit_record["events"].get(target_uid)
                        if event is not None and consumed is not None:
                            event["shared_pool"] = consumed
                finally:
                    self.acting_extra = prev
                    self.current_action_no_attack = prev_no_attack
                    self.current_vigour_before = prev_vigour_before
                    u.active_crit_bonus = prev_crit_bonus
                    u.active_multiplier = prev_multiplier
                    self.last_predicted_damage = None
                    self._restore_pending_elements("出手")
                    if restore_element is not None and u.element != restore_element:
                        # [变身契约] 的属性只在这次出手期间生效；本次出手若另有[元素变化]改写，
                        # 上一步已按它恢复，这里再兜底保证不会把变身属性带到后续出手。
                        self.change_element(u.uid, restore_element, TRANSFORM_STATUS + "结束")
                    if restore_race is not None:
                        self.change_race(u.uid, restore_race, TRANSFORM_STATUS + "结束", form=True)
                        self._transform_origin_race.pop(u.uid, None)
                    if transformed:
                        self.remove_status(u.uid, TRANSFORM_STATUS, TRANSFORM_STATUS)
                    if morph_revert and self.statuses.get(u.uid, MORPH_STATUS) is morph:
                        self.end_morph(u.uid, "出手结束")
                    if len(self.log) < self.max_events:
                        self._emit({
                            "type": "出手结束",
                            "actor": u.uid,
                            "skill_id": self.current_skill_id,
                            "queues": {str(k): list(v) for k, v in self.queue.snapshot().items()},
                        })
                    # 时代子系统的「出手后」钩子（灵初子系统全部空实现 ⇒ 无事件、无状态改动）
                    self._emit_era("on_action_after", u.uid, action_ctx)

    def _restore_pending_elements(self, duration):
        """「持续1次出手」的属性改写到期：变回原属性（[灵初亚咪]的「变为克制…的属性」）。"""
        remaining = []
        for item in self.pending_element_restores:
            if item["duration"] != duration:
                remaining.append(item)
                continue
            unit = self.units.get(item["uid"])
            if unit is not None and item["original"] is not None and unit.element != item["original"]:
                self.change_element(unit.uid, item["original"], item["source"])
        self.pending_element_restores = remaining

    def _execute(self, u, kind, skill, targets, judgments, applied, from_queue, extra, target_count):
        # 战报同格异灵可为生命0的神使；只放行这两类明确排队的神使/异灵行动，不将单位复活。
        servant_action = not u.alive and extra in ("跟随出手", "随从超杀") and self._is_servant(u)
        self.current_restrained_multiplier = 0.0
        had_link_reserve = self.statuses.has(u.uid, "连携储备")
        self.current_vigour_before = u.vigour
        self.current_kind = kind
        self.current_skill_id = skill.get("id")
        self.current_skill = skill                 # 本次出手的技能条目（积木「倍率封顶」等要读原倍率）
        self.current_from_queue = from_queue
        self.unit_counters[(u.uid, "本场出手次数")] += 1
        if kind == "ultimate":
            self.unit_counters[(u.uid, "本大回合超杀次数")] += 1
            self.unit_counters[(u.uid, ULTIMATE_COUNTER)] += 1
            self.round_element_ults[(u.team, u.element)] += 1
        self._emit({"type": "出手", "actor": u.uid, "skill_id": skill["id"], "kind": kind, "vigour": u.vigour,
                    "from_queue": from_queue, "extra": extra})
        if skill.get("no_attack"):
            # 战报可能带有辅助出手的目标字段；这类技能只发辅助效果，不进入任何伤害结算。
            targets = []
        auto_targeting = targets is None
        natural_out = []                         # pick_targets 自然目标（[集中] 改写前），第十三轮 F1
        if targets is None:
            if skill.get("no_attack"):           # 只辅助的形态技能（圣盾形态）：不选敌方目标、不造成伤害
                targets = []
            else:
                targets = self.pick_targets(u, skill, skill.get("count", 1), natural_out=natural_out)
        selected = list(targets)                 # 主选目标（[灵力迷惑] 等出手前改写前），[广域打击] 用
        # 自然目标与最终目标不同只可能来自「通用两阶段 + [集中]」；其它分支 natural_out 为空 ⇒ 取最终目标。
        natural_targets = tuple(natural_out) if natural_out else tuple(selected)
        if targets and applied is None and self.statuses.has(u.uid, "灵力迷惑"):
            # 独立运行时把本次出手原定的每个目标逐个替换成持有者；保留目标数量与多段结算。
            targets = [u.uid] * len(targets)
        self.current_targets = list(targets)
        self.current_target_count = len(self.current_targets) if target_count is None else target_count
        self.current_action_multiplier = None     # 本次出手实际每段倍率（只读，见 __init__）
        target = self.units[targets[0]] if targets else None
        # 假定：出手前先选目标；若钩子改变目标的可选性（例如获得隐身），本次不重新选，待验证。
        self.current_action_critical = False
        self.fire("出手前", actor=u, target=target)
        if auto_targeting and not skill.get("no_attack") and skill.get("count", 1) > 1:
            wides = self.statuses.get_all(u.uid, WIDE_ATTACK_STATUS)
            if wides:
                extra_count = 0
                for wide in wides:
                    val = wide.params.get("value", 0)
                    # clauses.py 解析 [广域打击·N] 时将数值存为 float（如 1.0），须同时接受 int/float（排除 bool）
                    # 并按层数累加（2026-11-22 E4b 6840 真机 4/4 场 34/34 击全 4 目标实证）。
                    if isinstance(val, (int, float)) and not isinstance(val, bool) and val > 0:
                        extra_count += int(val) * max(1, int(wide.stacks or 1))
                if extra_count > 0:
                    # 2026-11-20 官方描述口径 + 2026-11-22 E4a/E4b 8 场真机实证（广域打击 Q1/Q2 + 灵力迷惑 Q1）：
                    # 1. 按自然敌方目标集（natural_targets）去重，确保含[集中]并段或[灵力迷惑]自标时
                    #    总目标位数不超过敌阵存活可攻击人数，也不会因 exclude 变成己方 uid 重复选人；
                    # 2. 传 as_tail=True 按官方「群体攻击时，攻击目标数量增加 ARG」扩展总目标尾部；
                    # 3. 攻击者持有[灵力迷惑]时，扩展出的额外目标位同样逐位改为攻击自身。
                    extra_targets = self.pick_targets(
                        u, skill, extra_count, report=False, exclude=natural_targets, as_tail=True)
                    if extra_targets and applied is None and self.statuses.has(u.uid, "灵力迷惑"):
                        extra_targets = [u.uid] * len(extra_targets)
                    targets.extend(extra_targets)
                # 广域打击 Q1 官方口径：ARG 是增加的目标数量，不扣减 ARG；
                # 持续时长由状态自身 duration（如「持续1次出手」「持续2次出手」）交由出手末 _tick 到期清除，
                # 仅对无 duration 的旧兼容状态保持一次性触发后立即移除。
                no_dur = [wide for wide in wides if wide.duration is None]
                if no_dur:
                    if len(no_dur) == len(wides):
                        self.remove_status(u.uid, WIDE_ATTACK_STATUS, "广域打击")
                    else:
                        bucket = self.statuses._by_unit.get(u.uid, [])
                        for wide in no_dur:
                            if wide in bucket:
                                bucket.remove(wide)
                                self._emit({"type": "状态结束", "unit": u.uid, "name": WIDE_ATTACK_STATUS,
                                            "source": "广域打击"})
                self.current_targets = list(targets)
                if target_count is None:
                    self.current_target_count = len(targets)
        # 出手前读取此前次数；额外出手也经过这里，不改变原有超杀计数。
        self.unit_counters[(u.uid, "本大回合出手次数")] += 1
        if isinstance(skill.get("id"), int):
            self.unit_counters[(u.uid, ROUND_SKILL_COUNTER % skill["id"])] += 1
        predicted = []
        if not u.alive and not servant_action:   # 出手前钩子里被打死：不结算气势、不触发「出手后」
            return predicted
        if not skill.get("no_attack"):
            self._consume_critical_charge(u)
        source = "技能 %s" % skill["id"]
        # 战意激增（官方词条「下1次攻击时，提升ARG攻击伤害倍率」）：只强化**一**击 —— 落在本次出手
        # 的第一段；攻击段结算完后消耗；没有攻击目标时不消耗（见 RULE_STATUS「战意激增」）。
        # 2026-12-02 真机定标（6521 尼莫妮强化纵列攻击 106526/206526，bi_44723076993 #28/#74、
        # bi_44723024834 #19/#27/#70/#119/#142）：3 段时逐段伤害比 4:1:1、2 段时 3:1，
        # 即「合计450%」按段数平分后再把 +450% 只加在一段上，总倍率恒为 4.5+4.5=9.0；
        # 旧口径「每段都 +4.5」在 3 段时会打出 18.0，正好是真机的 2 倍。
        bonus = self.statuses.get(u.uid, "战意激增")
        willpower_bonus = bonus.params.get("value", 0) if bonus is not None else 0.0
        # 出手开始时身上的全部 [战意激增] 实例：本次出手只有最近获得的那一份参与倍率（既有口径），
        # 其余旧份既不参与也不被消耗；「攻击前」期间新获得的几份由 strike 里的
        # _absorb_attack_started_willpower 补进本段倍率（Phase 3 batch1 §2.6）。
        self._willpower_at_action_start = {id(s) for s in self.statuses.get_all(u.uid, "战意激增")}
        self._willpower_in_action += 1
        enhancement = u.active_multiplier
        split_total = skill.get("split_total")
        if split_total is not None:
            denominator = len(targets) if target_count is None else target_count
            # 「合计造成 N%」是本次出手的**总伤害**，按实际**段数**平分（2026-11-05 r9-7580 判读定案：
            # 1 个目标 1 段 = 全额 900%，同一目标 2 段 = 每段 450%，3 个目标各 1 段 = 各 300%）。
            # 重放把同一目标的每个段都塞进 targets、同时传战报里的受击目标数，于是「1 目标 2 段」会被
            # 当成 1 个目标去分 900%（每段 900%，高估 2.46 倍，见 f21-f3-c #13/#22）。这里只在重放
            # （applied 不为 None）且段数多于分母时把分母改成段数；不写死段数、不改
            # current_target_count，独立模拟（applied 为 None）口径不变。
            # 分母为 0 是「战报没有给出带伤害字段的目标」（免疫/闪避的占位段，段数按 1 段兜底），
            # 这类记录按 1 段处理、单段承担全额；完全没有目标时下面按 0 记未知倍率、不除零。
            if applied is not None and len(targets) > denominator:
                denominator = len(targets)
            multiplier = split_total / denominator if denominator else None
        else:
            multiplier = skill["multiplier"]
        if multiplier is not None:
            # 「超杀的攻击伤害倍率永久提升N%」（炎龙侠 7004 天命）：先加永久提升，再叠加出手前的强化倍率
            multiplier = multiplier + self.unit_counters[(u.uid, "技能倍率提升·" + str(kind))]
        if enhancement and skill["multiplier"] is not None:
            # [强化倍率]：出手前钩子写入的倍率加强值，直接加到本次出手的每段倍率上
            multiplier = (multiplier or 0.0) + enhancement
        # 只读记录：本次出手的每段倍率（「获得等于本次攻击伤害倍率的[X]」按它取百分数）；
        # 记的是**首段**倍率（含[战意激增]），与改动前的口径一致，避免影响依赖它的其它机制；
        # 辅助技等没有直接攻击的出手记 None（这类出手没有攻击伤害倍率）
        self.current_action_multiplier = None if skill.get("no_attack") else (
            None if multiplier is None else multiplier + willpower_bonus)
        # 「连续出手N次，攻击1位精灵，造成100%攻击伤害」（次元龙 6847 普攻）：一次出手里执行 N 轮攻击，
        # 每轮各自按选目标规则重新选目标；出手前/出手结算后各只触发一次（重放按战报逐段给值，不启用）
        repeat = max(1, int(skill.get("repeat") or 1))
        rounds = [list(targets)]
        if repeat > 1 and applied is None and not skill.get("no_attack"):
            for _ in range(repeat - 1):
                if auto_targeting:
                    round_targets = self.pick_targets(u, skill, skill.get("count", 1), report=False)
                    if round_targets and self.statuses.has(u.uid, "灵力迷惑"):
                        round_targets = [u.uid] * len(round_targets)
                    rounds.append(round_targets)
                else:
                    rounds.append(list(targets))
            merged = list(targets)
            for extra_round in rounds[1:]:
                merged.extend(uid for uid in extra_round if uid not in merged)
            self.current_targets = merged
            if target_count is None:
                self.current_target_count = len(merged)
        segment_counts = {}
        try:
            previous_target = None
            for round_index, round_targets in enumerate(rounds):
                for i, tuid in enumerate(round_targets):
                    if previous_target is not None and tuid != previous_target:
                        # 同一出手内跨到下一个不同目标：前一个目标的共享池扣次立即结算（l3f-4a，见函数注释）
                        self._settle_shared_pool_on_target_switch(previous_target)
                    previous_target = tuid
                    if skill["multiplier"] is None and split_total is None:
                        self.unsupported("技能 %s 的伤害倍率未知" % skill["id"], source)
                        if not applied:
                            predicted.append(None)
                            continue
                    segment_multiplier = multiplier
                    if i > 0 and skill.get("rest_multiplier") is not None:   # 其他攻击目标的倍率（首位用 multiplier）
                        segment_multiplier = skill["rest_multiplier"]
                    base_segment_multiplier = segment_multiplier
                    # [战意激增] 只加强本次出手的第一段（其余段吃「合计 N%」平分下来的基础倍率）
                    if willpower_bonus and multiplier is not None and round_index == 0 and i == 0:
                        segment_multiplier = segment_multiplier + willpower_bonus
                    segment_counts[tuid] = segment_counts.get(tuid, 0) + 1
                    predicted.append(self.strike(u.uid, tuid, segment_multiplier, source,
                                                 judgment=judgments[i] if judgments else None,
                                                 applied_value=applied[i] if applied else None,
                                                 segment=segment_counts[tuid],
                                                 base_multiplier=base_segment_multiplier))
                    if not u.alive and not servant_action:
                        self._settle_borrowed_crit(u)
                        return predicted
                if round_index == 0 and len(rounds) > 1:
                    # 第二轮的重复攻击必须换一组索引：judgments/applied 只对应第一轮（重放不启用 repeat）
                    judgments, applied = None, None
        finally:
            if targets and bonus is not None:
                self.remove_status_source(u.uid, "战意激增", bonus.source, source)
            # 「攻击前」期间新获得的 [战意激增] 已在 strike 里计入当击倍率；原文是「下 1 次攻击」，
            # 因此出手末按同一口径把它们一并消耗掉（与出手前那份同样处理）。
            if targets:
                for status in [s for s in self.statuses.get_all(u.uid, "战意激增")
                               if id(s) not in self._willpower_at_action_start]:
                    self.remove_status_instance(u.uid, status, source)
            self._willpower_in_action = max(0, self._willpower_in_action - 1)
            self._willpower_at_action_start = set()
        self.fire("出手后", actor=u, target=target)   # 设计 3.2：钩子「出手后」→ 气势变化
        lingchu_normal = kind == "normal" and self._normal_vigour_lingchu(u)   # 灵初被动：攻击不增加自身气势
        if u.alive and kind in ("normal", "ultimate") and not lingchu_normal:
            before = u.vigour
            u.vigour = vigour_after(u.vigour, kind, self.rules)
            self._emit({"type": "气势", "unit": u.uid, "before": before, "after": u.vigour, "source": "出手"})
        if u.alive or servant_action:
            # 2026-11-22 真机 A 级实证（灵力迷惑 Q1：E2a l2u-e2a-mihuo-7607-6645 3/3 + E2b l2u-e2b-mihuo-7076-7266 2/2）：
            # 技能本体「连续出手 N 次」（如 6645 206645×3，pending_extra 中为无附加标签的 REPEAT_PREFIX）
            # 整串视为 1 次出手，[灵力迷惑] 在第 1..N-1 击结束时不消耗、至末击结束才到期（3/3 击全自击）；
            # 而[奇迹连打]（_execute_miracle_chain，不走 REPEAT_PREFIX）每段奇迹各自算 1 次出手，
            # 第 1 段末即消耗[灵力迷惑]、第 2 段恢复攻击敌方。
            preserve_tick = ("灵力迷惑",) if self._has_pending_consecutive_repeat(u.uid) else ()
            self._tick(u.uid, "出手", preserve=preserve_tick)
            self.fire("出手结算后", actor=u, target=target)
            if u.alive:
                if had_link_reserve and self.statuses.has(u.uid, "连携储备"):
                    # 官方【连携储备】「下1次出手后，获得[连携]」：这是一次「获得[连携]」，
                    # 与直接授予共用每完整回合 4 次的额度（t33 回退了 t24 的储备豁免）。
                    self.consume_status(u.uid, "连携储备", "连携储备")
                    self.grant_extra_action(u.uid, "连携", "连携储备")
            self._trigger_links(u)
        self._settle_borrowed_crit(u)
        return predicted

    # ---- 伴生单位（克隆体、异灵，规格第二节）----
    def _free_slot(self, team, start_slot=None):
        """己阵空位。

        默认（`start_slot is None`）保持原口径：**最靠前的空位**（slot 最小者），没有时为 None。
        传 `start_slot` 时改按「从 `start_slot + 1` 起、越界回绕、取第一个空位」——
        这是 [克隆] 的实测落位（Phase 2：全量 22 组真实战报克隆事件 **22/22 命中**；
        原 `free[0]` 命中 **0/22**）。
        """
        taken = {u.slot for u in self.units.values() if u.team == team}
        if start_slot is not None:
            try:
                start_slot = int(start_slot)
            except (TypeError, ValueError):
                start_slot = None
        if start_slot is not None:
            for i in range(9):
                slot = (start_slot + 1 + i) % 9
                if slot not in taken:
                    return slot
            return None
        free = [slot for slot in range(9) if slot not in taken]
        return free[0] if free else None

    def free_slots(self, team):
        """己阵全部空位，按 slot 升序（「在自身的下N个空位上释放分身」按它逐个占位）。"""
        taken = {u.slot for u in self.units.values() if u.team == team}
        return [slot for slot in range(9) if slot not in taken]

    def create_companions(self, owner_uid, kind, count, source_uid=None, source="伴生"):
        """「在自身的下N个空位上释放分身」（规格 §3.1 E3）：按空位数量创建最多 count 个克隆。

        与「创建伴生」的区别只有两点：允许同名多个伴生（uid 加序号），且逐个占下一个空位。
        """
        created = []
        for index in range(max(0, int(count))):
            unit = self.create_companion(owner_uid, kind, source_uid=source_uid, source=source,
                                         allow_multiple=index + 1)
            if unit is None:
                break
            created.append(unit)
        return created

    def create_companion(self, owner_uid, kind, source_uid=None, virtual_contract=None, source="伴生",
                         allow_multiple=0):
        """开战时创建伴生单位（规格第二节）。

        克隆：复制被克隆单位（source_uid）的技能与天命插件，面板与开战值取持有者（以撒）的；落在己阵最靠前的空位，
        仍在常规队列里出手。异灵：复制持有者的「异灵」模板（装配时由「异灵：」原文得出），同格、不进常规队列。
        virtual_contract 是只参与契约种族判断的虚拟契约（克隆极时为元素极 7396，不生成单位）。
        战报里已有同类伴生单位（from-report 已认出）时不重复创建。
        """
        owner = self.units[owner_uid]
        if kind == "天觉契约":
            if not self.era.enable_lingchu_carry:
                self.unsupported("当前时代不支持天觉契约召唤", source)
                return None
            from .carry_runtime import create_summon
            return create_summon(self, owner)
        existing = None if allow_multiple else next(
            (u for u in sorted(self.units.values(), key=lambda x: (x.slot, x.uid))
             if (u.spec.get("relation") or {}).get("kind") == kind
             and (u.spec.get("relation") or {}).get("owner") == owner_uid), None)
        if existing is not None:
            self._emit({"type": "伴生", "unit": existing.uid, "kind": kind, "owner": owner_uid,
                        "note": "战报已有该伴生单位，不重复创建", "source": source})
            return existing
        if kind == "克隆":
            if source_uid not in self.units:
                self.unsupported("克隆没有可克隆的精灵", source)
                return None
            # [克隆] 落位实测：从本体 slot + 1 起递增回绕（22/22 命中，见 _free_slot 注释）
            slot = self._free_slot(owner.team, start_slot=owner.slot)
            if slot is None:
                self.unsupported("己阵没有空位，无法创建克隆体", source)
                return None
        elif kind == "异灵":
            slot = owner.slot                    # 异灵与本体同格（同格不占新格）
        else:
            self.unsupported("未知的伴生单位类型 %s" % kind, source)
            return None
        uid = "%s#%s%s" % (owner_uid, kind, allow_multiple or "")
        try:
            template = companion_spec(owner.spec, kind, uid, slot,
                                      source_spec=self.units[source_uid].spec if source_uid is not None else None,
                                      virtual_contract=virtual_contract)
        except CompanionError as e:
            self.unsupported(str(e), source)
            return None
        unit = self._new_unit(template)
        self.bindings.extend(self._bind_spec(template))
        self._emit({"type": "伴生", "unit": uid, "kind": kind, "owner": owner_uid, "slot": slot,
                    "source": source, "source_unit": source_uid, "race_id": template.get("race_id"),
                    "virtual_contract": template.get("virtual_contract")})
        self._init_era_unit_resources(unit)
        return unit

    def grant_alien_ultimate(self, owner_uid, source):
        """[异灵超杀]：消耗持有者的 1 次[异灵超杀]，令其异灵立刻超杀 1 次（排在本次出手的额外出手之后）。"""
        alien = next((u for u in sorted(self.units.values(), key=lambda x: (x.slot, x.uid))
                      if (u.spec.get("relation") or {}).get("kind") == "异灵"
                      and (u.spec.get("relation") or {}).get("owner") == owner_uid), None)
        if alien is None or not alien.alive or not self.statuses.has(owner_uid, "异灵超杀"):
            return
        self.consume_status(owner_uid, "异灵超杀", source)
        self.grant_extra_action(alien.uid, ALIEN_EXTRA, source)

    # ---- 变身为某单位（规格第三节）----
    def begin_morph(self, holder_uid, source_uid, until, source):
        """「变身为某单位」：持有者保留生命、面板与状态，技能骨架与技能子句插件换成来源单位的，天命与词条不带过来。

        until 为「大回合」：持续到本大回合结束（帝释天 6658）；为「出手」：持有者下一次出手结束后变回（黯轨 7152）。
        来源单位的技能子句插件（子句:<raceId>:normal|ultimate:N）动态绑定到持有者，持有者自己的技能子句在变身期间关闭；
        同一持有者再次变身时先变回，再换成新的来源。
        """
        if until not in ("大回合", "出手"):
            self.unsupported("变身持续单位 %s 未建模" % until, source)
            return
        holder, source_unit = self.units[holder_uid], self.units[source_uid]
        self.end_morph(holder_uid, "变身替换")
        # E 系列 D（2026-10-21）：「变身为某单位」这一步**不**切属性。规格原假设是「同一机制推定」，
        # 但 10-07 奇迹队回归给出了反证：6658 星冕圣王变身成 7266（27 神无极）后，记录 52–54 受击时
        # 战报伤害要求它仍是 22 神暗（预测 1,317,232 命中区间；按来源属性 27 会变成 949,320 不命中）。
        # 证据只覆盖极的[变身契约]（属性变化走战报 ca，见 _execute_action），6658/7152 待试用确认。
        duration = {"unit": "大回合", "left": 1} if until == "大回合" else None
        revert = "出手" if until == "出手" else None
        self.add_status(holder_uid, Status(MORPH_STATUS, source, duration=duration,
                                           params={"source": source_uid, "revert": revert}), source)
        off = []
        for bi, (plugin, _team, owner_uid, _params) in enumerate(self.bindings):
            if owner_uid == holder_uid and bi not in self._binding_off and SKILL_CLAUSE_ID.match(plugin["id"]):
                self._binding_off.add(bi)
                off.append(bi)
        on = []
        for item in source_unit.spec["plugins"]:
            pid = item if isinstance(item, str) else item["id"]
            if not SKILL_CLAUSE_ID.match(pid):
                continue                          # 天命、词条与精灵插件不随变身带过来（技能子句插件含注册表中的）
            for plugin, team, owner_uid, params in self._bind_spec({"uid": holder_uid, "team": holder.team,
                                                                   "plugins": [item]}):
                key = (holder_uid, pid)
                bi = self._morph_index.get(key)
                if bi is None:
                    self.bindings.append((plugin, team, owner_uid, params))
                    bi = len(self.bindings) - 1
                    self._morph_index[key] = bi
                else:
                    self.bindings[bi] = (plugin, team, owner_uid, params)
                self._binding_off.discard(bi)
                on.append(bi)
        self._morph_off[holder_uid] = off
        self._morph_on[holder_uid] = on
        self._emit({"type": "变身", "unit": holder_uid, "source_unit": source_uid, "until": until,
                    "bindings": len(on), "source": source})

    def end_morph(self, holder_uid, source):
        """变回本体：移除变身状态，关闭来源单位的技能子句绑定，恢复持有者自己的技能子句绑定。"""
        if self.statuses.has(holder_uid, MORPH_STATUS):
            self.remove_status(holder_uid, MORPH_STATUS, source)
        self._unbind_morph(holder_uid)

    def _unbind_morph(self, holder_uid):
        on = self._morph_on.pop(holder_uid, None)
        if on is None:
            return
        for bi in on:
            self._binding_off.add(bi)
        for bi in self._morph_off.pop(holder_uid, []):
            self._binding_off.discard(bi)
        self._emit({"type": "变身结束", "unit": holder_uid})

    def _sync_morphs(self):
        """变身状态已不存在（到期、被移除）的持有者立刻变回：绑定随之关闭。"""
        for holder_uid in list(self._morph_on):
            if not self.statuses.has(holder_uid, MORPH_STATUS):
                self._unbind_morph(holder_uid)

    def _lingchu_vigour(self, unit):
        """该单位在气势规则上是否按「有[灵初被动]」处理（官方词条第 2 行「攻击与被攻击不会增加自身气势」）。

        变身期间（[变身]：6658 这类「变身为敌阵单位」）按被变身的**来源单位**判定：
        来源没有[灵初被动]（例如白板 166645）时，普攻照常 +50。证据 f4-c #12/#24：
        6658 变身为白板后用白板普攻 116645 出手，战报气势 0→50（引擎原先按 6658 自己的
        [灵初被动] 预测 0）。E 系列与 41 场里另外两场含变身的战报（10-07 qiji+yisa #25：
        6658→7266；10-07 zx+暗天 #29/#63：6790→7152 与 7152）来源都是灵初单位、没有
        「变身为非灵初单位后普攻」的样本，零反例。[变身契约]（极变身为契约精灵）的契约
        本身是灵初，不涉及这条；纯模拟里来源单位缺失时退回看持有者自己。
        受击侧（`_on_hit_vigour`）与出手侧（`_normal_vigour_lingchu`）共用这一个判据。
        """
        morph = self.statuses.get(unit.uid, MORPH_STATUS)
        source_uid = (morph.params or {}).get("source") if morph is not None else None
        source = self.units.get(source_uid) if source_uid else None
        if source is not None:
            return self.statuses.has(source.uid, "灵初被动")
        return self.statuses.has(unit.uid, "灵初被动")

    def _normal_vigour_lingchu(self, unit):
        """普攻是否按「有[灵初被动]的单位不加气势」处理（F 系列 S5，2026-10-21，待验证）。"""
        return self._lingchu_vigour(unit)

    def _on_hit_vigour(self, actor, target, immune, lethal=False):
        """受击回气：非[灵初被动]单位被命中后 +50（2026-11-03 取证，见
        docs/research/2026-11-04-受击气势-证据与实现.md）。

        官方词条「[灵初被动]」（battleconfig EntryConfigXML，type=2）原文第 2、3 行：
        「攻击与被攻击不会增加自身气势」「攻击满气势的目标不会增加目标气势」——两条合起来
        就是：被攻击会加气势的是**非**灵初单位；灵初持有者攻击满气势目标时也不再给目标加。

        95 场真实战报（`tmp/zhanyi/regen_6248_t10` 输入 + 各自战报）里，非灵初目标「命中且有
        伤害」3584 条：受击前气势 <100 的 2084 条里除 18 条被击杀（战报不给 att_vgs）外全部
        +50，攻方带[灵初被动]且目标已满（>=100）的 1382 条全部不加，攻方非灵初的 191 条
        全部 +50（含 100→150、150→200 的越上限样本）；灵初目标 2569 条里 2562 条不加。
        因此：
        - 目标已被击杀（lethal，由调用方预判）→ 不加（战报 29/29 无 att_vgs）；
        - 目标带[灵初被动]（按变身来源判定）→ 不加（第 2 行）；
        - 攻方带[灵初被动]且目标气势已达**目标自身满气势**（`_max_vigour`）→ 不加（第 3 行）；
        - 其余每次命中 +hit_gain（默认 50），不设 100 硬顶（非灵初攻方打满气势目标仍 +50）。

        r29-l1-passive-q3（2026-11-16）把「满」从全局 `ult_threshold` 改为目标自身的
        `_max_vigour`（输入显式 `max_vigour`，否则回退 `ult_threshold`）：`6802-4450-1`
        R1 `act 11` 灵初 6802 命中气势 `130` 的 4450（`maxPower=150`）仍 `att_vgs='50'`、
        `avg=180`；同场 R3 `act 42` 命中气势 `150 == maxPower` 的 4450 则 `att_vgs='0'`、
        `avg=150`。`6802-5025-1/2` 同样在 `130` 给 `+50 → 180`。⇒ 服务端判满的阈值是
        目标自身 `maxPower`（`ultSuperSkillNo > 0` 则 150，否则 100），不是全局 100。
        未显式设置 `max_vigour` 的既有 95 场输入与单测仍按 `ult_threshold`，行为不变。
        多段口径（待验证）：同一次出手里同一个目标只加一次（`_vigour_paid` 在 `prepare_action`
        里清空）。95 场里非灵初目标的**多段命中样本为 0**，无法正证；这里沿用仓库已定案的
        「受击按出手计」口径（RULE_STATUS「状态持续计数」l3nr-a1/c2：一次出手对同一目标多段只算
        1 次受击），而不是按段累加。
        闪避不走这条路径（`strike` 在闪避分支就返回）；免疫由调用方传入 immune=True 跳过。
        毁灭伤害与反击不经过这里（未建模，见证据笔记「未覆盖」）。
        """
        if lethal or immune or not target.alive:
            return 0
        if target.uid in self._vigour_paid:
            return 0
        if self._lingchu_vigour(target):
            return 0
        if (self._lingchu_vigour(actor)
                and target.vigour >= self._max_vigour(target)):
            return 0
        self._vigour_paid.add(target.uid)
        return self.rules["hit_gain"]

    # ---- 额外出手与额外完整回合 ----
    def _is_servant(self, unit):
        """同格关联单位（神使、异灵）：本体阵亡后仍可跟随出手（异灵见 2026-10-09 秩序异灵修正规格 A3）。

        异灵同样按神使看待：它的额外出手只有「跟随出手」「随从超杀」两类，与神使一致；只有[异灵超杀]
        这类不等同（见 _drain_extra 的气势处理）。
        """
        relation = unit.spec.get("relation") or {}
        return relation.get("kind") in ("神使", "异灵") and relation.get("owner") in self.units

    def grant_extra_action(self, uid, kind, source, times=1):
        """连击/二段连击：本次出手后立即再出手（连续出手中不叠加）；连携：加一次待发连携。"""
        if kind in ("连击", "二段连击"):
            pending = [k for x, k in self.pending_extra if x == uid and k in ("连击", "二段连击")]
            # 2026-12-05（SIM-3.2）：守卫从「正在打连击」放宽到「任何额外出手」。官方词条
            # [连击]＝「额外出手1次（在连续多次出手时无法叠加）」；bi_44822779129 真机
            # #13–#15 是「立即出手 → 连击 → 连携」3 连（#16 已换 0:2176），而旧守卫在
            # 连携那一击里仍会再发一份连击，种子 10/11 实测 4 连。与「连续出手」的守卫同口径。
            if self.acting_extra or pending:
                self._emit({"type": "效果", "effect": "额外出手", "unit": uid, "kind": kind,
                            "note": "连续出手时连击无法叠加", "source": source})
                return
            n = 2 if kind == "二段连击" else 1
            self.pending_extra = [(uid, kind)] * n + self.pending_extra
            self._emit({"type": "效果", "effect": "额外出手", "unit": uid, "kind": kind, "source": source})
        elif kind == "连携":
            self.add_status(uid, Status("待发连携", source, charges=max(1, int(times))), source)
        elif kind in ("跟随出手", "随从超杀"):
            if kind == "跟随出手" and self.acting_extra in ("跟随出手", "连续出手"):
                return
            skill_kind = "ultimate" if kind == "随从超杀" else (self.current_kind or "normal")
            repeat = REPEAT_PREFIX + skill_kind + ":" + kind
            if kind == "随从超杀":
                # 排在已待发的额外出手之后（trial-23-ef 第 2 场：究通灵超杀及其后两次额外出手结束后异灵才超杀）
                self.pending_extra.append((uid, repeat))
            else:
                self.pending_extra = [(uid, repeat)] + self.pending_extra
            self._emit({"type": "效果", "effect": "额外出手", "unit": uid, "kind": kind, "source": source})
        elif kind == ALIEN_EXTRA:
            # [异灵超杀]：排在已待发的额外出手之后执行（见 _drain_extra），不消耗异灵自身的气势
            self.pending_extra.append((uid, REPEAT_PREFIX + "ultimate:" + ALIEN_EXTRA))
            self._emit({"type": "效果", "effect": "额外出手", "unit": uid, "kind": kind, "source": source})
        elif kind == "连续出手":
            # 「连续出手N次」：本次出手后立即再用同一类技能出手 N-1 次（御界次元·龙尊 6645，待验证）；
            # 重复的那几次不再触发新的连续出手
            #
            # 2026-11-25 修复（P3-1，真机标定 + 内部一致性）：守卫原先只拦 acting_extra 以「连续出手」
            # 开头的那一击，挡不住**其他**额外出手（连携 / 连击 / 跟随出手）里再次触发本条——
            # 于是「1 次普攻 + 4 次连携」时，每次连携的出手又会各排 times-1 次连续出手，
            # 单完整回合单只精灵的出手数可达 1+(T-1)+4+4×(T-1) = 10（普攻）/15（超杀）。
            # 证据三条：① 本函数注释与 6645 插件 note 都写「重复的那几次不再触发新的连续出手」，
            # 与旧实现自相矛盾；② 官方原文只写「普攻：连续出手2次；超杀：连续出手3次」，
            # 没有「连携的那次出手也连打 N 次」的依据；③ 95 场真实战报重放里「单个完整回合内
            # 同一只精灵最多出手数」的上界是 5（8526 个出手样本，见 recommend_eval.RUNAWAY_ACTIONS_PER_TURN
            # 的标定说明），10/15 次远超真机观测。
            # 语义上「连续出手N次」是**技能本体**的 N 击（206645 在真机战报里是 3 条独立动作，
            # fbs 为真 1 条 + 2 条 None），与「这一次出手是不是额外出手」无关；
            # 所以任何额外出手（连携/连击/跟随出手/连续出手）都不再新排一组连续出手。
            if self.acting_extra:
                return
            repeat = REPEAT_PREFIX + (self.current_kind or "normal")
            self.pending_extra = [(uid, repeat)] * max(0, int(times) - 1) + self.pending_extra
            self._emit({"type": "效果", "effect": "额外出手", "unit": uid, "kind": kind, "times": times,
                        "source": source})
        else:
            self.unsupported("未知的额外出手类型 %s" % kind, source)

    def _consume_critical_charge(self, unit):
        """每次出手最多消耗一份暴击蓄力，并选数值最高的一份用于本次出手。"""
        charges = [status for status in self.statuses.get_all(unit.uid, "暴击蓄力")
                   if status.charges is not None and status.charges > 0]
        if not charges:
            return
        status = max(charges, key=lambda item: (item.params.get("value", 0), item.source))
        unit.active_crit_bonus = status.params.get("value", 0)
        if self.statuses.consume_instance(unit.uid, status):
            self._emit({"type": "状态结束", "unit": unit.uid, "name": "暴击蓄力", "source": status.source})
        self._emit({"type": "效果", "effect": "暴击蓄力", "unit": unit.uid,
                    "value": unit.active_crit_bonus, "source": status.source})

    def _trigger_links(self, actor):
        """出手结束后结算待发连携：按格子编号，每个完整回合全阵最多「获得[连携]」4 次。

        官方 EntryConfigXML（`cache/play/battleconfig/battleconfig~2026103059541472.swf`）：
        【连携】「在己阵精灵出手后，立刻出手1次（1个完整回合内全阵精灵最多合计获得4次[连携]）」，
        【连携储备】「下1次出手后，获得[连携]；拥有者死亡后会失效」——上限数的是**获得**，
        所以储备转换出来的这条也占同一份额度（t33 按官方原文回退了 t24 的「储备不占额度」口径，
        `combo_used` 是唯一的额度账本，不再有第二套 `COMBO_TOTAL_LIMIT`）。
        """
        if self.rules["combo_trigger"] == "self":
            holders = [actor]
        else:
            holders = sorted((u for u in self.units.values() if u.team == actor.team), key=lambda u: (u.slot, u.uid))
        for u in holders:
            # 阵亡的持有者只有「本次出手里刚阵亡」才继续排连携：战报里它会在这条记录末被复活、
            # 下一条记录就用自己的[连携]出手（E 系列第 2 轮 R6：e5 #10/#26/#40 的夏因神使）；
            # 早先阵亡留下的[待发连携]不排（避免把真正的死亡也排成额外出手）。能否出手仍由
            # `_drain_extra` / 队列取用时判断。
            if not u.alive and not (self.links_allow_fresh_dead and u.uid in self.deaths_this_action):
                continue
            if not self.statuses.has(u.uid, "待发连携"):
                continue
            combo_limit = self.era.combo_grant_limit
            if self.combo_used[u.team] >= combo_limit:
                self._emit({"type": "效果", "effect": "额外出手", "unit": u.uid, "kind": "连携",
                            "note": "本完整回合连携已达 %d 次" % combo_limit, "source": "待发连携"})
                break
            self.consume_status(u.uid, "待发连携", "待发连携")
            self.combo_used[u.team] += 1
            # 连携是「己阵精灵出手后立刻出手」（EntryConfigXML [连携]），在「出手后」钩子里排入的
            # 跟随/随从/异灵超杀之前结算：真机 25/25 次均为本体连携（变身技能）在异灵随从之前
            # （bi_44722972598 等 67 场 PVP 战报全扫）。原实现按 FIFO 一律追加队尾，
            # 当 [异灵超杀] 插件在 _trigger_links 之前执行时，异灵随从会被排到连携前面。
            # 改为插到队首的待发额外出手中「连携/连击」之后、跟随类之前，保持连携相对次序不变。
            insert_at = 0  # MUTATION_OFF
            for idx, (_uid, _kind) in enumerate(self.pending_extra):
                if _kind in ("连携", "连击", "二段连击"):
                    insert_at = idx + 1
                else:
                    break
            self.pending_extra.insert(insert_at, (u.uid, "连携"))

    def peek_extra(self):
        return self.pending_extra[0] if self.pending_extra else (None, None)

    def take_extra(self):
        return self.pending_extra.pop(0) if self.pending_extra else (None, None)

    def clear_extra(self):
        self.pending_extra = []

    def force_next_turn(self, side, source):
        """强制下一个非立即完整回合归该方；立即额外回合不消耗此效果。"""
        self.queue.forced = side
        self._emit({"type": "效果", "effect": "强制下一回合", "team": side, "source": source})

    def grant_extra_turn(self, team, uid, when, source, opener=None):
        """额外完整回合：大回合初插到队首，完整回合后立即开始，大回合末追加到队尾。"""
        if opener is None:
            if when == "大回合初":
                opener = "大回合初额外完整回合"
            elif when == "完整回合后":
                opener = "完整回合后额外完整回合"
            elif when == "大回合末":
                opener = "大回合末额外完整回合"
            else:
                opener = "额外完整回合"
        phase = None
        if when == "大回合初":
            self.queue.push_front(team, uid)
            phase = "front"
        elif when == "完整回合后":
            self.queue.grant_now(team, uid)
        elif when == "大回合末":
            self.queue.append(team, uid)
            phase = "back"
        else:
            self.unsupported("未知的额外回合时机 %s" % when, source)
            return
        self._mark_turn_opener(team, uid, opener, source, phase=phase)
        self._emit({"type": "效果", "effect": "额外回合", "unit": uid, "team": team, "when": when, "source": source})

    # ---- 积木调用的引擎接口 ----
    def strike_context(self, a, t):
        """本次结算的上下文：条件修正（mods.when_ok）按它判定，也是「攻击方修正检查受击方」的基础。"""
        return {"attacker": a, "defender": t, "kind": self.current_kind,
                "targets": len(self.current_targets), "from_queue": self.current_from_queue}

    def _dodge_bonus(self, target):
        """汇总限时闪避率提升与有闪避灵力支持的战略/联袂闪避。"""
        bonus = sum(status.params.get("value", 0.0)
                    for status in self.statuses.get_all(target.uid, "闪避率提升"))
        resource = self.resources.get(target.team, {}).get("闪避灵力", {}).get("value", 0)
        if resource <= 0:
            return bonus
        strategic = self.statuses.has(target.uid, "战略闪避")
        coordinated = self.statuses.has(target.uid, "联袂闪避")
        if coordinated:
            row, depth = target.slot % 3, target.slot // 3
            for ally in self.units.values():
                if (ally.team == target.team and ally.uid != target.uid and ally.alive
                        and abs(ally.slot % 3 - row) + abs(ally.slot // 3 - depth) == 1
                        and self.statuses.has(ally.uid, "战略闪避")):
                    coordinated = True
                    break
            else:
                coordinated = False
        else:
            coordinated = False
        if strategic or coordinated:
            bonus += 5.0
        return bonus

    def conditional_mods(self, u, ctx):
        """该单位在本次结算中生效的条件修正合计 {修正项: 值}。"""
        out = {}
        for item in u.conditional:
            if (item.get("zone") is not None and self.rules["source_zones"] == "mul"):
                continue
            if when_ok(self, item, u, ctx):
                out[item["key"]] = out.get(item["key"], 0.0) + item["value"]
        return out

    def conditional_zone_mods(self, u, ctx):
        """该单位本次生效的条件乘区修正 {乘区: {修正项: 值}}。"""
        out = {}
        if self.rules["source_zones"] == "add":
            return out
        for item in u.conditional:
            zone = item.get("zone")
            if zone is not None and when_ok(self, item, u, ctx):
                mods = out.setdefault(zone, {})
                mods[item["key"]] = mods.get(item["key"], 0.0) + item["value"]
        return out

    def _predict(self, a, t, multiplier, source, judgment, decision=None, dodge_bonus=0.0,
                 skip_dodge=False):
        """返回预测伤害、说明、伤害类型、判定、区间与本段分量。

        条件修正在这里按本次结算的条件生效（写进单位的 active_mods，判定与伤害读取的是同一份值），
        结算结束后立刻还原，所以不会累加到下一次出手。
        """
        ctx = self.strike_context(a, t)
        saved = (a.active_mods, t.active_mods, a.active_zone_mods, t.active_zone_mods)
        a.active_mods, t.active_mods = self.conditional_mods(a, ctx), self.conditional_mods(t, ctx)
        a.active_zone_mods = self.conditional_zone_mods(a, ctx)
        t.active_zone_mods = self.conditional_zone_mods(t, ctx)
        try:
            return self._predict_with_conditions(a, t, multiplier, source, judgment, decision,
                                                 dodge_bonus, skip_dodge)
        finally:
            a.active_mods, t.active_mods, a.active_zone_mods, t.active_zone_mods = saved

    def _predict_with_conditions(self, a, t, multiplier, source, judgment, decision=None,
                                 dodge_bonus=0.0, skip_dodge=False):
        """一次攻击的伤害预测主流程（薄委托）：实现见 aoqi_sim/combat_math.py。

        返回值契约不变：``(value, notes, kind, judgment, range, components)``；
        随机数消费、条件修正的写入/还原与事件顺序全部留在实现侧逐字保留。
        """
        return predict_with_conditions(self, a, t, multiplier, source, judgment, decision,
                                      dodge_bonus, skip_dodge)

    def _whiteboard_additive(self, a, t, multiplier, judgment, decision, dodge_bonus, skip_dodge,
                             stats_a, stats_t, kind):
        """白板精英一段直接伤害（规则 whiteboard_floor=additive）。

        = max(标准核心链, 1) + floor(5% × (攻击 + 3600))：核心链的攻击取「设定 + 3600」（基础攻击不在面板里），
        攻击类型按图鉴职业（白板 job "32" → 魔；阵型加成会让双攻不等，不能按面板判），格挡、受伤降低、元魂减伤
        只作用于核心；额外项之后照常减固伤降低、乘最终减伤（strike 里处理）。dz-zy/zy-d 2026-10-28：攻击 300 万
        打 7 种目标 47 击 42 击逐位相等；攻击低于防御时核心取 1，即 trial-9 的 5181 = 1 + 5180。
        """
        tens = str(a.spec.get("job") or "").split("-")[-1].split(",")[0][:1]
        kind = {"2": "物", "3": "魔"}.get(tens) or kind
        if kind is None:
            self.unsupported("%s 的物攻与魔攻相等，无法判断伤害类型" % a.uid, None)
            components = self._damage_components(a, t, multiplier, judgment, stats_a, stats_t, kind)
            return None, [], None, None, None, components
        akey, dkey = KINDS[kind]
        defense = stats_t[dkey]
        ignore_defense = min(1.0, max(0.0, a.active_mods.get("无视防御", 0.0)))
        if ignore_defense and defense is not None:
            defense = defense * (1 - ignore_defense)
        if defense is None:
            self.unsupported("%s 缺少攻防面板，无法计算伤害" % t.uid, None)
            components = self._damage_components(a, t, multiplier, judgment, stats_a, stats_t, kind)
            return None, [], kind, None, None, components
        j = (dict(decision) if decision is not None else
             dict(judgment, injected=True) if judgment is not None else
             self.judge.decide(a, t, dodge_bonus=dodge_bonus, skip_dodge=skip_dodge))
        power = self.statuses.has(a.uid, "终湮灵力")
        if power:
            j["block"] = False
        elif self.statuses.has(a.uid, "无视格挡") and not j["injected"]:
            j["block"] = False
        elif self.rules["block_mode"] == "power" and not j["injected"]:
            j["block"] = self.counter(t.uid, "格挡之力") >= round(multiplier * 100)
        random_up = self._random_up(a, j)
        components = self._damage_components(a, t, multiplier, j, stats_a, stats_t, kind, random_up)
        attack = math.floor(stats_a[akey]) + WHITEBOARD_FLOOR_BASE
        core, notes = self._hit(attack, defense, multiplier, a, t, j, random_up)
        extra = attack * WHITEBOARD_FLOOR_PERCENT // 100
        if self.rules["whiteboard_floor_multiplier"] == "scale":
            extra = math.floor(extra * multiplier)
        value = None if core is None else max(core, 1) + extra
        notes = list(notes) + ["白板额外伤害 5%%×(攻击+3600) = %s，攻击取设定+3600（dz-zy 2026-10-28）" % extra]
        if power:
            notes.append("终湮灵力：格挡与免疫不生效，不消耗免疫效果")
        components["whiteboard_attack"] = attack
        components["whiteboard_extra"] = extra
        return value, notes, kind, j, None, components

    def _break_extra(self, a, multiplier):
        """破击率加伤（薄委托）：f32 单精度取整与 exact 旧算法的实现见 aoqi_sim/combat_math.py。"""
        return break_extra(a.panel.get("破击率") or 0, a.mod("破击率"), multiplier,
                           self.rules["break_rounding"])

    def _damage_components(self, a, t, multiplier, judgment, stats_a, stats_t, kind, random_up=None):
        """读取本段伤害分量（薄委托）：实现与字段顺序见 aoqi_sim/combat_math.py。"""
        return damage_components(self, a, t, multiplier, judgment, stats_a, stats_t, kind, random_up)

    def _source_zone_components(self, a, t):
        """来源乘区明细与合并系数（薄委托）：3 元组契约见 aoqi_sim/combat_math.py。"""
        return source_zone_components(self.rules["source_zones"], a, t)

    def _hit(self, attack, defense, multiplier, a, t, j, random_up):
        """一段伤害：把来源乘区拆开，并把随机增伤单独交给 hit_damage。"""
        restraint = self.restraint_coef(a, t)
        raw = self.restraint_coef(a, t, report=False, raw=True)
        restore = restraint == 1.0 and raw < 1.0
        if restore:
            restraint = raw
        vigour = 1.0
        if (self.current_kind == "ultimate" and self.rules["vigour_bonus"] == "mul"
                and self.current_vigour_before is not None):
            vigour = 1 + max(0, self.current_vigour_before - 100) / 100.0
        zones_up, zones_down, zone_factor = self._source_zone_components(a, t)
        zone_up = late_up = 1.0
        for zone, rate in zones_up.items():
            if zone in LATE_ZONES:
                late_up *= 1 + rate
            else:
                zone_up *= 1 + rate
        zone_down = late_down = 1.0
        for zone, rate in zones_down.items():
            if zone in LATE_ZONES:
                late_down *= 1 - rate
            else:
                zone_down *= 1 - rate
        # 时代定制的伤害管线（EraPack.damage_pipeline）：为 None 时**绝不传 pipeline 参数**，
        # 保证既与「未合入 pipeline 支持的 hit.py」100% 兼容，也让灵初的调用逐个字节不变。
        pipeline_kwargs = {}
        if self.era.damage_pipeline is not None:
            pipeline_kwargs["pipeline"] = self.era.damage_pipeline
        value, notes = hit_damage(attack, defense, multiplier, a.mod("伤害提升"),
                                  t.mod("受伤减少"), j["critical"], j["block"], self.rules,
                                  hero_up=a.hero_up, hero_down=t.hero_down,
                                  zone_factor=zone_factor, zone_up=zone_up, zone_down=zone_down,
                                  random_up=random_up, damage_taken_up=t.mod("受伤提升"),
                                  damage_down=a.mod("伤害降低"),
                                  crit_bonus=a.mod("暴伤提升"),
                                  restraint=restraint, vigour=vigour, restraint_restore=restore,
                                  late_up=late_up, late_down=late_down, **pipeline_kwargs)
        return value, notes

    def restraint_coef(self, a, t, report=True, raw=False):
        """返回攻方属性对受击方属性的克制系数；缺数据时按 1 并记录一次原因。

        raw=True 时不计[逆克制不减伤]，返回表中的原系数。
        """
        if self.rules["restraint"] == "off":
            return 1.0
        table = self.input["scene"]["restraint"]
        if table is None:
            marker = ("缺少克制表", a.uid)
            if report and marker not in self.reported_restraint:
                self.reported_restraint.add(marker)
                self.unsupported("场景没有属性克制表，单位 %s 的属性克制按 1 计" % a.uid, "属性克制")
            return 1.0
        missing = [unit for unit in (a, t) if unit.element is None]
        if missing:
            for unit in missing:
                marker = ("缺少属性", unit.uid)
                if report and marker not in self.reported_restraint:
                    self.reported_restraint.add(marker)
                    self.unsupported("单位 %s 没有属性（element），属性克制按 1 计" % unit.uid, "属性克制")
            return 1.0
        # 复合属性（逗号串，见 _first_element_part）按首个成分查表：官方克制表只有单一属性键，
        # 直接拿 "10023,23" 查必然落到「未收录」并按 1.0 计（trial-28-A 的 156% 偏差）。
        attacker_key = _first_element_part(a.element)
        target_key = _first_element_part(t.element)
        row = table["coeffs"].get(attacker_key, {})
        coefficient = row.get(target_key)
        if coefficient is None:
            marker = ("未收录属性组合", a.uid)
            if report and marker not in self.reported_restraint:
                self.reported_restraint.add(marker)
                self.unsupported("单位 %s 对单位 %s 的属性组合（%s→%s）未收录，属性克制按 1 计" %
                                 (a.uid, t.uid, a.element, t.element), "属性克制")
            return 1.0
        if not raw and coefficient < 1.0 and self.statuses.has(a.uid, "逆克制不减伤"):
            return 1.0
        return coefficient

    def _change_to_restraining_element(self, unit, target):
        """克制变色：在自身当前属性档内选最大克制系数，并列按属性数值升序（待验证）。"""
        status = self.statuses.get(unit.uid, "克制变色")
        if status is not None:
            self.switch_to_restrain(unit.uid, target.uid, status.source)

    def switch_to_restrain(self, uid, target_uid, source):
        """变为克制目标的属性：在自身当前属性档内选最大克制系数，大于 1 才变，并列按属性数值升序（待验证）。"""
        unit, target = self.units[uid], self.units[target_uid]
        table = self.input["scene"]["restraint"]
        if table is None or target.element is None:
            return
        # 档位判定与查表都按首个成分：复合属性的 element 本体保持原样，只在解析时拆解
        # （与 restraint_coef 共用同一口径，避免「变色算的档」与「伤害算的档」不一致）。
        current = _first_element_part(unit.element)
        target_element = _first_element_part(target.element)
        candidates = ()
        for start in (21, 10021):
            tier = tuple(str(n) for n in range(start, start + 8))
            if current in tier:
                candidates = tier
                break
        best, coefficient = unit.element, 1.0
        for element in candidates:
            value = table["coeffs"].get(element, {}).get(target_element, 1.0)
            if value > coefficient:
                best, coefficient = element, value
        if best != unit.element:
            old, unit.element = unit.element, best
            self._emit({"type": "效果", "effect": "属性变化", "unit": unit.uid,
                        "from": old, "to": best, "source": source})

    def switch_to_restrained(self, uid, by_uid, source, temporary=False):
        """受击方在当前属性档内变为克制方最克制的属性；并列按属性数值升序。"""
        unit, by = self.units[uid], self.units[by_uid]
        table = self.input["scene"]["restraint"]
        if table is None or by.element is None:
            return
        current = _first_element_part(unit.element)
        by_element = _first_element_part(by.element)
        candidates = ()
        for start in (21, 10021):
            tier = tuple(str(n) for n in range(start, start + 8))
            if current in tier:
                candidates = tier
                break
        best, coefficient = unit.element, 1.0
        for element in candidates:
            value = table["coeffs"].get(by_element, {}).get(element, 1.0)
            if value > coefficient:
                best, coefficient = element, value
        changed = self.statuses.get(uid, "属性被改")
        if best == unit.element:
            if not temporary and changed is not None:
                # 永久改成的属性与临时属性相同：同样取消回合末恢复。
                self.remove_status(uid, "属性被改", source)
            return
        original = changed.params["orig"] if changed is not None else unit.element
        if temporary:
            self.add_status(uid, Status("属性被改", source, max_stacks=1,
                                        duration={"unit": "大回合", "left": 1}, params={"orig": original}), source)
        elif changed is not None:
            # 后续永久改属性覆盖临时效果，不在回合末恢复。
            self.remove_status(uid, "属性被改", source)
        self.change_element(uid, best, source)

    def _random_up(self, a, j):
        """本次攻击的随机增伤取值：判定注入（重放、对照）时取中值，否则按种子随机抽取。"""
        total = 0.0
        for lo, hi in a.random_up:
            total += (lo + hi) / 2 if j["injected"] else self.judge.rng.uniform(lo, hi)
        return total

    def _random_range(self, a, t, attack, defense, multiplier, j):
        """区间预测：同一段攻击按随机增伤的下限与上限各算一次；结果按升序给出。"""
        if not a.random_up:
            return None
        out = [self._hit(attack, defense, multiplier, a, t, j, total)[0]
               for total in (sum(x[0] for x in a.random_up), sum(x[1] for x in a.random_up))]
        return sorted(out)

    @staticmethod
    def _apply_ops(ran, ops):
        """把预测值的后处理按顺序套到区间两端（薄委托）：实现见 aoqi_sim/combat_math.py。"""
        return apply_ops(ran, ops)

    def _absorb_attack_started_willpower(self, actor, multiplier):
        """把「攻击前」期间新获得的[战意激增]计入**本段**倍率，返回 (新倍率, 本次吃进的状态实例列表)。

        为什么需要这一步：`_execute` 在进入攻击段循环之前只读一次 [战意激增]
        （`_execute` 的「战意激增：本次出手的每段攻击倍率加上状态参数」），并把那一份实例留到出手末
        统一移除。插件可以在更晚的「攻击前」时机再挂一份（[圣火助力] 的「攻击前 … 获得[战意激增·200%]」、
        [秩序灵力] 的「攻击前 … 行动者获得[战意激增·200%]」、[果宝七星剑] 一类倍率强化写法），
        这份新状态按原文就是「下 1 次攻击」的加成，必须落在**本次** strike 上；否则会白白留到出手末被清掉。

        防双重叠加：只排除「出手开始时就已经在身上」的实例（`self._willpower_at_action_start`）——
        它们已由 `_execute` 开头的 bonus 读入，再算一次就重复了。**出手期间新获得**的每一份对本次出手的
        每一段都生效（原文「下1次攻击」作用于整次出手：多目标时第 2、3 段同样要吃到，Phase 4 P2-1），
        单个 strike 内部只调用本方法一次，所以同一段不会重复相加。
        返回的新倍率供 strike 直接使用；吃进的状态实例由 `_execute` 收尾时统一移除
        （出手末的 `remove_status_source` 会连新挂的一起清掉，这正是「出手后消耗」的口径）。
        """
        if multiplier is None:
            return multiplier, []
        if not getattr(self, "_willpower_in_action", 0):
            return multiplier, []          # 不在出手的攻击段里（单独 strike）：沿用既有口径
        # 出手开始时就已经在身上的那几份：本次出手的倍率口径是「只用最近获得的那一份」（既有语义），
        # 这里只补**本次出手期间新获得**的，避免把更早的旧份也叠进来改变既有回归。
        at_start = getattr(self, "_willpower_at_action_start", set())
        extra, eaten = 0.0, []
        for status in self.statuses.get_all(actor.uid, "战意激增"):
            if id(status) in at_start:
                continue
            extra += status.params.get("value", 0) * max(1, status.stacks or 1)
            eaten.append(status)
        if eaten:
            self._emit({"type": "效果", "effect": "战意激增当击生效", "unit": actor.uid,
                        "value": extra, "multiplier": multiplier + extra, "source": "攻击前"})
        return (multiplier + extra if eaten else multiplier), eaten

    def strike(self, actor_uid, target_uid, multiplier, source, judgment=None, applied_value=None,
               segment=None, base_multiplier=None):
        """一段直接伤害，返回引擎算出的伤害（算不出时为 None）。applied_value 不为 None 时按它扣血（重放用）。"""
        a, t = self.units[actor_uid], self.units[target_uid]
        if not t.alive:
            return None
        # 每段预测前先攻方、后受击方变色；未知倍率的重放伤害也保持这个顺序（待验证）。
        self._change_to_restraining_element(a, t)
        self._change_to_restraining_element(t, a)
        # 「在攻击第N位目标前」：本次出手里按受击顺序第几个不同目标（含当前这个，重复目标不递增）；
        # 「攻击前」也带上本段倍率，「受到攻击前」的条件（如[渡劫金丹]的「倍率大于等于400%」）要用
        seen_targets = self.execute_target_stack[-1] if self.execute_target_stack else ()
        self.fire("攻击前", actor=a, target=t,
                  event_hit={"multiplier": multiplier},
                  event_distinct_index=len(seen_targets) + (0 if target_uid in seen_targets else 1))
        # 「攻击前」期间新获得的[战意激增]当击生效：_execute 在进入攻击段循环之前只读过**出手前**已有的
        # 那一份（见本方法上方的 bonus 计算），[圣火助力]/[秩序灵力]一类插件在「攻击前」挂上的 [战意激增]
        # 若不在这里补，本次 strike 的伤害与格挡消耗都按旧倍率结算，而状态又会在出手末被清掉（白丢）。
        # 2026-12-04 Wave 15（F2 实证修复，Phase 2C 裁定）：保留不含[战意激增]的基础段倍率供克制降魂使用；
        # 单独调用 strike（未传 base_multiplier）时取传入的原始 multiplier（不含 _absorb_attack_started_willpower）。
        drain_base_multiplier = multiplier if base_multiplier is None else base_multiplier
        multiplier, consumed_now = self._absorb_attack_started_willpower(a, multiplier)
        if not t.alive:
            return None
        if self.execute_target_stack:
            self.execute_target_stack[-1].add(target_uid)
        self._mark_attacked(target_uid)
        power = self.statuses.has(actor_uid, "终湮灵力")
        immune = False
        revelation_stacks = 0
        immune_cost_calc = None
        if multiplier is not None:
            # 免疫之力先于闪避结算；神命启示按层减少兑换点数，最低仍需100点。
            revelation_stacks = self.statuses.stacks(target_uid, "神命启示")
            immune_cost_calc = max(100, round(multiplier * 200) - revelation_stacks * 100)
            if (not power and self.statuses.has(target_uid, "免疫之力")
                    and self.counter(target_uid, "格挡之力") >= immune_cost_calc):
                immune = True
                self.add_counter(target_uid, "格挡之力", -immune_cost_calc, "免疫之力")
                self.add_status(target_uid, Status("免疫", "免疫之力", tags=("正面",),
                                                  duration={"unit": "受击", "left": 1}), "免疫之力")
                self._emit({"type": "效果", "effect": "免疫之力", "unit": target_uid,
                            "cost": immune_cost_calc, "source": "免疫之力", "segment": segment})
        immune_active = not power and self.statuses.has(target_uid, "免疫")
        if immune:
            immune_via = "免疫之力兑换"
            immune_cost = immune_cost_calc
            immune_status_source = {"source": "免疫之力", "giver": None}
        elif immune_active:
            immune_via = "已有免疫"
            immune_cost = None
            status_obj = self.statuses.get(target_uid, "免疫")
            giver = None
            if status_obj is not None:
                giver = getattr(status_obj, "giver", None)
                if giver is None and status_obj.params:
                    giver = status_obj.params.get("source_uid")
            immune_status_source = {"source": status_obj.source if status_obj else None, "giver": giver}
        else:
            immune_via = None
            immune_cost = None
            immune_status_source = None
        dodge_bonus = self._dodge_bonus(t)
        dodge_context = self.strike_context(a, t)
        saved_mods = (a.active_mods, t.active_mods)
        a.active_mods, t.active_mods = (self.conditional_mods(a, dodge_context),
                                        self.conditional_mods(t, dodge_context))
        try:
            dodge_probability = (0.0 if power else
                                 self.judge.dodge_probability(a, t, dodge_bonus))
            if self.dodge_observer is not None:
                expected = bool(judgment.get("dodge")) if judgment is not None else None
                self.dodge_observer(a, t, dodge_probability, expected)
            if judgment is not None:
                j = dict(judgment)
                j.update({"critical": bool(judgment.get("critical")),
                          "block": bool(judgment.get("block")),
                          "dodge": bool(judgment.get("dodge")) and not power,
                          "injected": True})
            else:
                judge_key = (a.uid, t.uid)
                next_count = self.judge.counts.get(judge_key, 0) + 1
                forced = self.judge.injected.get(judge_key + (next_count,))
                j = (self.judge.decide(a, t, dodge_bonus=dodge_bonus, skip_dodge=power)
                     if dodge_probability > 0 or forced is not None else None)
        finally:
            a.active_mods, t.active_mods = saved_mods
        if j is not None and j.get("dodge"):
            # 免疫已先结算；闪避仍独立成立，可与免疫同时记录，且不生成伤害事件。
            j["critical"] = j["block"] = False
            dodge_immune = bool(immune or immune_active)
            damage_nullified = bool(not power and not dodge_immune
                                    and self.statuses.has(target_uid, "免伤"))
            event_hit = {"critical": False, "block": False, "immune": dodge_immune,
                         "damage_nullified": damage_nullified, "dodged": True,
                         "multiplier": multiplier, "dodge_probability": dodge_probability,
                         "restraint": self.restraint_coef(a, t, report=False, raw=True)}
            self._preserve_received_attack_status(target_uid, "免疫", power)
            self._preserve_received_attack_status(
                target_uid, "免伤", power or (dodge_immune and not damage_nullified))
            if self.immune_observer is not None:
                expected = judgment.get("immune_reported") if judgment is not None else None
                obs_segment = judgment.get("segment_index") if judgment is not None else None
                self.immune_observer(a, t, event_hit, expected, self.current_skill_id, obs_segment)
            dodge_event = self._emit({"type": "效果", "effect": "闪避", "unit": target_uid, "actor": actor_uid,
                                     "multiplier": multiplier, "segment": segment,
                                     "immune": dodge_immune, "immune_via": immune_via,
                                     "immune_cost": immune_cost,
                                     "immune_status_source": immune_status_source,
                                     "nullified": damage_nullified,
                                     "power_ignored": bool(power)})
            if multiplier is not None:
                self.change_resource(t.team, "闪避灵力", -multiplier * 100, "闪避")
            self.fire("受击", actor=a, target=t, event_hit=event_hit)
            hp_before = t.hp
            preserve = (("免疫", "免伤") if power else
                        (("免伤",) if dodge_immune and not damage_nullified else ()))
            shared_consumed = self._consume_hit_segment(target_uid, preserve)
            self._note_hit_baseline(target_uid)
            self._note_hit_segment(target_uid, dodge_event, shared_consumed)
            self._remove_unblocked_hit_statuses(target_uid, event_hit)
            self.fire("受击后", actor=a, target=t, event_damage=0, event_hit=event_hit,
                      event_hp_loss=max(0, hp_before - t.hp))
            self.fire("闪避后", actor=a, target=t)
            self._fire_after_attack(a, t, event_hit, 0)
            self._check_end()
            return 0
        # 2026-12-04 Wave 15（F2）：克制降魂的累计点**不在这里**。要等 critical / block 定案之后才能按
        # 「技能倍率 × 克制 × 暴击 × 格挡」累加，见下方构造 event_hit 之后的同名注释块。
        # 攻击者有[无视格挡]时本段不能格挡；[免疫之力]优先于格挡（见 RULE_STATUS「免疫之力」）
        no_block = self.statuses.has(actor_uid, "无视格挡") and not power
        if not no_block and self.conditional_mods(a, self.strike_context(a, t)).get("无视格挡"):
            # 「攻击带有[X]的精灵时…不会触发格挡」（撼空龙皇 7257 天命）：条件修正按本次结算生效，
            # 本次攻击不做格挡判定、也不消耗[格挡之力]
            no_block = True
        if (not no_block and self.statuses.has(actor_uid, "次元锋刃")
                and base_job(t.spec.get("job")) in ("神速", "神攻")):
            no_block = True                      # [次元锋刃]：攻击神速、神攻精灵时不会触发格挡（御界次元·龙尊 6645）
        immune_clear = False
        damage_nullified = False
        unscaled_value = None
        self.last_predicted_damage = None
        instant = self.statuses.get(actor_uid, "瞬杀")
        probability_instant = instant is not None and "chance" in instant.params
        # 「若<条件>，则触发概率提升」：判定时按条件替换概率（莉莉丝 7090 无男性精灵时为 100%）
        instant_chance = None
        if probability_instant:
            instant_chance = instant.params["chance"]
            upgrade = instant.params.get("chance_if")
            if isinstance(upgrade, dict):
                instant_condition = {"actor": a, "target": t, "owner": a, "team": a.team,
                                     "statuses": self.statuses, "units": self.units,
                                     "unit_counters": self.unit_counters, "engine": self,
                                     "scene": self.input["scene"], "round": self.round,
                                     "kind": self.current_kind, "skill_id": self.current_skill_id}
                if matches(upgrade.get("if") or {}, instant_condition):
                    instant_chance = upgrade["chance"]
        instant_up = instant.params.get("value", 3999999) if instant is not None else 0
        instant_roll = None
        # 预测值的每一步后处理（加减定值、最终减伤、免疫等）同时记在 post_ops 里，最后原样套到随机增伤区间两端，
        # 保证区间与中值预测同口径（之前区间漏了固伤提升等，trial-35 秩序连中值都落在区间外）
        post_ops = []
        unscaled_ops = None
        if multiplier is None:                   # 倍率未知：只按给定的实际伤害扣血（重放用）
            value, notes, kind, j, ran, components = None, [], None, None, None, None
        else:
            value, notes, kind, j, ran, components = self._predict(
                a, t, multiplier, source, judgment, decision=j, dodge_bonus=dodge_bonus, skip_dodge=power)
            if no_block and j is not None and not j["injected"]:
                j["block"] = False
            # 白板精英的保底伤害已经把结果定死：下面的定值与乘区后处理（固伤提升、全伤提升、[瞬杀]、固伤降低、
            # 坚固防御、最终减伤）一律跳过（trial-9：与目标减伤无关）；[免疫]、[免伤]、闪避、格挡之力消耗、
            # 灵盾与噬神护盾仍走原有逻辑。
            whiteboard = bool(components is not None and components.get("whiteboard_floor"))
            fixed = self.statuses.get_all(actor_uid, "固伤提升")
            whole = self.statuses.get_all(actor_uid, "全伤提升")
            reduction = self.statuses.get_all(target_uid, "固伤降低")
            solid = self.statuses.get(target_uid, "坚固防御")
            if components is not None:
                fixed_up = components["fixed_up"]
                whole_up = components["whole_up"]
                instant_up = components["instant_up"]
                fixed_down = components["fixed_down"]
                solid_down = components["solid_down"]
            if value is not None:
                # 词条里的「攻击伤害倍率 × ARG」按百分数倍率取（200% 技能取 200）：对照战报中
                # [固伤提升·5000] 在 200% 技能上正好多出 1,000,000，且格挡时不减半（见 RULE_STATUS「固伤与全伤」）
                # 同名不同数值的固伤/全伤各自保存（status.VALUE_KEYED），这里逐份相加
                if fixed and not whiteboard:     # 固伤提升：伤害增加「攻击倍率(百分数) × ARG」
                    value, notes = value + fixed_up, list(notes) + ["固伤提升 %s" % fixed_up]
                    post_ops.append(lambda v, d=fixed_up: v + d)
                if whole and not whiteboard:     # 全伤提升：伤害增加「攻击倍率(百分数) × ARG」，不受暴击、格挡影响
                    value, notes = value + whole_up, list(notes) + ["全伤提升 %s" % whole_up]
                    post_ops.append(lambda v, d=whole_up: v + d)
                if instant is not None and not probability_instant and not whiteboard:
                    value, notes = value + instant_up, list(notes) + ["瞬杀固伤提升 %s" % instant_up]
                    post_ops.append(lambda v, d=instant_up: v + d)
                    self.consume_status(actor_uid, "瞬杀", source)
                if reduction and not whiteboard:
                    value, notes = max(0, value - fixed_down), list(notes) + ["固伤降低 %s" % fixed_down]
                    post_ops.append(lambda v, d=fixed_down: max(0, v - d))
                if solid is not None and not whiteboard:
                    value, notes = max(0, value - solid_down), list(notes) + [
                        "坚固防御降低定值伤害 %s" % solid_down]
                    post_ops.append(lambda v, d=solid_down: max(0, v - d))
                if probability_instant and not whiteboard:
                    v0 = math.floor(value)
                    if applied_value is not None:
                        if components is not None:
                            final_factor = components["final_factor"]
                        else:
                            final_factor = 1.0
                            if self.rules["final_down"] == "mul":
                                for final_value, _final_source in t.final_down:
                                    final_factor *= 1 - final_value
                        threshold = math.floor((v0 + instant_up / 2.0) * final_factor)
                        instant_roll = applied_value >= threshold
                        roll_source = "战报反推"
                    else:
                        instant_roll = self.judge.rng.random() < instant_chance
                        roll_source = "随机"
                    if instant_roll:
                        value += instant_up
                        notes = list(notes) + ["瞬杀固伤提升 %s" % instant_up]
                        post_ops.append(lambda v, d=instant_up: v + d)
                    else:
                        instant_up = 0
                    if components is not None:
                        components["instant_up"] = instant_up
                    notes = list(notes) + ["概率瞬杀（%s）：%s" % (
                        roll_source, "触发" if instant_roll else "未触发")]
                    self.consume_status(actor_uid, "瞬杀", source)
                unscaled_value = math.floor(value)
                unscaled_ops = list(post_ops) + [math.floor]
                if (self.rules["final_down"] == "mul" and t.final_down and not whiteboard):
                    final_factor = components["final_factor"] if components is not None else 1.0
                    if components is None:
                        for final_value, _final_source in t.final_down:
                            final_factor *= 1 - final_value
                    staged_core = (self.rules["core_rounding"] == "staged"
                                   and self.rules["source_zones"] == "mul"
                                   and self.rules["hero_rates"] == "mul"
                                   and self.rules["random_up_mode"] == "mul")
                    if staged_core:
                        final_reduction = round(1 - final_factor, 9)
                        value = value - math.floor(value * final_reduction)
                        post_ops.append(lambda v, r=final_reduction: v - math.floor(v * r))
                    else:
                        value = math.floor(value * final_factor)
                        post_ops.append(lambda v, f=final_factor: math.floor(v * f))
                    notes = list(notes) + ["最终减伤 ×%.4f" % final_factor]
                if self.statuses.has(target_uid, "免疫") and not power:
                    value, notes = 0, list(notes) + ["免疫攻击伤害"]
                    unscaled_value = 0
                    post_ops.append(lambda v: 0)
                    unscaled_ops = [lambda v: 0]
                    immune_clear = True
            elif probability_instant and applied_value is not None:
                instant_roll = False
                notes.append("概率瞬杀（战报反推）：缺少不含瞬杀伤害的预测，按未触发处理")
                if components is not None:
                    components["instant_up"] = 0
                self.consume_status(actor_uid, "瞬杀", source)
        damage_nullified = (not power and not immune and not immune_clear
                            and not self.statuses.has(target_uid, "免疫")
                            and self.statuses.has(target_uid, "免伤"))
        if damage_nullified and value is not None:
            value, unscaled_value = 0, 0
            post_ops.append(lambda v: 0)
            unscaled_ops = [lambda v: 0]
            notes = list(notes) + ["免伤：受到的攻击伤害降为0"]
        self.last_predicted_damage = None if value is None else math.floor(value)
        if j is None:
            j = dict(judgment or {"critical": False, "block": False}, injected=judgment is not None)
            if power:
                notes.append("终湮灵力：格挡与免疫不生效，不消耗免疫效果")
        j.setdefault("dodge", False)
        # 预测不扣资源；每段实际受击在此收集判定并且只扣一次。
        # 点数够本次消耗时即使判定不格挡也照扣（7 场刷关重放显示「自动消耗」，见 RULE_STATUS「格挡之力」）。
        points = self.counter(target_uid, "格挡之力")
        cost = round(multiplier * 100) if multiplier is not None else None
        if self.block_observer is not None and j["injected"]:
            reported = judgment if judgment is not None else j
            self.block_observer(a, t, cost, points, reported["block"], power, immune or no_block)
        if (self.rules["block_mode"] == "power" and not power and not immune and not no_block
                and cost is not None and (j["block"] or points >= cost)):
            n = min(points, cost) if j["injected"] else cost
            self.add_counter(target_uid, "格挡之力", -n, "格挡")
        if power:
            j["block"] = False
        if value is None and applied_value is None:
            return None
        if components is not None:
            components["critical"], components["block"], components["immune"] = (
                j["critical"], j["block"], immune_clear)
        event_hit = {"critical": bool(j.get("critical")), "block": bool(j.get("block")),
                     "immune": bool(immune or immune_clear or
                                    (self.statuses.has(target_uid, "免疫") and not power)),
                     "damage_nullified": damage_nullified,
                     "dodged": False, "dodge_probability": dodge_probability,
                     "multiplier": multiplier,
                     "restraint": self.restraint_coef(a, t, report=False, raw=True)}
        # 2026-12-04 Wave 15（F2 实证修复，`bi_44723417995` 同构）：克制降魂的累计口径由「只加技能倍率」
        # 改为「基础段倍率（不含[战意激增]）× 克制系数 × 暴击倍率 × 格挡倍率」：
        # ① bi_44723417995 #40/#43 实证：带[战意激增·450%]的 107336（2.0→6.5）打克制目标时，#43 格挡非暴击
        #    实机 0 扣魂（2.0×1.5×0.5=1.5<2.0，若计入战意激增则 4.875 会误扣 −2）、#40 实机 −3（若计入则会扣 −4）；
        # ② 全库 15 场 / 392 次究完整出手里，12 笔判别样本（单段 + 技能倍率 2.0 + 该记录出现 vc = −3）全部显示
        #    floor(2.0 × 1.5 × 2.0 / 2.0) = 3，纯倍率口径 1 与 12/12 实测冲突。未观测边界：107320/207320、多段与跨出手余数。
        # 位置约束（两条都必须守）：① 在闪避早退 `return 0` 之后 —— 闪避段没有伤害，不参与累计；
        # ② 在 `event_hit` 构造之后 —— 要等 critical / block 定案才能乘暴击 / 格挡倍率，而重放时
        # `judgment` 注入的 critical / block 会原样落进 event_hit。余数不跨出手：`_execute` 开头已复位。
        if drain_base_multiplier is not None and event_hit["restraint"] > 1:
            eff_mult = drain_base_multiplier * event_hit["restraint"]
            if event_hit["critical"]:
                eff_mult *= float(self.rules["crit_factor"])
            if event_hit["block"]:
                eff_mult *= float(self.rules["block_factor"])
            self.current_restrained_multiplier += eff_mult
        if event_hit["critical"]:
            self.current_action_critical = True
        self._preserve_received_attack_status(target_uid, "免疫", power)
        # 2026-11-20 真机 L3-06a（l3-06a-im-vs-nullify-1/2，2/2 一致）：
        # [免疫] 优先挡下该段（isIm=True）时，同体 [免伤]（40200）同段一并消耗（bd_bfs=0_40200_1），
        # 故仅在 [终湮灵力]（power）绕过时保留 [免伤]，不再因 event_hit["immune"] 保留。
        self._preserve_received_attack_status(target_uid, "免伤", power)
        if self.immune_observer is not None:
            expected = judgment.get("immune_reported") if judgment is not None else None
            obs_segment = judgment.get("segment_index") if judgment is not None else None
            self.immune_observer(a, t, event_hit, expected, self.current_skill_id, obs_segment)
        # 设计 3.2：先钩子「受击」，再扣灵盾、扣生命，然后立即结算死亡
        self.fire("受击", actor=a, target=t, event_hit=event_hit)
        if not t.alive:                          # 受击钩子里已经死了：不再扣血、不再结算死亡
            # 旧口径下这一段不递减「受击」（早退发生在递减之前）；按出手扣时在出手末显式跳过该目标，
            # 避免把旧代码不会发生的一次消耗凭空加上（被伤害打死的目标旧代码照常递减，不受这条影响）。
            self._note_hit_hook_death(target_uid)
            return value
        dealt = value if applied_value is None else applied_value
        # 2026-11-23（F19）：带 applied_value 但**不是重放**（judgment 为 None，只有 e2e 的定点伤害）时，
        # [免疫]/[免伤] 仍要把这一段归零——否则预测已归零、扣血却照用 applied_value。
        # 重放一律带 judgment（战报判定），因此模拟回归与重放同步完全不受影响。
        if applied_value is not None and judgment is None and (event_hit["immune"] or damage_nullified):
            dealt = 0
        if self.statuses.has(target_uid, "噬神灵界"):
            counter_name = self._shenshen_round_counter
            count = self.counter(target_uid, counter_name)
            incoming = value if value is not None else dealt
            if count < self._shenshen_round_limit:
                absorbed = min(self._shenshen_shield, max(0, incoming))
                self.unit_counters[(target_uid, counter_name)] = count + 1
                if absorbed < self._shenshen_shield:
                    self.add_counter(target_uid, "吞噬灵力", 1, "噬神灵界")
                self._emit({"type": "效果", "effect": "噬神护盾", "unit": target_uid,
                            "absorbed": absorbed, "source": "噬神灵界"})
                if applied_value is None:
                    dealt = max(0, dealt - absorbed)
                if value is not None:
                    value = max(0, value - absorbed)
                    post_ops.append(lambda v, d=absorbed: max(0, v - d))
        hp_before = t.hp
        # 受击回气（2026-11-03 取证，见 `_on_hit_vigour`）：非[灵初被动]单位被命中后 +50。
        # 在扣血之前结算（气势变化先于伤害入日志），但按「这一击会不会打死它」预判：
        # 战报里 29/29 条被击杀的受击记录都没有 att_vgs，所以致死一击不加。
        lethal = dealt - min(t.shield, dealt) >= t.hp
        hit_gain = self._on_hit_vigour(a, t, event_hit["immune"], lethal)
        if hit_gain:
            self.change_vigour(target_uid, hit_gain, "受击")
        ran_unscaled = None
        if ran is not None and value is not None:
            ran_unscaled = (self._apply_ops(ran, unscaled_ops) if unscaled_ops is not None else None)
            ran = self._apply_ops(ran, post_ops)
        shield_before = t.shield
        damage_event = self._apply_damage(a, t, dealt, source, {
            "predicted": value, "unscaled_predicted": unscaled_value,
            "critical": j["critical"], "block": j["block"],
            "injected": j["injected"], "kind": kind, "notes": notes,
            "range": ran, "range_unscaled": ran_unscaled,
            "damage_type": "直接", "components": components,
            "instant_roll": instant_roll,
            "segment": segment,
            "immune": event_hit["immune"],
            "immune_via": immune_via,
            "immune_cost": immune_cost,
            "immune_status_source": immune_status_source,
            "nullified": damage_nullified,
            "power_ignored": bool(power),
        })
        preserve = (("免疫", "免伤") if power else
                    (("免伤",) if event_hit["immune"] and not damage_nullified else ()))
        shared_consumed = self._consume_hit_segment(target_uid, preserve)
        self._note_hit_baseline(target_uid)
        self._note_hit_segment(target_uid, damage_event, shared_consumed)
        self._remove_unblocked_hit_statuses(target_uid, event_hit)
        self.fire("受击后", actor=a, target=t, event_damage=dealt, event_hit=event_hit,
                  event_hp_loss=max(0, hp_before - t.hp),
                  event_shield_loss=max(0, shield_before - t.shield))
        self._fire_after_attack(a, t, event_hit, dealt, max(0, hp_before - t.hp))
        self._check_end()
        return value

    def destroy(self, actor_uid, target_uid, value, source, notes=None, rate=None):
        """毁灭伤害：仅[强化受伤降低]扩展自身受伤降低比例，先扣灵盾再扣生命。

        2026-11-20 L4 42 场真机实证定案（证据见 `docs/research/机制手册/L4-毁灭伤害.md` §3/§6、
        判读报告 `docs/research/2026-11-20-L4-42场真机判读与L4收官.md`，回归锁 `tests/sim/test_l4_closure.py`）：

        - **敌方施加的毁灭伤害吃受击方最终减伤（A）**：积木 `最终减伤`／规则 `final_down`，与直接伤害同一
          数据来源，按「整段 − floor(整段 × 减伤率)」结算。L4-01a/b：`44537652908`/`44537685579` 的
          207210 打带 18% 神圣守护的 7573，逐场 `tn.ab_hps = -1_-820000_1`（820,000 =
          1,000,000 − floor(1,000,000 × 0.18)）；`44537715135`/`44537739971` 打白板严格 `-1,000,000`。
          E1（2026-10-21）2,158,038 → 1,769,592 是同口径的早期证据。
        - **自身造成的自伤毁灭（`actor_uid == target_uid`）不吃自身最终减伤（A）**：L4-01c/d 里 6195 超杀
          206195 令自身承受 30 万定值毁灭，在自身带 10%/18% 最终减伤的 4/4 场（`44537769698`/
          `44537793229`/`44537821624`/`44537846592`，白板打它分别掉盾 4,663 = 5,181 − floor(5,181×0.10)
          与 5,181，确证减伤确实存在）全部 16/16 段 `ab_shps = -1_-300000_*`，未打 0.90/0.82 折。
        - **顺序先[强化受伤降低]、后最终减伤（A）**：L4-04a/b 无减伤基线 2,259,526 先按 60% 强化受伤降低 →
          903,810，再 18% 最终减伤 → 903,810 − floor(903,810×0.18) = **741,125**（交换顺序是 741,124，
          差 1 点），4 场 12/12 击逐位相等。

        元魂觉醒减伤、[受伤降低]（[强化受伤降低]之外）等其他乘区仍不作用于毁灭伤害；百分比毁灭与定值
        毁灭都经过这里，因此两者一致。

        rate：按倍率结算时（destroy_rate）透传的技能倍率，只给「受到毁灭伤害」事件读取——官方
        「累计受到2000%倍率的…毁灭伤害」按**技能文案倍率**折算（rate × 100），不是按实际伤害除以
        受击方双攻；定值毁灭没有倍率，传 None。默认 None 与旧调用完全等价（2026-12-04 H3b 闭环）。
        """
        a, t = self.units[actor_uid], self.units[target_uid]
        if not t.alive:
            return None
        notes = list(notes or [])
        reduction = enhanced_destroy_reduction(self.statuses.all(target_uid))
        if reduction:
            value = math.floor(value * (1 - reduction))
            notes.append("强化受伤降低：毁灭伤害降低%g%%" % (reduction * 100))
        final_values = [amount for amount, _source in t.final_down] if self.rules["final_down"] == "mul" else []
        # 自伤毁灭（来源与受击是同一个单位）跳过自身最终减伤：2026-11-20 L4-01c/d A 级实证，
        # 6195 自伤 30 万在自身 10%/18% 最终减伤下仍逐段 -300,000（见 docstring）。
        if final_values and actor_uid != target_uid:
            final_factor = 1.0
            for amount in final_values:
                final_factor *= 1 - amount
            final_reduction = round(1 - final_factor, 9)
            value = value - math.floor(value * final_reduction)
            notes.append("最终减伤 %g%%" % (final_reduction * 100))
        self._apply_damage(a, t, value, source, {"predicted": value, "critical": False, "block": False,
                                                 "injected": False, "kind": None, "notes": notes,
                                                 "damage_type": "毁灭"})
        # 2026-12-03（A-2）：毁灭伤害**不触发**「受击后」事件（`destroy` 与直伤是两条结算路径，
        # 见本函数 docstring），但官方 307616 碧穹王誓要求「合计受到 2000% 倍率的**攻击伤害与
        # 毁灭伤害**」。这里给受击方记一条「本次毁灭的倍率百分数」累计，插件用
        # `value_from_destroy` 积木读取——**只影响显式声明要它的插件**，其余 50 个注册了
        # 「受击后」的插件行为一字不变（它们走的是 `fire("受击后")`，这里的记录不会触发任何钩子）。
        self._note_destroy_points(t, value)
        # 2026-12-04（H3b 闭环）：毁灭伤害的**独立即时事件**。这里仍然**不发**「受击后」——红线：
        # destroy 与直伤是两条结算路径，50 个注册了「受击后」的插件与 value_from_destroy 行为必须
        # 一字不变。本时机只服务显式声明「受到毁灭伤害」的插件（[龙盾鎏辉] 用它按倍率即时累计，
        # 不再把变身拖到下一次受击）。上下文：actor = 施加者、target = 受击方、
        # event_damage = 实际结算伤害、event_hit.multiplier = 技能倍率（定值毁灭为 None）。
        self.fire("受到毁灭伤害", actor=a, target=t, event_damage=value,
                  event_hit={"multiplier": rate, "damage_type": "毁灭"})
        self._check_end()
        return None

    def _note_destroy_points(self, target, value):
        """记录一次毁灭伤害的「等效倍率百分数」，供 `value_from_destroy` 积木读取。

        口径：官方把毁灭伤害与攻击伤害并列成「倍率的攻击伤害与毁灭伤害」累计，所以这里
        把**实际结算后的伤害值**按受击方的双攻最大值折算成百分数——与实际承受伤害同源，
        避免用「技能文案的倍率」在减伤/护盾之后对不上。

        只在 `self.destroy_points` 里累积，不写日志、不发事件、不改变任何判定。
        """
        def stat_of(unit, key):
            return unit.panel.get(key) if unit.panel else None

        attack = max(stat_of(target, "超物攻") or 0, stat_of(target, "超魔攻") or 0)
        if attack <= 0:
            pct = 0.0
        else:
            pct = float(value) / float(attack) * 100.0
        row = self.destroy_points.setdefault(target.uid, {"total_pct": 0.0, "hits": 0})
        row["total_pct"] += pct
        row["hits"] += 1
        row["last_pct"] = pct

    def destroy_rate(self, actor_uid, target_uid, rate, source, of="双攻"):
        """按双攻（或双防）最大值倍率造成毁灭伤害，并沿用直接攻击的破击加伤。"""
        actor = self.units[actor_uid]
        attack = ((actor.stat("超物攻"), actor.stat("超魔攻")) if of == "双攻"
                  else (actor.stat("超物防"), actor.stat("超魔防")))
        if attack[0] is None or attack[1] is None:
            self.unsupported("毁灭伤害缺少攻击者双攻面板，无法计算", source)
            return None
        break_extra = self._break_extra(actor, rate)
        value = math.floor(math.floor(rate * max(attack)) + break_extra)
        break_note = "%g" % break_extra
        notes = ["毁灭伤害 %s × %s最大值 + 破击加伤 %s" % (rate, of, break_note)]
        # [全伤提升]同样加到毁灭伤害：倍率百分数 × 数值（精灵试用 trial-21：冥皇 200% 毁灭在
        # [全伤提升·3000]下正好多 600000）；定值毁灭没有倍率，是否加全伤未验证
        whole = self.statuses.get_all(actor_uid, "全伤提升")
        if whole:
            whole_up = round(rate * 100, 6) * sum((s.params.get("value") or 0) * s.stacks for s in whole)
            value = math.floor(value + whole_up)
            notes.append("全伤提升 %g" % whole_up)
        self.destroy(actor_uid, target_uid, value, source, notes=notes, rate=rate)
        return value

    def destroy_by_race(self, race_ids, target_uid, *, rate=None, value=None,
                        multiplier=None, min_value=None, source="词条", faction="敌阵"):
        """按指定本体的单位结算毁灭伤害（[惊霆雷涌]、[幻奏迷心·咒]这类「敌阵灵初X」写法）。

        来源单位取「持有者阵营里该本体的存活单位」，没有时退到任意该本体单位；都没有时记一条未支持。
        rate_of_hit / min_rate_of_hit 用不上时传 multiplier 与 min_value（两者相乘取大再与定值取大）。

        `faction` 是**相对 target_uid 的阵营**：`"敌阵"` 取与目标不同队的一方、`"己阵"` 取与目标同队
        的一方（2026-11-20 U30 修复；原实现写死 `team = 0 if faction == "己阵" else 1` 并选 `team != team`
        的候选，左右阵一换即反转）。找不到时仍退回 `candidates[0]`。
        """
        wanted = set(race_ids)
        target_team = self.units[target_uid].team if target_uid in self.units else 1
        candidates = [unit for unit in sorted(self.units.values(), key=lambda u: (u.slot, u.uid))
                      if _race_ids(unit) & wanted and unit.alive]
        if faction == "敌阵":
            actor = next((unit for unit in candidates if unit.team != target_team), None)
        else:
            actor = next((unit for unit in candidates if unit.team == target_team), None)
        actor = actor or (candidates[0] if candidates else None)
        if actor is None:
            self.unsupported("找不到本体 %s 的存活单位，无法结算毁灭伤害"
                             % "、".join(str(r) for r in sorted(wanted)), source)
            return None
        if rate is not None:
            return self.destroy_rate(actor.uid, target_uid, rate, source)
        amount = value or 0
        if multiplier is not None and min_value:
            amount = max(amount, multiplier * min_value)
        return self.destroy(actor.uid, target_uid, math.floor(amount), source)

    def _fire_after_attack(self, actor, target, event_hit, damage, hp_loss=0):
        """每段攻击结算之后发「攻击后」，被[免疫]吃掉时再发「免疫触发后」（规格 §3.5 W2/W3）。

        两个时机都不改任何既有数值，只给插件用；上下文与「受击后」一致，另带
        event_effective_target_count（本次出手里未被免疫/闪避/格挡的目标数，供 [时渊之力] 使用）。
        """
        if not event_hit.get("dodged"):
            if not (event_hit.get("immune") or event_hit.get("block")):
                self._effective_targets.add(target.uid)
        self.fire("攻击后", actor=actor, target=target, event_hit=event_hit, event_damage=damage,
                  event_hp_loss=hp_loss)
        if event_hit.get("immune"):
            self.fire("免疫触发后", actor=actor, target=target, event_hit=event_hit, event_damage=damage,
                      event_hp_loss=hp_loss)

    # 「非直接伤害」归零（R2-A2，灵初被动第 3 条「受到的非直接伤害降为0」）：
    # 官方口径把「非直接伤害」定义在客户端 `BufferConsts.BUFF_HARM_SOURCE`（`bhs` 来源名族：
    # 爆炸/烧伤/冻伤/电伤/中毒/溅射/…/反弹…）；引擎目前只有 `splash` 一个通道属于这一族，
    # 因此**只在该通道**归零，不写进 `_apply_damage`（那里同时服务直接伤害与毁灭伤害）。
    # **毁灭伤害明确不属于该族**（A 级真机证据：e1-a 43956707098 #5/#11/#17 与 e1-b 43956707341
    # #5，茜茜 7156 的 207156 打带[灵初被动]的 7573 照常掉血，比值 0.82 = 神圣守护 18%；
    # 见 docs/research/机制手册/L1-灵初被动.md §7.4 与 plugins/entries/灵初被动.json 的 note）。
    # F1–F4 门禁实测：只改 splash 不改变任何一场（95 场里 splash 通道 0 次命中），
    # 若把归零写进 destroy/_apply_damage 会立刻让 463 段毁灭伤害退步，故不做。
    NON_DIRECT_DAMAGE_TYPES = ("溅射",)

    def _lingchu_nullifies(self, t, damage_type, source=None):
        """目标带[灵初被动]且该通道属于「非直接伤害」族时返回 True（本次伤害降为 0）。"""
        if damage_type not in self.NON_DIRECT_DAMAGE_TYPES:
            return False
        if t is None or not self.statuses.has(t.uid, "灵初被动"):
            return False
        return True

    def splash(self, actor_uid, target_uid, rate=None, value=None, source="溅射"):
        """溅射伤害（规格 §3.1 E6）：不吃格挡与暴击的单段结算，只走最终减伤与灵盾。

        「下1次攻击后，令目标身后1位精灵受到[溅射伤害·50%]」（英雄技 307690 的[果宝七星剑]）：
        伤害 = rate × 攻击方双攻最大值（或显式 value）；【推定】沿用「毁灭伤害」的减伤口径（先灵盾后生命），
        不参与格挡/暴击判定（原文只说「受到溅射伤害」）。

        **灵初被动（R2-A2）**：溅射属于官方「非直接伤害」族（客户端 `BufferConsts.BUFF_HARM_SOURCE`
        的「溅射」来源名），所以目标带[灵初被动]时本次伤害**降为 0**（不扣盾、不扣血、不触发死亡），
        但照常返回 0 并结束本次结算；毁灭伤害**不在**该族，本函数之外的 `destroy` 不受影响。
        """
        if target_uid not in self.units or not self.units[target_uid].alive:
            return None
        actor, target = self.units[actor_uid], self.units[target_uid]
        if value is None:
            attack = max(actor.stat("超物攻") or 0, actor.stat("超魔攻") or 0)
            value = math.floor(rate * attack)
        amount = math.floor(value)
        if self._lingchu_nullifies(target, "溅射", source):
            # 归零也照常发一条伤害事件（value=0），这样重放/记录侧能看到「这一次被归零」，
            # 而不是凭空少了一条段。
            self._apply_damage(actor, target, 0, source,
                               {"predicted": 0, "critical": False, "block": False, "injected": False,
                                "kind": None, "notes": ["灵初被动：非直接伤害降为 0"],
                                "damage_type": "溅射"})
            self._check_end()
            return 0
        self._apply_damage(actor, target, amount, source,
                           {"predicted": amount, "critical": False, "block": False, "injected": False,
                            "kind": None, "notes": ["溅射伤害 %s" % amount],
                            "damage_type": "溅射"})
        self._check_end()
        return amount

    def _revive_base(self, status, holder_uid):
        """[死亡复生]的恢复基数：显式 base_hp > 给予者面板生命 > 持有者面板生命。

        E 系列（2026-10-21）已验证：状态是**其他单位**给的、且没有显式 base_hp 时，按给予者的面板生命
        计算（e4：阿瑞斯 7397 给龙君焰 7602 的[死亡复生·50%] 复活 1,937,511 = 0.5 × 3,875,022 = 0.5 ×
        7397 面板）；自己给自己的仍按持有者面板（e3：解神 7546 自给，0.5P/1.0P 依次复活）。给予者已
        阵亡时也取它的面板（单位表保留阵亡单位）。给予者从 add_status 记下的 Status.giver 取。
        """
        explicit = status.params.get("base_hp")
        if explicit:
            return explicit
        giver = getattr(status, "giver", None)
        if giver is not None and giver != holder_uid and giver in self.units:
            base = self.known_base_hp(giver)
            if base is not None:
                return base
        return self.base_hp(holder_uid)

    def _pick_revive(self, uid):
        """多份[死亡复生]时本次死亡取哪一份，由规则 revive_pick 决定（默认 earliest）。

        earliest：最先获得的一份；highest：hp_rate × base_hp 最大的一份（同值仍取先获得的）。
        只取一份、其余份保留到后续死亡；单份时与旧的「只存一份」行为完全一致。
        """
        statuses = self.statuses.get_all(uid, "死亡复生")
        if not statuses:
            return None
        if self.rules.get("revive_pick") != "highest":
            return statuses[0]

        def amount(status):
            return self._revive_base(status, uid) * status.params.get("hp_rate", 0)

        return max(statuses, key=amount)

    def _apply_damage(self, a, t, dealt, source, info):
        """扣灵盾、扣生命并立即结算死亡（死亡复生在这里生效），嵌套反击不会留下 hp=0 却存活。"""
        if (t.alive and dealt >= t.hp + t.shield and self.statuses.has(t.uid, "虚构灵力")
                and not self._snapshot_hold(t.uid, "灵盾", "虚构灵力")):
            # [虚构灵力]：受到致命伤害前获得 200 万点灵盾值（奈非利塔 7403；每次致命都触发，次数待验证）
            self.add_shield(t.uid, 2000000, "虚构灵力")
        absorbed = min(t.shield, dealt)
        if absorbed:
            self.lose_shield(t.uid, absorbed, source)
        if absorbed and t.shield <= 0:
            # 「自身灵盾值归0时移除」的状态（状态参数 until_shield_zero；奈非利塔 7403 的[集中·全体]）
            for status in list(self.statuses.all(t.uid)):
                if (status.params or {}).get("until_shield_zero"):
                    self.remove_status(t.uid, status.name, "灵盾归零")
        t.hp = max(0, t.hp - (dealt - absorbed))
        if t.hp > 0 and t.max_hp > 0:
            # 「自身生命值低于生命值上限的X%时移除」的状态（参数 until_hp_below_rate；克隆体的[集中·全体]）
            for status in list(self.statuses.all(t.uid)):
                rate = (status.params or {}).get("until_hp_below_rate")
                if rate is not None and t.hp < t.max_hp * rate:
                    self.remove_status_instance(t.uid, status, "生命值低于阈值")
        damage_event = self._emit(dict(info, instant_roll=info.get("instant_roll"), type="伤害",
                        actor=a.uid, target=t.uid, source=source, value=dealt,
                        shield_damage=absorbed, hp_damage=dealt - absorbed, hp_after=t.hp))
        if dealt > 0 and t.alive and self.statuses.has(t.uid, "元素火种"):
            self.add_counter(t.uid, "元素火种受伤", 1, "元素火种")
            if self.counter(t.uid, "元素火种受伤") >= 3:
                self.unit_counters[(t.uid, "元素火种受伤")] = 0
                self.consume_status(t.uid, "元素火种", "元素火种")
                self.heal(t.uid, math.floor(self.base_hp(t.uid)), "元素火种")
        if t.hp > 0 or not t.alive:
            return damage_event
        revive = self._pick_revive(t.uid)
        if revive is not None:                   # 死亡复生：不出队、不触发击杀与首次死亡（待验证）
            base = self._revive_base(revive, t.uid)
            t.hp = min(t.max_hp, math.floor(base * revive.params.get("hp_rate", 0)))
            # 只消耗被选中的这一份，其余份保留给后续死亡（多份复生的参数各不相同）
            self.statuses.consume_instance(t.uid, revive)
            # 复生份消耗事件（Q4，2026-11-08 第十六轮）：只加日志，不改复生数值。状态簿里被消耗的
            # 那一份没有「状态结束」事件，重放/模拟侧只能按获得顺序推算「还剩几份」；这里补一条
            # `remaining` = 消耗后剩余的[死亡复生]份数，让日志本身就能复原。
            self._emit({"type": "复生份消耗", "unit": t.uid, "source": revive.source,
                        "hp_rate": revive.params.get("hp_rate", 0),
                        "remaining": len(self.statuses.get_all(t.uid, "死亡复生"))})
            if t.hp > 0:
                self._emit({"type": "复生", "unit": t.uid, "hp": t.hp, "source": revive.source})
                return damage_event
        crit_rate = (t.panel.get("暴击率") or 0) + t.mod("暴击率")
        luck_revives = self.unit_counters[(t.uid, "气运纵横复活")]
        if (self.statuses.has(t.uid, "气运纵横") and crit_rate >= 0.3 and luck_revives < 3):
            self.add_bonus(t.uid, "暴击率", -0.3, "flat", "气运纵横")
            base = self.known_base_hp(t.uid)
            if base is None:
                base = self.base_hp(t.uid)
            t.hp = min(t.max_hp, math.floor(base * 0.45))
            self.add_counter(t.uid, "气运纵横复活", 1, "气运纵横", cap=3)
            if t.hp > 0:
                self._emit({"type": "复生", "unit": t.uid, "hp": t.hp, "source": "气运纵横"})
                return damage_event
        t.alive = False
        self.deaths_this_action.add(t.uid)
        for status in list(self.statuses.all(t.uid)):
            # 「（下1次死亡后解除）」的状态（[断业标记] 7257）：死亡即移除，之后复活也不再有
            # [连携储备]、[隐身]：持有者死亡时清除（阶段 0：128 场战报 5/5、12/12）
            if ((status.params or {}).get("remove_on_death")
                    or status.name in self.era.death_cleared_statuses):
                self.remove_status_instance(t.uid, status, "死亡解除")
        self.queue.remove(t.uid)
        self._emit({"type": "死亡", "unit": t.uid, "by": a.uid})
        self.fire("击杀", actor=a, target=t)
        if not t.died_once:
            t.died_once = True
            self.fire("首次死亡", actor=a, target=t)
        # 「己阵精灵死亡后」：每次死亡都发（区别于只在第一次发的「首次死亡」）。
        # event_team = 死亡方阵营，target = 死者（正义 7684 的[正义天平]按它结算三档）
        self.fire("己阵精灵死亡后", actor=a, target=t, event_team=t.team)
        self._emit_era("on_unit_death", t.uid, a.uid)
        return damage_event

    def base_hp(self, uid):
        """基础生命值上限：面板生命（技能文字的「基础生命值上限」），其次手填的 base_hp，都没有时用开战生命上限。

        开战生命上限含关卡与天命加成，会偏大（刷关样本中约 4.5 倍）；通用积木改用 known_base_hp，
        这里的回退只为保持专属处理器的旧行为。
        """
        return self.known_base_hp(uid) or self.units[uid].max_hp

    def opening_hp_bonus(self, team):
        """**某一方阵营**的「开战固定生命加成」定值之和，不属于基础生命值上限。

        官方英雄技（307605「王血不朽」/ 307616「碧穹王誓」）原文：「属性效果：**己阵**精灵获得超物攻、
        超魔攻、超物防、超魔防、**生命值提升50000点**，伤害提升25%，受伤降低20%」（官方技能表
        src["skills"]；另见 docs/research/2026-11-04-英雄技生命加成-白板核对修复.md）。所以这里只算
        **这一方自己的**英雄技，绝不能把敌阵英雄技加进来。

        超级英雄技（7580/7588 的 `almighty["hero"]`）原文同样写「**基础效果：己阵精灵增加生命50000点**」，
        与英雄技是两个独立来源、各算一次；运行时由 `carry_runtime.after_opening` 把这笔定值加进生命上限
        （`_hero_hp(engine, team)`，见 carry_runtime.py 与 sources.py 的 `hero_hp + super_hp` 口径）。
        因此某个单位的基础生命值上限 = 战报开战上限 − 己阵英雄技定值 − 己阵超级英雄技定值。

        真机证据（11-25-13-22，PVP）：两队各有「英雄技 307605/307616（各 50,000）+ 7588 超级英雄技
        （50,000）」⇒ 每队 +100,000：队 0 五个有背包面板的单位（0:2181/2138/2207/2134/2176）逐个
        max_hp − 面板生命 = 100,000；队 1 的 1:2255 由两条独立算式印证同一基数
        3,493,870 − 100,000 = 3,393,870：灵盾 2,206,015 = 65% × 3,393,870、1,018,161 = 30% × 3,393,870；
        7588 龙化「恢复自身 100% 基础生命」复活 2,913,044 = 3,013,044 − 100,000。
        交叉证据（同构成）：f21-e13 / f21-e14-e15 / new-10-13-jlsy-1 都是「英雄技 50,000 + 7580 超级英雄技
        50,000」⇒ 双方单位都正好 +100,000；而 new-10-05-nmn-vs-sbn 两队的 14 只单位 `almighty` 全为空
        （无 7580/7588）⇒ 真实增量只有 +50,000 —— 正好反证「两类加成各算一次、且只算己阵」。
        本值只用于「单位没有面板时反推基础生命」，单位 base_hp 显式值与面板生命优先。
        """
        key = team if isinstance(team, int) and not isinstance(team, bool) else team
        if self._opening_hp_bonus is None:
            self._opening_hp_bonus = {}
        if key in self._opening_hp_bonus:
            return self._opening_hp_bonus[key]
        hero = (self.input.get("heroes") or {}).get(str(team)) or {}
        try:
            total = max(0, int(hero.get("hp") or 0))
        except (TypeError, ValueError):
            total = 0
        # 超级英雄技（7580/7588 的 almighty["hero"]）：与英雄技是两个独立来源，只算这一方自己的。
        # 延迟导入避免 engine ↔ carry_runtime 的循环（carry_runtime 只在运行时读 engine 实例）。
        if self.era.enable_lingchu_carry:
            from . import carry_runtime
            total += max(0, int(carry_runtime._hero_hp(self, team) or 0))
        self._opening_hp_bonus[key] = total
        return total

    def known_base_hp(self, uid):
        """基础生命值上限：面板生命 > 手填 base_hp > 「开战上限 − 开战固定生命加成」反推；都没有时 None。

        第三种只对**没有面板**的单位生效（敌方、天觉召唤兽等），用的是战报开战快照里的 max_hp
        （initial.computed 的计算预览不是战报值，不参与反推）。口径见 opening_hp_bonus 的注释。
        """
        u = self.units[uid]
        base = u.panel.get("生命") or u.spec.get("base_hp") or None
        if base:
            return base
        if uid in self._derived_base_hp:
            return self._derived_base_hp[uid]
        initial = u.spec.get("initial") or {}
        snapshot = initial.get("max_hp") if initial and not initial.get("computed") else None
        bonus = self.opening_hp_bonus(u.team)
        if snapshot and bonus and snapshot > bonus:
            self._derived_base_hp[uid] = snapshot - bonus
            return self._derived_base_hp[uid]
        return None

    def _snapshot_hold(self, uid, what, source):
        """开战钩子期间，带战报开战快照的单位不再叠加生命、灵盾、气势（快照已包含）。"""
        initial = self.units[uid].spec["initial"]
        if self._in_start and initial is not None and not initial.get("computed"):
            self._emit({"type": "效果", "effect": what, "unit": uid, "source": source,
                        "note": "开战快照已包含，不重复叠加"})
            return True
        return False

    def add_status(self, uid, status, source):
        if status.name == TRANSFORM_STATUS and uid not in self._transform_origin_race:
            # [变身契约] 开始时记下**变身前的种族**：出手结束要还原的就是它。不能等到出手开始再读
            # 当前种族——重放侧的身份安全同步可能已经把种族补成契约精灵了（11-25-13-22 的 1:2200
            # 7629→6877，战报记录 16/17 的 transform 一对）。
            self._transform_origin_race[uid] = self.units[uid].spec.get("race_id")
        if status.name.startswith("集中"):
            team = self.units[uid].team
            for ally in self.units.values():
                if ally.team != team or ally.uid == uid:
                    continue
                for name in self.statuses.names(ally.uid):
                    if name.startswith("集中"):
                        self.remove_status(ally.uid, name, source)
        giver = self._giver()
        status.giver = giver
        outcome, by = self.statuses.add(uid, status)
        # L3-1：日志带上发放那一刻的持续时间（副本）。合并同类状态时 StatusBook.add 会把合并后的
        # 剩余次数回写到传入的这份状态上，所以这里取到的就是获得者实际拥有的值；之后递减不影响日志。
        duration = copy.deepcopy(status.duration) if status.duration is not None else None
        self._emit({"type": "状态", "unit": uid, "name": status.name, "outcome": outcome, "by": by,
                    "source": source, "duration": duration})
        for s in self.statuses.get_all(uid, status.name):
            if not hasattr(s, "giver") or s.giver is None:
                s.giver = giver
        if outcome != "immune":
            # 记录「持有过」该状态的单位（用于「己阵所有带有[X]的精灵都死亡」）
            self.status_holders[self.units[uid].team].setdefault(status.name, set()).add(uid)
        if status.shared_key is not None and outcome != "immune":
            self.add_shared_status_holder(status.shared_key, uid)
        entry_id = "词条:" + status.name
        entry = self.plugin_registry.get(entry_id)
        if entry is None and status.name.endswith("·计时"):
            # 「<名>·计时」是独立计时实例：按前缀找它对应的词条插件（影月幽华 6989）并动态绑定到获得者
            entry_id = "词条:" + status.name[:-len("·计时")]
            entry = self.plugin_registry.get(entry_id)
        if outcome != "immune" and entry is not None and entry.get("activate_on_gain") and not any(
                plugin["id"] == entry_id and owner_uid == uid
                for plugin, _team, owner_uid, _params in self.bindings):
            given = {key: status.params.get(key, value) for key, value in entry.get("params", {}).items()}
            # 「效果来源」（caster）在发放时才确定：状态由某个单位的插件/子句发放时，发放者就是来源
            # （[圣庭之种]：令…获得[圣庭之种]的那只精灵）。装配期静态绑定没有发放者，见 _bind_spec。
            if "caster" in given and given["caster"] is None and status.giver is not None:
                given["caster"] = status.giver
            # 有些旧词条需要由另一个事件提供必需参数（如免疫剩余次数）；
            # 参数未齐时不要在获得状态阶段提前绑定。
            if all(value is not None for value in given.values()):
                self.bindings.append((entry, self.units[uid].team, uid,
                                      self._params(entry, given, "动态状态 %s" % status.name)))
        if status.name == "元素共鸣" and outcome != "immune":
            self._activate_status_entry(uid, status.name)
        if outcome != "immune" and status.params.get("morph_element") is not None:
            # 临时变身附带属性切换（如 7712/7704 变身无极神虾 4856 切为神无极 ca=27，v27-r2-b #011/#018 实证）：
            # 记下变身前属性，待该状态移除且当前属性仍为变身属性时自动还原（不覆盖中途第三方改属性）。
            morph_el = str(status.params["morph_element"])
            current_el = self.units[uid].element
            for s in self.statuses.get_all(uid, status.name):
                if s.params.get("morph_element") == status.params["morph_element"] and "origin_element" not in s.params:
                    s.params["origin_element"] = current_el
            if current_el != morph_el:
                self.change_element(uid, morph_el, source)
        if outcome != "immune" and is_no_action_status(status):
            # 事件带本次获得的状态名：「获得[灵力枷锁]后」按原文只能由[灵力枷锁]触发，
            # 不能放宽成任何无法行动状态（第 2 批 D）。通灵收魂规则「敌方无法行动」仍按不带条件的时机。
            self.fire("获得无法行动", target=self.units[uid], event_team=self.units[uid].team,
                      event_status=status.name)
        if outcome != "immune":
            self.fire("获得状态后", target=self.units[uid], event_team=self.units[uid].team,
                      event_status=status.name)
        return outcome

    def refire_status_gain(self, uid, name):
        """重新发出状态获得事件；用于再次获得效果，不要求状态被移除或重新添加。"""
        unit = self.units[uid]
        self._emit({"type": "状态获得效果重触发", "unit": uid, "name": name})
        self.fire("获得状态后", target=unit, event_team=unit.team, event_status=name)

    def _activate_status_entry(self, uid, name):
        """动态获得词条状态时，按词条插件定义挂上它的战斗效果。"""
        plugin = self.plugin_registry.get("词条:" + name)
        if plugin is None:
            return
        unit = self.units[uid]
        ctx = {"actor": unit, "target": None, "owner": unit, "team": unit.team,
               "event_team": unit.team, "params": {}, "round": self.round,
               "kind": None, "timing": "开战", "skill_id": None,
               "statuses": self.statuses, "units": self.units, "unit_counters": self.unit_counters,
               "scene": self.input["scene"], "engine": self}
        for trigger in plugin["triggers"]:
            if trigger["when"] != "开战" or not matches(trigger["if"], ctx):
                continue
            targets = select(trigger["target"], trigger["filter"], ctx, self.units)
            with self._giver_scope(uid):
                for effect in trigger["do"]:
                    apply_effect(self, effect, targets, ctx, "词条:" + name)

    def _consume_shared_pool(self, uid, name, key, source, n=1):
        """按「全阵共享触发次数」的池扣次（「消耗状态」积木的共享分支）。

        2026-11-24 M4-5 G2：英雄技 306840 [时渊之力]「持续3次出手，全阵共享触发次数」——
        额度属于整个阵营，任一位持有者出手消耗 1 次；池归零时把该池发放的所有持有者的状态一起移除
        （全阵的[时渊之力]同时消失，见 _remove_shared_pool）。池已被移除（持有者全部阵亡等）时
        只清掉这一份状态，不凭空造额度。
        """
        pool = self.shared_status_pools.get(key)
        if pool is None:
            if self.statuses.remove_shared(uid, key):
                self._emit({"type": "状态结束", "unit": uid, "name": name, "source": source})
            return
        pool["remaining"] -= n
        if pool["remaining"] <= 0:
            self._remove_shared_pool(key)

    def consume_status(self, uid, name, source, n=1):
        """消耗 1 次（n 份）状态；没有「可触发次数」的状态按「整份消耗一次」处理。

        2026-11-17 ENG-3：`StatusBook.consume` 对 `charges is None` 静默返回 False，会让储备类
        一次性状态永远不消失、每次出手重复转换（探针：无 charges 的[连携储备]两个大回合排 8 条连携）。
        可达性（2026-11-17 二轮修复订正）：`[瞬杀]` 是现行语料里**唯一**可达的 charges=None 消耗点——
        语句「获得[瞬杀]（持续1次攻击）」只写 duration=出手/1、没有 charges（clauses 只为「N次」写法补），
        所以本兜底把它的移除时点从「出手末到期」提前到「首击」，`状态结束` 的诊断字段从 reason=到期 变成
        source=技能号。实测：固定 95 场 11 处、regen 95 场 11 处（各 5 场），全部单段单目标、固伤加成各只
        应用 1 次 ⇒ 语料内机制无变化；把这一族恢复旧行为的对照门禁仍是 19 模块 52858/56416。
        **待裁定**：一次攻击多段/多目标时 `[瞬杀]` 是否只加成首击（无样本）。
        调用点全清单见模块级 CONSUMED_STATUS_NAMES；n > 1 时不猜语义，保持原样（静默不消耗）。
        """
        status = self.statuses.get(uid, name)
        if status is not None and status.shared_key is not None:
            pool = self.shared_status_pools.get(status.shared_key)
            if pool is not None and pool.get("unit") is not None:
                # 全阵共享触发次数（池显式声明了扣次单位，本轮只有[时渊之力]）：扣池、不扣每位持有者的
                # charges。未声明扣次单位的旧共享池（[莲座祝福]、[闪避率提升]等）保持原口径不变。
                # 2026-11-24 M4-5 G2。
                self._consume_shared_pool(uid, name, status.shared_key, source, n)
                return
        if self.statuses.consume(uid, name, n):
            self._emit({"type": "状态结束", "unit": uid, "name": name, "source": source})
            return
        status = self.statuses.get(uid, name)
        if status is None or status.charges is not None or n > 1:
            return
        self.remove_status(uid, name, source)

    def reduce_status_stacks(self, uid, name, n, source):
        """按层数递减状态（没有「可触发次数」的计数状态用它）；层数减到 0 时整份移除。"""
        status = self.statuses.get(uid, name)
        if status is None:
            return False
        status.stacks -= n
        if status.stacks <= 0:
            self.remove_status_source(uid, name, status.source, source)
        else:
            self._emit({"type": "效果", "effect": "减层", "unit": uid, "name": name,
                        "stacks": status.stacks, "source": source})
        return True

    def _restore_morph_element(self, uid, removed, source):
        """带 morph_element 的临时变身状态移除时还原原属性（当前属性已被第三方改写时不覆盖）。"""
        unit = self.units.get(uid)
        if unit is None:
            return
        for status in removed:
            morph_el = status.params.get("morph_element")
            origin_el = status.params.get("origin_element")
            if morph_el is None or origin_el is None:
                continue
            if unit.element == str(morph_el) and str(origin_el) != str(morph_el):
                self.change_element(uid, str(origin_el), "%s解除" % source)

    def remove_status(self, uid, name, source):
        existing = list(self.statuses.get_all(uid, name))
        shared_keys = {status.shared_key for status in existing
                       if status.shared_key is not None}
        if self.statuses.remove(uid, name) is not None:
            self._emit({"type": "状态结束", "unit": uid, "name": name, "source": source})
            for key in shared_keys:
                self._forget_shared_status_holder(key, uid)
            self._restore_morph_element(uid, existing, source)

    def remove_status_source(self, uid, name, status_source, source=None):
        existing = [status for status in self.statuses.get_all(uid, name)
                    if status.source == status_source]
        shared_keys = {status.shared_key for status in existing
                       if status.shared_key is not None}
        if self.statuses.remove_source(uid, name, status_source) is not None:
            actual_source = status_source if source is None else source
            self._emit({"type": "状态结束", "unit": uid, "name": name,
                        "source": actual_source})
            for key in shared_keys:
                self._forget_shared_status_holder(key, uid)
            self._restore_morph_element(uid, existing, actual_source)

    def remove_status_instance(self, uid, status, source):
        """只移除一个指定状态实例，供各自计时的独立效果使用。"""
        statuses = self.statuses._by_unit.get(uid, [])
        if status not in statuses:
            return False
        statuses.remove(status)
        self._emit({"type": "状态结束", "unit": uid, "name": status.name, "source": source})
        if status.shared_key is not None:
            self._forget_shared_status_holder(status.shared_key, uid)
        self._restore_morph_element(uid, (status,), source)
        return True

    def status_source(self, uid, name, source):
        return self.statuses.get_source(uid, name, source)

    def has_status(self, uid, name):
        """判断单位是否持有指定状态。"""
        return self.statuses.has(uid, name)

    def counter(self, uid, name):
        return self.unit_counters[(uid, name)]

    def team_action_count(self, team):
        """一个阵营整场累计的出手次数（含额外出手，从开战算）。"""
        return sum(value for (uid, name), value in self.unit_counters.items()
                   if name == "本场出手次数" and uid in self.units and self.units[uid].team == team)

    def team_psychic_count(self, team):
        """一个阵营整场累计的通灵次数（各通灵师的「通灵次数」计数相加；不是消耗的魂数）。"""
        return sum(value for (uid, name), value in self.unit_counters.items()
                   if name == "通灵次数" and uid in self.units and self.units[uid].team == team)

    def add_counter(self, uid, name, delta, source, cap=None):
        before = self.unit_counters[(uid, name)]
        value = max(0, before + delta)
        if cap is not None:
            value = min(value, cap)
        self.unit_counters[(uid, name)] = value
        self._emit({"type": "计数", "unit": uid, "name": name, "before": before, "after": value, "source": source})

    def add_shield(self, uid, value, source):
        u = self.units[uid]
        if not u.alive or value <= 0 or self._snapshot_hold(uid, "灵盾", source):
            return
        u.shield += value
        self._emit({"type": "灵盾", "unit": uid, "value": value, "after": u.shield, "source": source})

    def lose_shield(self, uid, value, source):
        """减少灵盾值并触发「灵盾减少」时机（[钥启神光]按累计减少量结算）。

        「累计减少灵盾值」由[钥启神光]的词条插件在持有该状态时累加（原词条写明「没有次数时不累计」），
        引擎只负责发事件，不在这里重复计数（待验证）。
        """
        u = self.units[uid]
        amount = min(max(0, value), max(0, u.shield))
        if amount <= 0:
            return 0
        u.shield -= amount
        # 用单独的「灵盾减少」事件：重放的灵盾对账只收集「灵盾」事件的获得值，不能被扣减事件污染
        self._emit({"type": "灵盾减少", "unit": uid, "amount": amount, "after": u.shield, "source": source})
        self.fire("灵盾减少", target=u, event_shield_loss=amount)
        return amount

    def add_skill_multiplier(self, uid, kind, value, source):
        """「超杀的攻击伤害倍率永久提升N%」（炎龙侠 7004 天命）：按技能类别累加每段倍率的永久加值。"""
        self.add_counter(uid, "技能倍率提升·" + kind, value, source)
        self._emit({"type": "效果", "effect": "提升技能倍率", "unit": uid, "kind": kind,
                    "value": value, "source": source})

    def heal(self, uid, value, source, revive=False):
        u = self.units[uid]
        if self._snapshot_hold(uid, "回血", source):
            return
        if not u.alive and not revive:
            return
        decays = self.statuses.get_all(uid, "疗愈衰减")
        if decays:                               # 多份各自取整后相加，一次回血全部用掉（trial-24/25）
            reduce = sum(d.params.get("amount", 0) for d in decays)
            value = max(0, value - reduce)
            self.remove_status(uid, "疗愈衰减", source)
            self._emit({"type": "疗愈衰减", "unit": uid, "reduce": reduce, "count": len(decays),
                        "after_value": value, "source": source})
        if not u.alive:
            if revive and value > 0:
                self.revive(uid, value, source)
            return
        if value <= 0:
            return
        before = u.hp
        u.hp = min(u.max_hp, u.hp + value)
        self._emit({"type": "回血", "unit": uid, "before": before, "after": u.hp, "source": source})
        # 「自身恢复生命值后」：生命实际增加才触发；满血回 0 不触发（精灵试用 trial-27 D1：小路因满血超杀后
        # 没有抢走另一只的[集中·全体]）；复活不触发
        if u.hp > before:
            self.fire("回血后", target=u)

    def raise_max_hp(self, uid, rate, source):
        """「生命与生命上限提升X%」：生命上限与当前生命各乘 (1+X%) 向下取整；带战报开战快照时不再叠加。"""
        u = self.units[uid]
        if not u.alive or rate <= 0 or self._snapshot_hold(uid, "生命上限提升", source):
            return
        before = (u.hp, u.max_hp)
        u.max_hp = math.floor(u.max_hp * (1 + rate))
        u.hp = math.floor(u.hp * (1 + rate))
        self._emit({"type": "效果", "effect": "生命上限提升", "unit": uid, "rate": rate,
                    "before": before, "after": (u.hp, u.max_hp), "source": source})

    def sync_unit(self, uid, hp=None, shield=None, vigour=None):
        """按给定值设置单位状态（重放同步用）。生命大于 0 视为存活，包括复活。"""
        u = self.units[uid]
        before = (u.hp, u.shield, u.vigour, u.alive)
        if hp is not None:
            u.hp = hp
        if shield is not None:
            u.shield = shield
        if vigour is not None:
            u.vigour = vigour
        u.alive = u.hp > 0
        if (u.hp, u.shield, u.vigour, u.alive) != before:
            self._emit({"type": "同步", "unit": uid, "hp": u.hp, "shield": u.shield, "vigour": u.vigour,
                        "alive": u.alive, "source": "战报"})

    def add_bonus(self, uid, key, value, mode, source, unique=None, zone=None):
        """属性加成。unique 不为 None 时是「不可叠加」效果：同一 unique 对同一单位只加一次。"""
        u = self.units[uid]
        if unique is not None:
            if unique in u.unique_bonuses:
                event = {"type": "效果", "effect": "属性加成", "unit": uid, "key": key, "value": value,
                         "mode": mode, "unique": unique, "source": source, "note": "同一效果只生效一次"}
                if zone is not None:
                    event["zone"] = zone
                self._emit(event)
                return
            u.unique_bonuses.add(unique)
        if zone is not None and self.rules["source_zones"] == "mul" and key in ("伤害提升", "受伤减少"):
            mods = u.zone_flat.setdefault(zone, {})
            mods[key] = mods.get(key, 0.0) + value
        else:
            (u.rate if mode == "rate" else u.flat)[key] += value
        event = {"type": "效果", "effect": "属性加成", "unit": uid, "key": key, "value": value,
                 "mode": mode, "source": source}
        if zone is not None:
            event["zone"] = zone
        self._emit(event)

    def remove_bonus(self, uid, key, value, mode, source, zone=None):
        """解除此前通过 add_bonus 施加的属性加成，按相同 (key, value, mode, zone) 逆向减除并记录日志。

        与 add_bonus 严格对称：add_bonus 加多少这里就减多少，供场景处理器在效果到期时精确还原；
        不碰 unique_bonuses（「同一效果只生效一次」的登记不随解除回滚，重复获得仍不会再叠加）。
        """
        u = self.units[uid]
        if zone is not None and self.rules["source_zones"] == "mul" and key in ("伤害提升", "受伤减少"):
            mods = u.zone_flat.setdefault(zone, {})
            mods[key] = mods.get(key, 0.0) - value
        else:
            (u.rate if mode == "rate" else u.flat)[key] -= value
        event = {"type": "效果", "effect": "解除属性加成", "unit": uid, "key": key, "value": value,
                 "mode": mode, "source": source}
        if zone is not None:
            event["zone"] = zone
        self._emit(event)

    def add_final_down(self, uid, value, source):
        """追加一项整段伤害最后相乘的最终减伤。"""
        self.units[uid].final_down.append((value, source))
        self._emit({"type": "效果", "effect": "最终减伤", "unit": uid, "value": value, "source": source})

    def add_conditional(self, uid, key, value, when=None, unique=None, source=None, by=None, zone=None):
        """条件修正：整场挂在单位上，按本次结算的条件生效。

        重复触发不会叠加：同（修正项、数值、条件、来源单位）只保留一份；unique 相同的只保留最先挂上的一份。
        实际挂上时发一条日志事件。
        """
        u = self.units[uid]
        when = dict(when or {})
        if unique is not None and any(c["unique"] == unique for c in u.conditional):
            event = {"type": "效果", "effect": "条件修正", "unit": uid, "key": key, "value": value,
                     "when": when, "unique": unique, "by": by, "source": source,
                     "note": "同一效果只生效一次"}
            if zone is not None:
                event["zone"] = zone
            self._emit(event)
            return
        for c in u.conditional:
            if (c["key"] == key and c["value"] == value and c["when"] == when and c["by"] == by
                    and c.get("zone") == zone):
                return
        u.conditional.append({"key": key, "value": value, "when": when, "unique": unique, "by": by,
                              "source": source, "zone": zone})
        event = {"type": "效果", "effect": "条件修正", "unit": uid, "key": key, "value": value,
                 "when": when, "unique": unique, "by": by, "source": source}
        if zone is not None:
            event["zone"] = zone
        self._emit(event)

    def add_random_up(self, uid, low, high, source):
        """随机增伤：记在单位上，每段攻击单独取值（判定注入时取中值）。"""
        u = self.units[uid]
        u.random_up.append((float(low), float(high)))
        self._emit({"type": "效果", "effect": "随机增伤", "unit": uid, "min": low, "max": high, "source": source})

    def change_vigour(self, uid, delta, source):
        u = self.units[uid]
        if self._snapshot_hold(uid, "气势", source):
            return
        if delta < 0 and self.statuses.has(uid, "免疫气势降低"):
            self._emit({"type": "免疫", "unit": uid, "what": "气势降低", "source": source})
            return
        before = u.vigour
        u.vigour = max(0, u.vigour + delta)
        self._emit({"type": "气势", "unit": uid, "before": before, "after": u.vigour, "source": source})

    def change_resource(self, team, name, delta, source):
        r = self.resources[team].setdefault(name, {"value": 0, "max": None})
        before = r["value"]
        # [恒灭之境]（英雄技 306362）：该阵营每次获得通灵之魂前先减去当前层数，最低减到 0。
        # 只作用于正向获得；失去通灵之魂（delta <= 0）与重放按战报值直接播种魂数都不经过这里。
        reduced = 0
        reducer = None
        if name == "通灵之魂" and delta > 0:
            active = [(res, self.resources[team].get(res, {}).get("value", 0))
                      for res in (self.era.soul_gain_reducers or ())]
            total = sum(value for _res, value in active if value > 0)
            if total > 0:
                reduced = min(delta, total)
                delta -= reduced
                names = [res for res, value in active if value > 0]
                reducer = names[0] if len(names) == 1 else "、".join(names)
        value = before + delta
        if name != "通灵之魂" and r["max"] is not None:
            value = min(value, r["max"])
        r["value"] = max(0, value)
        event = {"type": "阵营资源", "team": team, "resource": name, "before": before, "after": r["value"],
                 "source": source}
        if reduced:
            # 只在确实减了时写：被减掉的点数与减免来源资源名（重放/回归按原字段读 event，不受影响）
            event["reduced"] = reduced
            event["reducer"] = reducer
        self._emit(event)

    def change_element(self, uid, element, source):
        """设置单位当前属性并记录变化事件。"""
        unit = self.units[uid]
        old = unit.element
        if old == element:
            return
        unit.element = element
        self._emit({"type": "效果", "effect": "属性变化", "unit": uid, "from": old, "to": element,
                    "source": source})

    def psychic_formificates(self, uid):
        """该单位当前是否已化身为通灵形态（官方「化身为通灵形态」，由 psychic_runtime 的首次通灵切换身份）。

        权威标记是 `change_race(..., source="通灵形态", form=True)` 写下的**当前种族 ≠ 原种族**这一事实：
        这里额外维护一份 uid 集合（`psychic_form_uids`），供插件条件 `owner.in_psychic_form` 判定，
        与通灵形态切换完全同步（同一处调用点写、不依赖 raceId 的具体编号规律）。
        """
        return uid in getattr(self, "psychic_form_uids", ())

    def change_race(self, uid, race_id, source, form=None, emit_unchanged=False):
        """切换单位当前种族（raceId）并记录**规范变身事件**；形态结束时可再调一次切回。

        `spec["race_id"]` 是运行时身份：种族相关规则（种族击杀、按本体选择器等）与重放的
        `transform` 观察对账都读它；开战输入本身不回写。与 `change_element` 一样，形态本身
        （龙形态/通灵形态/契约变身）由调用方负责，这里只改身份 + 写日志。

        `emit_unchanged=True`：身份已是目标种族时也写一条事件（带 `unchanged`）。引擎的形态切换
        可能被重放侧的「身份安全同步」提前做过——那次同步只是把观察值补上，不代表引擎没执行机制，
        所以引擎这一步仍然要留下可对账的事件。
        """
        unit = self.units[uid]
        old = unit.spec.get("race_id")
        if old == race_id and not emit_unchanged:
            return
        unit.spec["race_id"] = race_id
        if source == "通灵形态":
            # 通灵形态是永久形态（psychic_runtime 首次通灵时切换，不会恢复）：登记下来供
            # 插件条件 owner.in_psychic_form 判定（Phase 3 batch1 §2.4）。
            self.psychic_form_uids.add(uid)
        event = {"type": "变身", "unit": uid, "race_id": race_id, "from_race_id": old,
                 "source": source, "form": bool(form) if form is not None else None}
        if old == race_id:
            event["unchanged"] = True
        self._emit(event)

    def sync_identity(self, uid, race_id=None, element=None, source="战报同步"):
        """重放专用：按战报观察把单位身份（种族 / 属性）同步成真机值。

        与 `change_race`/`change_element` 分开：**不写战斗日志**（协议观察不污染时间轴，U15），
        只记进 `identity_syncs`，由重放写进 observation ledger 与诊断；对账时**不算**
        「引擎已建模的变身」（`engine_morph` 仍为假），只让后续的属性克制/伤害用正确的身份。
        返回是否真的改了东西。
        """
        unit = self.units[uid]
        before = {"race_id": unit.spec.get("race_id"), "element": unit.element}
        changed = False
        if race_id is not None and unit.spec.get("race_id") != race_id:
            unit.spec["race_id"] = race_id
            changed = True
        if element is not None and unit.element != element:
            unit.element = element
            changed = True
        if changed:
            # 不写 log：这是重放的记账，不是引擎机制（U15 要求协议观察不污染战斗日志/时间轴）。
            # 明细记在 `identity_syncs` 里，由重放写进 observation ledger 与诊断。
            self.identity_syncs.append({"unit": uid, "source": source, "before": dict(before),
                                        "after": {"race_id": unit.spec.get("race_id"),
                                                  "element": unit.element}})
        return changed

    def set_skill(self, uid, kind, skill, source):
        if kind not in ("normal", "ultimate"):
            raise ValueError("换技能类别应为 normal 或 ultimate")
        replacement = dict(skill)
        replacement.setdefault("count", 1)
        replacement["clauses"] = list(skill.get("clauses", []))
        self.units[uid].spec["skills"][kind] = replacement
        self._emit({"type": "换技能", "unit": uid, "kind": kind,
                    "skill_id": replacement["id"], "source": source})

    def revive(self, uid, hp, source):
        unit = self.units[uid]
        if unit.alive:
            return
        unit.alive = True
        unit.hp = min(unit.max_hp, max(1, int(hp)))
        self._emit({"type": "复生", "unit": uid, "hp": unit.hp, "source": source})

    def unsupported(self, message, source):
        item = {"message": message, "source": source, "round": self.round}
        self.unsupported_list.append(item)
        self._emit(dict(item, type="不支持"))
        if self.input["scene"]["stop_on_unsupported"]:
            raise SimulationError("遇到未实现的机制，按设置中止：%s（%s）" % (message, source))

    def report_power_fallback(self, message):
        """按极限战斗力选目标、候选全部缺 power_max：同一场同一条提示只写一次（第 2 批 F3）。"""
        if message in self.power_fallback_reported:
            return
        self.power_fallback_reported.add(message)
        self.unsupported(message, "按极限战斗力选目标")

    def _condition_unsupported(self, condition, unit, source, message):
        """同一条件、同一单位只报告一次无法判断的情况。"""
        marker = (condition, unit.uid if unit is not None else None)
        if marker in self.reported_conditions:
            return
        self.reported_conditions.add(marker)
        self.unsupported(message, source)

    # ---- 钩子与安全保护 ----
    def fire(self, timing, actor=None, target=None, event_team=None, event_damage=None, event_psychic=None,
             event_hit=None, event_hp_loss=None, event_status=None, event_shield_loss=None,
             event_distinct_index=None, owner_only=None):
        if self.depth >= MAX_DEPTH:
            raise SimulationError("效果触发链超过 %d 层，可能存在循环" % MAX_DEPTH)
        # 「击杀」「首次死亡」的目标是刚死亡的单位：明确选择器（自身/目标）可以选中它
        allow_dead = (target.uid,) if timing in ("击杀", "首次死亡") and target is not None else ()
        if actor is not None and not actor.alive and self._is_servant(actor) and self.acting_extra in ("跟随出手", "随从超杀"):
            allow_dead += (actor.uid,)
        self.depth += 1
        try:
            def _fire_handlers():
                for api in self.handler_bindings:
                    if owner_only is not None and api.owner_uid != owner_only:
                        continue
                    owner = self.units[api.owner_uid] if api.owner_uid is not None else None
                    ctx = {"actor": actor, "target": target, "owner": owner, "team": api.team,
                           "event_team": event_team, "params": {}, "round": self.round,
                           "skill_id": self.current_skill_id, "psychic_consumed": event_psychic,
                           "event_status": event_status,
                           "event_damage": event_damage, "event_hit": event_hit, "event_hp_loss": event_hp_loss,
                           "event_shield_loss": event_shield_loss}
                    for fn, when_dead in list(api.callbacks.get(timing, ())):
                        if owner is not None and not owner.alive and target is not owner and not when_dead:
                            continue
                        with self._giver_scope(api.owner_uid):
                            fn(api, ctx)

            # 全时机统一先插件、后处理器（含「通灵」时机）：
            # 2026-11-27 真机 v27-r2-b-7712-dead-psychic.json #010/#017/#024/#028 实证：
            # 阵亡 7712 触发通灵（#017）时，先由天命插件（changeset=2）将生命最低（0）的自己复活至 50%（+1,731,993），
            # 再由通灵技本体 on_psychic（changeset=4）按存活态发放 30% 灵盾（+1,039,195）并跳过 20% 复活支；
            # 当本大回合天命 3 次上限耗尽后阵亡通灵时，插件不触发，on_psychic 按阵亡态走 20% 复活支（0 灵盾）。
            same_event_groups = set()
            for bi, (plugin, team, owner_uid, params) in enumerate(self.bindings):
                if owner_only is not None and owner_uid != owner_only:
                    continue
                if bi in self._binding_off:          # 变身结束后关闭的技能子句绑定（见 begin_morph）
                    continue
                owner = self.units.get(owner_uid) if owner_uid else None
                if owner is not None and not owner.alive and target is not owner and not any(
                        trig["when"] == timing and trig.get("allow_dead_owner")
                        for trig in plugin["triggers"]):
                    continue
                ctx = {"actor": actor, "target": target, "owner": owner, "team": team, "event_team": event_team,
                       "params": params, "round": self.round, "kind": self.current_kind,
                       "timing": timing,
                       "skill_id": self.current_skill_id, "statuses": self.statuses, "units": self.units,
                       "unit_counters": self.unit_counters, "skill": self.current_skill,
                       "scene": self.input["scene"], "event_damage": event_damage, "event_hit": event_hit,
                       "event_hp_loss": event_hp_loss, "event_shield_loss": event_shield_loss,
                       "event_target_count": self.current_target_count, "targets": list(self.current_targets),
                       "event_effective_target_count": len(self._effective_targets),
                       "event_distinct_index": event_distinct_index,
                       "engine": self,
                       "psychic_consumed": event_psychic,
                       "psychic_total": self.psychic_total.get(team, 0), "event_status": event_status,
                       # 奇迹连打的当前段：本段奇迹名与额外效果次数 c（非奇迹段为 None / 0）
                       "miracle": self.current_miracle, "miracle_extra": self.current_miracle_extra}
                for ti, trig in enumerate(plugin["triggers"]):
                    if trig["when"] != timing:
                        continue
                    if owner is not None and not owner.alive and target is not owner \
                            and not trig.get("allow_dead_owner"):
                        continue
                    report = lambda condition, unit, message: self._condition_unsupported(
                        condition, unit, "插件 %s" % plugin["id"], message)
                    if not matches(trig["if"], ctx, report_unsupported=report):
                        continue
                    trigger_allow_dead = allow_dead
                    if owner is not None and not owner.alive and trig.get("allow_dead_owner"):
                        trigger_allow_dead += (owner.uid,)
                    # 「若击杀目标，则强化至100%」的概率动作（修诺 7700 天命）：受击后事件里目标已阵亡时
                    # 仍要把这份效果结算到刚被击杀的目标身上（选择器「目标」默认会过滤死亡单位）。
                    if target is not None and not target.alive and any(
                            eff.get("effect") == "概率执行"
                            and isinstance(eff.get("chance_if"), dict)
                            and (eff["chance_if"].get("if") or {}).get("target.alive") is False
                            for eff in trig["do"]):
                        trigger_allow_dead += (target.uid,)
                    # 随机选人按战报同步要知道这次选人是给哪个状态用的（见 plugins._random_pick）：
                    # 本触发器的「加状态」只发一种状态时写进 ctx，供选择器读取
                    ctx["granted_status"] = granted_status_of(trig)
                    targets = select(trig["target"], trig["filter"], ctx, self.units, trigger_allow_dead)
                    if not targets and all(eff["effect"] in NEEDS_TARGET for eff in trig["do"]):
                        continue          # 需要目标的积木没有有效目标：整条触发器不执行，也不消耗限额
                    limit = trig["limit"]
                    same_event_group = ((bi, limit["group"]) if limit and
                                        limit.get("group_mode") == "same_event" else None)
                    # 「每个大回合可成功触发N次」：先只判额度，概率积木成功后才消耗（limit.success）
                    success_only = bool(limit and limit.get("success"))
                    actor_uid = actor.uid if actor is not None else None
                    target_uid = target.uid if target is not None else None
                    if same_event_group is not None and same_event_group in same_event_groups:
                        pass
                    elif success_only:
                        if self._limit_reached(bi, ti, limit, actor_uid, target_uid):
                            continue
                    elif not self._take_limit(bi, ti, limit, actor_uid, target_uid):
                        continue
                    elif same_event_group is not None:
                        same_event_groups.add(same_event_group)
                    pay = trig.get("pay")
                    if pay is not None and (owner is None or not self.pay_power(
                            owner.uid, pay["kind"], pay["value"], "插件 " + plugin["id"])):
                        continue
                    rolls_before = (self.roll_attempts, self.roll_success)
                    # 效果主体：触发器可显式指定 giver（第 4 批 G2：元素技给全阵挂状态时，给予者是施放元素技
                    # 的那只精灵，而不是各自获得状态的单位）；没写时沿用插件持有者。
                    with self._giver_scope(trig.get("giver") or owner_uid or None):
                        for eff in trig["do"]:
                            apply_effect(self, eff, targets, ctx, "插件 %s" % plugin["id"])
                    if success_only:
                        # 本触发器里出现过概率判定时，只有至少一次成功才计入额度；没有概率判定则照常消耗
                        if (self.roll_attempts == rolls_before[0]
                                or self.roll_success > rolls_before[1]):
                            self._take_limit(bi, ti, limit, actor_uid, target_uid)
                            if same_event_group is not None:
                                same_event_groups.add(same_event_group)
            self._sync_morphs()
            _fire_handlers()
        finally:
            self.depth -= 1

    def _limit_slots(self, bi, ti, limit, actor_uid=None, target_uid=None):
        """把触发限制翻译成 [(计数键, 上限)]：同组共用、per_actor/per_target 分开、按回合/出手/完整回合计。"""
        slot = ("group", limit["group"]) if limit.get("group") else ti   # 同组触发器共用计数
        # per_actor 按事件行动者分开计数；per_target 按事件目标分开计数（「每位精灵仅触发1次」）
        extra = tuple(k for k in (
            ("actor", actor_uid) if limit.get("per_actor") else None,
            ("target", target_uid) if limit.get("per_target") else None) if k is not None)
        caps = []
        if "per_battle" in limit:
            caps.append(((bi, slot, "battle") + extra, limit["per_battle"]))
        if "per_round" in limit:
            caps.append(((bi, slot, "round", self.round) + extra, limit["per_round"]))
        if PER_ACTION in limit:
            # 「每次完整出手仅触发1次」：按阵营的出手序号计（每次完整出手序号 +1，跨出手不累计；
            # 同一次出手里同 group 的多个分支共用这一份额度）。
            team = self.bindings[bi][1]
            serial = len(self.team_action_history.get(team) or ())
            caps.append(((bi, slot, "action", team, serial) + extra, limit[PER_ACTION]))
        if "per_turn" in limit:
            team = self.bindings[bi][1]
            caps.append(((bi, slot, "turn", team, self.queue.turns[team]) + extra, limit["per_turn"]))
        return caps

    def _limit_reached(self, bi, ti, limit, actor_uid=None, target_uid=None):
        """只判额度是否用完，不消耗（limit.success 用：成功后才消耗）。"""
        if limit is None:
            return False
        return any(self.counters[key] >= cap for key, cap in self._limit_slots(
            bi, ti, limit, actor_uid, target_uid))

    def _take_limit(self, bi, ti, limit, actor_uid=None, target_uid=None):
        if limit is None:
            return True
        caps = self._limit_slots(bi, ti, limit, actor_uid, target_uid)
        if any(self.counters[key] >= cap for key, cap in caps):
            return False
        for key, _ in caps:
            self.counters[key] += 1
        return True

    # ---- 时代包（EraPack）：生命周期派发与通用资源接口 ----

    def _emit_era(self, hook_name, *args, **kwargs):
        """把生命周期钩子派发给 ``era.subsystems`` 里的所有子系统。

        灵初的三个子系统都是**空实现**（只承载声明），所以这里派发不产生任何事件与状态改动；
        新世代在自己的子系统里覆写钩子即可参与生命周期，**不需要改 engine.py**。
        """
        for subsystem in (getattr(self.era, "subsystems", ()) or ()):
            handler = getattr(subsystem, hook_name, None)
            if handler is None:
                continue
            handler(self, *args, **kwargs)

    def _era_resource_event(self, scope, owner, name, before, after, reason, init=False):
        """记录一条时代资源变化事件（type="时代资源"）；灵初时代不产生此类事件。"""
        event = {"type": "时代资源", "scope": scope, "owner": owner, "resource": name,
                 "before": before, "after": after}
        if reason:
            event["source"] = reason
        if init:
            event["init"] = True
        return self._emit(event)

    def _seed_unit_era_resources(self, unit):
        """静默给单位播种时代资源初值（不开事件；开战事件由 _init_era_resources 统一发）。"""
        specs = tuple(self.era.unit_resource_specs())
        if not specs:
            return
        for spec in specs:
            unit.era_resources[spec.name] = spec.compute_initial(unit)

    def _init_era_resources(self):
        """开战初始化：单位资源按最终属性校准、阵营资源取初值，并各记一条初始化事件。

        ``era.resource_specs`` 为空时**直接返回** ⇒ 灵初不产生任何额外事件（零回归红线）。
        """
        specs = tuple(getattr(self.era, "resource_specs", ()) or ())
        if not specs:
            return
        # 单位资源：阵型加成等开战修正已落地，按单位最终属性重算一次
        for unit in sorted(self.units.values(), key=lambda u: (u.team, u.slot, u.uid)):
            for spec in self.era.unit_resource_specs():
                before = unit.era_resources.get(spec.name, spec.compute_initial(unit))
                value = spec.compute_initial(unit)
                unit.era_resources[spec.name] = value
                self._era_resource_event("unit", unit.uid, spec.name, before, value, "开战", init=True)
        # 阵营资源：初值（阵营资源不支持 stat_scale，compute_initial 的 unit 参数缺省）
        for team in (0, 1):
            bucket = self.team_era_resources.setdefault(team, {})
            for spec in self.era.team_resource_specs():
                value = spec.compute_initial()
                bucket[spec.name] = value
                self._era_resource_event("team", team, spec.name, value, value, "开战", init=True)

    def _init_era_unit_resources(self, unit, reason="伴生登场"):
        """动态生成单位（伴生/克隆等）补发时代资源初始化事件。

        资源初值已由 _new_unit 里的 _seed_unit_era_resources 静默播种；这里只负责在日志里留一条
        ``init`` 事件，让「单位何时带着多少时代资源入场」可从事件流复原。灵初 spec 为空 ⇒ 直接返回。
        """
        specs = tuple(self.era.unit_resource_specs())
        if not specs:
            return
        for spec in specs:
            value = unit.era_resources.get(spec.name, spec.compute_initial(unit))
            self._era_resource_event("unit", unit.uid, spec.name, value, value, reason, init=True)

    def _reset_era_resources(self, timing, team=None, uid=None):
        """按 ``ResourceSpec.reset_on`` 重置资源。

        - ``"round_begin"``：所有单位资源 + 双方阵营资源都回到初值；
        - ``"turn_begin"``：只重置「该阵营的阵营资源」与「该行动者的单位资源」。

        灵初时代没有带 reset_on 的资源 ⇒ 不产生任何事件。
        """
        specs = tuple(getattr(self.era, "resource_specs", ()) or ())
        if not specs:
            return
        teams = (team,) if team in (0, 1) else (0, 1)
        for spec in specs:
            if spec.reset_on != timing:
                continue
            if spec.scope == "team":
                for side in teams:
                    bucket = self.team_era_resources.setdefault(side, {})
                    value = spec.compute_initial()
                    before = bucket.get(spec.name, value)
                    bucket[spec.name] = value
                    if value != before:
                        self._era_resource_event("team", side, spec.name, before, value, "重置")
                continue
            if timing == "turn_begin":
                targets = [self.units[uid]] if uid in self.units else []
            else:
                targets = sorted(self.units.values(), key=lambda u: (u.team, u.slot, u.uid))
            for unit in targets:
                value = spec.compute_initial(unit)
                before = unit.era_resources.get(spec.name, value)
                unit.era_resources[spec.name] = value
                if value != before:
                    self._era_resource_event("unit", unit.uid, spec.name, before, value, "重置")

    # ---- 时代资源的公共读写接口（EraSubsystem / HandlerAPI / 测试与重放共用） ----

    def unit_resource(self, uid, name, default=0.0):
        """单位时代资源的当前值（没有该资源时返回 default）。"""
        unit = self.units.get(uid)
        if unit is None:
            return default
        return unit.era_resources.get(name, default)

    def set_unit_resource(self, uid, name, value, *, reason=None):
        """设置单位时代资源（按 spec 的上下限裁剪）并记一条事件；返回设置后的值。"""
        unit = self.units[uid]
        spec = self.era.get_resource_spec(name, scope="unit")
        value = float(spec.clamp(value)) if spec is not None else float(value)
        before = unit.era_resources.get(name, 0.0)
        unit.era_resources[name] = value
        self._era_resource_event("unit", uid, name, before, value, reason)
        return value

    def add_unit_resource(self, uid, name, delta, *, reason=None):
        """增减单位时代资源（经 set_unit_resource 裁剪并记事件）；返回新值。"""
        current = self.unit_resource(uid, name, 0.0)
        return self.set_unit_resource(uid, name, current + float(delta), reason=reason)

    def team_resource(self, team, name, default=0.0):
        """阵营时代资源的当前值（没有该资源时返回 default）。"""
        return self.team_era_resources.get(team, {}).get(name, default)

    def set_team_resource(self, team, name, value, *, reason=None):
        """设置阵营时代资源（按 spec 的上下限裁剪）并记一条事件；返回设置后的值。"""
        spec = self.era.get_resource_spec(name, scope="team")
        value = float(spec.clamp(value)) if spec is not None else float(value)
        bucket = self.team_era_resources.setdefault(team, {})
        before = bucket.get(name, 0.0)
        bucket[name] = value
        self._era_resource_event("team", team, name, before, value, reason)
        return value

    def add_team_resource(self, team, name, delta, *, reason=None):
        """增减阵营时代资源（经 set_team_resource 裁剪并记事件）；返回新值。"""
        return self.set_team_resource(team, name, self.team_resource(team, name, 0.0) + float(delta),
                                      reason=reason)

    def _check_end(self):
        if not self.halt_on_end:
            return
        # 时代子系统的特殊胜负裁定优先：任一子系统返回 (winner, reason) 就立刻结束
        # （灵初三个子系统都返回 None ⇒ 行为与事件流零变化）。
        for subsystem in (self.era.subsystems or ()):
            result = subsystem.on_check_end(self)
            if result:
                winner, reason = result
                raise _BattleOver(winner, reason)
        # 存活判定不计异灵（2026-10-09 秩序异灵修正规格 D）：一方只剩异灵时判负（异灵不可被攻击，
        # 不应让战斗继续）；其他伴生（克隆体）照常计入。
        # 2026-11-24：ar=2 携带神使同样不进受击候选池（_attackable，2026-11-19 全语料的 isse 实证），
        # 但它原本仍计存活 ⇒ 一方只剩神使时永远打不死，双方空挥到回合上限
        # （new-10-07-青年秩序 实测 100 回合 / 7 万事件）。与异灵同口径：不可攻击者不计存活；
        # 神使的主精灵还活着时，由主精灵本身计入存活，因此这里排除全部神使不会误判。
        # 名单由时代包给出（灵初：异灵、神使），新世代可以声明自己的「不算存活」伴生类型。
        non_living = tuple(self.era.non_living_kinds or ())
        alive = {t: any(u.alive and (u.spec.get("relation") or {}).get("kind") not in non_living
                        for u in self.units.values() if u.team == t) for t in (0, 1)}
        if not alive[0] and not alive[1]:
            raise _BattleOver(1 - self.input["scene"]["challenger"], "双方同时全灭（挑战方判负，待验证）")
        if not alive[0]:
            raise _BattleOver(1, "全灭")
        if not alive[1]:
            raise _BattleOver(0, "全灭")

    def _emit(self, entry):
        if len(self.log) >= self.max_events:
            raise SimulationError("事件数超过上限 %d，可能存在循环" % self.max_events)
        item = dict(entry, seq=len(self.log) + 1, round=self.round, turn=self.turn)
        if item.get("type") in GIVER_EVENT_TYPES:
            item["giver"] = self._giver()
        self.log.append(item)
        return self.log[-1]
