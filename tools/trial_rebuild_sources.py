"""试用回归重建清单：哪些场次还能从幸存的原始战报重新生成检查结果与战斗输入。

2026-10-18 清理 tmp/ 时，rm -rf 顺着旧工作树里的目录联接删掉了 output/battle、output/sim、output/regress，
89 场试用回归的旧输入与检查结果随之丢失（见 docs/research/2026-10-18-试用回归重建规格.md）。
原始抓包（capture/roster-2026100x-*.pcapng）此前已不在，只剩 output/精灵试用/ 下 My 登录器保存的战报 JSON。

本表只记路径与参数，不含战报内容。tools/rebuild_trial_regress.py 按它逐场：
`battle_report_main.py --json <source>` → `inspection`，再 `battle_sim_main.py from-report --trial` → `input`。

字段：
- name：场次名；group 为「基线」的沿用 trial_regress_cases.CASES 里的名称与路径（重建后旧工具照常可用）。
- group：「基线」= 原 89 场之一；「新增」= 原来不在回归里、本次补进来的幸存战报（没有旧基线可比）。
- source：原始战报（My 登录器 JSON）；None 表示检查结果与输入都还在，不用重建。
- battle：战报里的第几场（My JSON 只有 1 场）。
- inspection / input：输出路径（相对仓库根目录）。
- affix：我方阵型加成编号；旧输入已丢，试用场次一律按 0（与 2026-10-05 工具说明的 `--affix 0` 一致）。
- code：阵型代码；旧输入已丢，这些场次的实验单都写明「无阵型代码」或没有记录，一律 None。
- panels：额外的 `--unit-panel` 项（白板面板另由 trial_regress_cases.WHITEBOARD_PANELS 按名称提供）。
- note：依据。

场次对应关系由 Claude 用战报里白板精英的开战生命（与 WHITEBOARD_PANELS 的「生命」逐一相等）和单位名单核对过。
"""

# trial-28～31 旧输入里我方单位带 `强化之力=440`（tests/sim/test_whiteboard_panels.py 与
# 2026-10-16 白板面板补齐规格都提到「我方 强化之力=440，必须保留」），但具体给了哪几只已无从查证。
# 这里按「我方全部上阵单位」推定，待用户确认；重建后用 tools/trial_regress.py 对比带与不带两种结果。
_STRENGTH = "强化之力=440"


def _strength(*uids):
    return ["%s=%s" % (uid, _STRENGTH) for uid in uids]


SOURCES = [
    # ---------------------------------------------------------------- 基线：检查结果与输入都还在
    {"name": "10-05-anmoyan", "group": "基线", "source": None, "battle": 1,
     "inspection": "output/精灵试用/10-05/inspect-anmoyan/battle-inspection.json",
     "input": "output/精灵试用/10-05/inspect-anmoyan/input.json",
     "affix": 0, "code": None, "panels": [], "note": "原样保留"},
    {"name": "10-05-siling", "group": "基线", "source": None, "battle": 1,
     "inspection": "output/精灵试用/10-05/inspect-siling/battle-inspection.json",
     "input": "output/精灵试用/10-05/inspect-siling/input.json",
     "affix": 0, "code": None, "panels": [], "note": "原样保留"},
    {"name": "10-05-weilai", "group": "基线", "source": None, "battle": 1,
     "inspection": "output/精灵试用/10-05/inspect-weilai/battle-inspection.json",
     "input": "output/精灵试用/10-05/inspect-weilai/input.json",
     "affix": 0, "code": None, "panels": [], "note": "原样保留"},

    # ---------------------------------------------------------------- 基线：从幸存战报重建
    {"name": "trial-28-A", "group": "基线", "source": "output/精灵试用/10-07/免疫试用A.json", "battle": 1,
     "inspection": "output/battle/trial-28-A/battle-inspection.json",
     "input": "output/sim/trial-28/in-A.json",
     "affix": 0, "code": None, "panels": _strength("0:3300"),
     "note": "玄皇单只对弥梦离 + 路西法，没有白板"},
    {"name": "trial-28-b", "group": "基线", "source": "output/精灵试用/10-07/免疫试用b.json", "battle": 1,
     "inspection": "output/battle/trial-28-b/battle-inspection.json",
     "input": "output/sim/trial-28/in-b.json",
     "affix": 0, "code": None, "panels": _strength("0:3290", "0:3300"),
     "note": "白板生命 1000003988 与 WHITEBOARD_PANELS 相等"},
    {"name": "trial-28-c", "group": "基线", "source": "output/精灵试用/10-07/免疫试用c.json", "battle": 1,
     "inspection": "output/battle/trial-28-c/battle-inspection.json",
     "input": "output/sim/trial-28/in-c.json",
     "affix": 0, "code": None, "panels": _strength("0:3282", "0:3279", "0:3285"),
     "note": "白板生命 1000005349"},
    {"name": "trial-28-d", "group": "基线", "source": "output/精灵试用/10-07/免疫试用d.json", "battle": 1,
     "inspection": "output/battle/trial-28-d/battle-inspection.json",
     "input": "output/sim/trial-28/in-d.json",
     "affix": 0, "code": None,
     "panels": _strength("0:3306", "0:3279", "0:3285", "0:3284", "0:3282"),
     "note": "白板生命 1000004345"},
    {"name": "trial-29-qycy", "group": "基线", "source": "output/精灵试用/10-07/yyw-vs-qycy.json", "battle": 1,
     "inspection": "output/battle/trial-29-qycy/battle-inspection.json",
     "input": "output/sim/trial-29/in-qycy.json",
     "affix": 0, "code": None, "panels": _strength("0:3282"),
     "note": "白板生命 1000005576"},
    {"name": "trial-29-wzmm", "group": "基线", "source": "output/精灵试用/10-07/yyw-vs-wzmm.json", "battle": 1,
     "inspection": "output/battle/trial-29-wzmm/battle-inspection.json",
     "input": "output/sim/trial-29/in-wzmm.json",
     "affix": 0, "code": None, "panels": _strength("0:3282"),
     "note": "白板生命 1000004345"},
    {"name": "trial-30-yyw+fns-vs-wzmm", "group": "基线",
     "source": "output/精灵试用/10-07/yyw+fns-vs-wzmm.json", "battle": 1,
     "inspection": "output/battle/trial-30-yyw+fns-vs-wzmm/battle-inspection.json",
     "input": "output/sim/trial-30/in-yyw+fns-vs-wzmm.json",
     "affix": 0, "code": None, "panels": _strength("0:3282", "0:3279"),
     "note": "白板生命 1000004539"},
    {"name": "trial-30-yyw+fns+ng-vs-wzmm", "group": "基线",
     "source": "output/精灵试用/10-07/yyw+fns+ng-vs-wzmm.json", "battle": 1,
     "inspection": "output/battle/trial-30-yyw+fns+ng-vs-wzmm/battle-inspection.json",
     "input": "output/sim/trial-30/in-yyw+fns+ng-vs-wzmm.json",
     "affix": 0, "code": None, "panels": _strength("0:3282", "0:3279", "0:3285"),
     "note": "白板生命 1000004474"},
    {"name": "trial-31-nocontract", "group": "基线",
     "source": "output/精灵试用/10-07/yyw没契约版-vs-wzmm.json", "battle": 1,
     "inspection": "output/battle/trial-31-nocontract/battle-inspection.json",
     "input": "output/sim/trial-31/in-nocontract.json",
     "affix": 0, "code": None, "panels": _strength("0:3306", "0:3279", "0:3282", "0:3284"),
     "note": "白板生命 1000005252"},
    {"name": "trial-33-miracle", "group": "基线", "source": "output/精灵试用/10-07/奇迹队-vs-白板.json", "battle": 1,
     "inspection": "output/battle/trial-33-miracle/battle-inspection.json",
     "input": "output/sim/trial-33/in-miracle.json",
     "affix": 0, "code": None, "panels": [],
     "note": "奇迹五王 + 蜜蕊可 + 昆仑；白板四项超属性各 10 万（奇迹五王机制规格），面板见 WHITEBOARD_PANELS"},
]

# 原不在回归里的幸存战报：没有旧基线，单独统计；白板面板未知的一律不填（伤害对照会因缺面板跳过）。
# 不收：10-05 的 暗末炎/死令/未来（就是上面三场原样保留的同一场）、10-11 的 pvp1/hy（PVP 战斗，不是试用）。
_NEW = [
    ("10-05", "nmn-vs-sbn"), ("10-05", "nmn-vs-血牛白板-攻击20w"), ("10-05", "nmn-vs-血牛白板"),
    ("10-05", "wl-vs-bb"), ("10-05", "xh-vs-bqs"), ("10-05", "尼莫妮vs女帝"),
    ("10-05", "雷(无诛敌)-vs-白板(300w防)"),
    ("10-06", "ft-vs-wspl"), ("10-06", "ledi-vs-vspl"), ("10-06", "longhuangars+神攻-vs-vspl"),
    ("10-06", "ly-vs-ars"), ("10-06", "xym-vs-xly"), ("10-06", "xym-vs-xly+垫子"),
    ("10-06", "xym-vs-xly+2垫子"), ("10-06", "xym-vs-xly+2垫子（2）"), ("10-06", "xym-vs-xly+3垫子"),
    ("10-06", "ylsb-vs-xly"),
    ("10-07", "qiji2"), ("10-07", "qiji+yisa"), ("10-07", "zx+暗天"), ("10-07", "青年秩序"),
    ("10-09", "A1-1"), ("10-09", "A1-2"), ("10-09", "A2"), ("10-09", "双秩序"), ("10-09", "双秩序-都活"),
    ("10-11", "改属性"), ("10-13", "jlsy-1"),
]
for _day, _stem in _NEW:
    _name = "new-%s-%s" % (_day, _stem)
    SOURCES.append({
        "name": _name, "group": "新增", "source": "output/精灵试用/%s/%s.json" % (_day, _stem), "battle": 1,
        "inspection": "output/battle/%s/battle-inspection.json" % _name,
        "input": "output/sim/rebuilt/%s.json" % _name,
        "affix": 0, "code": None, "panels": [], "note": "幸存战报，原不在回归里",
    })

# ---------------------------------------------------------------- F 系列（2026-10-21）新增：10-21 与 10-21-f 两批
# 规格 `docs/research/2026-10-21-F系列试用结论与修复规格.md` 第三节 S3：把 10-21 的 14 场与 10-21-f 的
# 13 场加进「新增」组（名称前缀 e21-/f21-），作为 F 系列之后的新基线。
# 全部是精灵试用战报（My 登录器保存的 JSON），白板精英的攻防面板未知：**不编造** WHITEBOARD_PANELS，
# 受击伤害检查按「缺少攻防面板」跳过。
# 检查结果与旧输入的路径沿用上面「新增」的约定（output/battle/<名>/、output/sim/rebuilt/<名>.json，
# 都被 gitignore），需要时从幸存战报重新生成：
#     python tools/rebuild_trial_regress.py . --group 新增
# 试用时手动卸下的养成插件见 `tools/trial_regress_cases.TRIAL_PLUGIN_OVERRIDES`（气贯星河，依据 F2/F3）
_F21_BATCHES = (
    # 批次目录、名称前缀、场次（战报 JSON 名）
    ("10-21", "e21", ("e1-a", "e1-b", "e2-a", "e2-b", "e3", "e4", "e5", "e8", "e9", "e10-a",
                      "e10-b", "e11-a", "e11-b", "恶")),
    ("10-21-f", "f21", ("f1-a", "f1-b", "f1-c", "f3-a", "f3-b", "f3-c", "f4-a", "f4-b", "f4-c",
                        "f5", "f6", "e13", "e14-e15")),
)
for _day, _prefix, _stems in _F21_BATCHES:
    for _stem in _stems:
        _name = "%s-%s" % (_prefix, _stem)
        SOURCES.append({
            "name": _name, "group": "新增",
            "source": "output/精灵试用/%s/%s.json" % (_day, _stem), "battle": 1,
            "inspection": "output/battle/%s/battle-inspection.json" % _name,
            "input": "output/sim/rebuilt/%s.json" % _name,
            "affix": 0, "code": None, "panels": [],
            "note": "F 系列试用战报（2026-10-21），白板面板未知",
        })

# ---------------------------------------------------------------- L3 后续试用（2026-10-30/31）
# 精灵试用 L3 系列（l3-next-b1 系列、l3nr、l3ss3/4、l3w1n、l3fin）。inspection 是 run_batch / battle_report
# 的检查结果，原始战报未单独保存（source=None）；白板在 team 0（WHITEBOARD_PANELS 的 1:10001 是 team 1，
# 不适用），面板由本表的 panels 逐项提供（含战报开战生命）；l3ss4/l3ss3 两批没有白板。
# 生成输入：python tools/battle_sim_main.py from-report --inspection <inspection> --trial --out <input>
#   + 每项 --unit-panel（下面 panels 的字符串）；之后 trial_regress.py --inputs <输入目录>。
_L3_WHITEBOARD = ("0:10001=超物攻=%d", "0:10001=超魔攻=%d", "0:10001=超物防=100000",
                  "0:10001=超魔防=100000", "0:10001=生命=%d")


def _l3_panels(atk, life):
    return [_L3_WHITEBOARD[0] % atk, _L3_WHITEBOARD[1] % atk, _L3_WHITEBOARD[2],
            _L3_WHITEBOARD[3], _L3_WHITEBOARD[4] % life]


for _name, _insp, _atk, _life in (
        ("l3w1n-7056-1", "output/精灵试用/auto/l3w1n/l3w1n-7056-1.inspection.json", 3000000, 1000003924),
        ("l3ss4-w4on-1", "output/精灵试用/auto/l3ss4/l3ss4-w4on-1.inspection.json", None, None),
        ("l3fin-s1-1", "output/精灵试用/auto/l3fin/l3fin-s1-1.json", 3000000, 1000005479),
        ("l3fin-s1-3", "output/精灵试用/auto/l3fin/l3fin-s1-3.json", 3000000, 1000004280),
        ("l3ss-s1-off-1", "output/精灵试用/auto/l3-next-b1-s1off/l3ss-s1-off-1.json", 3000000, 1000004150),
        ("l3ss-s2-1", "output/精灵试用/auto/l3-next-b1-rest2/l3ss-s2-1.json", 3000000, 1000005446),
        ("l3ss3-w4-off-1", "output/精灵试用/auto/l3ss3/l3ss3-w4-off-1.json", None, None),
        ("l3nr-b1-1", "output/精灵试用/auto/l3nr/l3nr-b1-1.json", 1000000, 1000004377),
        ("l3nr-b1-2", "output/精灵试用/auto/l3nr/l3nr-b1-2.json", 1000000, 1000005608),
        ("l3nr-b1-3", "output/精灵试用/auto/l3nr/l3nr-b1-3.json", 1000000, 1000003729)):
    SOURCES.append({
        "name": _name, "group": "新增", "source": None, "battle": 1,
        "inspection": _insp, "input": "output/sim/rebuilt/%s.json" % _name,
        "affix": 0, "code": None,
        "panels": _l3_panels(_atk, _life) if _atk else [],
        "note": "L3 精灵试用（白板 %s）" % ("300 万" if _atk == 3000000 else ("100 万" if _atk else "无")),
    })


def _l3_panels_at(team, atk, life):
    prefix = "%s:10001=" % team
    return [prefix + "超物攻=%d" % atk, prefix + "超魔攻=%d" % atk, prefix + "超物防=100000",
            prefix + "超魔防=100000", prefix + "生命=%d" % life]


# tags 17 场（第一阶段，白板 300 万；0a/a1/b1/c1/d1 等没有白板；e1/e2 只作重放数据，不作 S7/S8 定案证据）。
_TAGS17 = (
    ("l3tg-0a", "l3-next-b1-rest2", ()),
    ("l3tg-0b", "l3-next-b1-rest2", ((0, 3000000, 1000004150),)),
    ("l3tg-a1-1", "l3-next-b1-rest2", ()),
    ("l3tg-a1-2", "l3-next-b1-rest2", ()),
    ("l3tg-a2", "l3-next-b1-rest2", ((0, 3000000, 1000004410),)),
    ("l3tg-b1-1", "l3-next-b1-rest2", ()),
    ("l3tg-b1-2", "l3-next-b1-rest2", ()),
    ("l3tg-b2", "l3-next-b1-rest2", ((1, 3000000, 1000004248),)),
    ("l3tg-c1", "l3-next-b1-c1", ()),
    ("l3tg-c1-2", "l3-next-b1-rest2", ()),
    ("l3tg-c2", "l3-next-b1-rest2", ((0, 3000000, 1000004442),)),
    ("l3tg-d1-1", "l3-next-b1-rest2", ()),
    ("l3tg-d1-2", "l3-next-b1-rest2", ()),
    ("l3tg-d2", "l3-next-b1-rest2", ((0, 3000000, 1000005349),)),
    ("l3tg-e1-1", "l3-next-b1-rest2", ((1, 3000000, 1000003988),)),
    ("l3tg-e1-2", "l3-next-b1-rest2", ((1, 3000000, 1000004312),)),
    ("l3tg-e2", "l3-next-b1-rest2", ((0, 3000000, 1000004539), (1, 3000000, 1000004086))),
)
for _name, _dir, _wb in _TAGS17:
    SOURCES.append({
        "name": _name, "group": "新增", "source": None, "battle": 1,
        "inspection": "output/精灵试用/auto/%s/%s.json" % (_dir, _name),
        "input": "output/sim/rebuilt/%s.json" % _name,
        "affix": 0, "code": None,
        "panels": [p for _t, _a, _l in _wb for p in _l3_panels_at(_t, _a, _l)],
        "note": "L3-5 tags 重放（e1/e2 不作 S7/S8 定案证据；白板 300 万）",
    })
