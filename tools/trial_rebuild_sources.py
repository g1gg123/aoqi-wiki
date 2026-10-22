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
