"""试用回归的场次：(名称, 旧输入, 战报检查结果, 场次)。trial_regress.py 与 regen_trial_inputs.py 共用。

「新增」组由 tools/trial_rebuild_sources.py 的 SOURCES 提供（2026-10-18 重建规格第二步）：
原来的 89 场里有 13 场能从幸存战报重建（基线），另有 28 份幸存战报原来不在回归里（新增）。
"""
try:                                        # 作为 tools.xxx 导入时走包内相对导入
    from .trial_rebuild_sources import SOURCES as REBUILD_SOURCES
except ImportError:                         # 作为顶层模块导入时（tools 目录已在 sys.path 上）
    from trial_rebuild_sources import SOURCES as REBUILD_SOURCES

CASES = []
for n in range(1, 12):
    CASES.append(("t3-%d" % n, "output/sim/t3/in-%d.json" % n, "output/battle/trial-3/battle-inspection.json", n))
for n in range(1, 7):
    CASES.append(("t4-%d" % n, "output/sim/t4/in-%d.json" % n, "output/battle/trial-4/battle-inspection.json", n))
for trial, count in ((11, 8), (12, 8), (13, 1), (14, 4), (15, 2), (16, 2), (17, 3), (18, 4), (19, 3), (21, 11)):
    for n in range(1, count + 1):
        CASES.append(("trial-%d-%d" % (trial, n), "output/sim/trial-%d/in-%d.json" % (trial, n),
                      "output/battle/trial-%d/battle-inspection.json" % trial, n))
for name in ("anmoyan", "siling", "weilai"):
    base = "output/精灵试用/10-05/inspect-%s" % name
    CASES.append(("10-05-" + name, base + "/input.json", base + "/battle-inspection.json", 1))
# trial-28（2026-10-07 免疫与闪避实验）：A 玄皇[免疫之力]分档、B 女帝+玄皇、C 法纳斯+月影王+冥皇、D 加末炎与弥梦离（强化之力按 440）
for tag in ("A", "b", "c", "d"):
    CASES.append(("trial-28-" + tag, "output/sim/trial-28/in-%s.json" % tag,
                  "output/battle/trial-28-%s/battle-inspection.json" % tag, 1))
# trial-29（月影王单只对白板 + 龙尊/王者）、trial-30（月影王 + 法纳斯，再加契约冥皇）：校准[闪避灵力]扣减（强化之力按 440）
for tag in ("qycy", "wzmm"):
    CASES.append(("trial-29-" + tag, "output/sim/trial-29/in-%s.json" % tag,
                  "output/battle/trial-29-%s/battle-inspection.json" % tag, 1))
for tag in ("yyw+fns-vs-wzmm", "yyw+fns+ng-vs-wzmm"):
    CASES.append(("trial-30-" + tag, "output/sim/trial-30/in-%s.json" % tag,
                  "output/battle/trial-30-%s/battle-inspection.json" % tag, 1))
# trial-31：末炎 + 法纳斯 + 月影王（不带契约）+ 弥梦离，对白板 + 王者；确认[闪避灵力]「换边才扣」
CASES.append(("trial-31-nocontract", "output/sim/trial-31/in-nocontract.json",
              "output/battle/trial-31-nocontract/battle-inspection.json", 1))
# trial-32（2026-10-07 昆仑/无敌/伏妖之力）：A 伏妖 7115 单只、A2 伏妖 7123 单只、B1/B2 法纳斯 + 伏妖（无阵型代码，
# 输入里手工指定生效通灵技：B1 法纳斯、B2 伏妖）、C1 昆仑 1 对 2、C2 昆仑 2 对 2、D 无敌 6821 + 5 只对敌方 6 只
for tag, insp, n in (("A", "kwf-172725", 1), ("A2", "kwf-172725", 2), ("B1", "kwf-172725", 3),
                     ("B2", "kwf-172725", 4), ("C1", "kwf-173022", 1), ("C2", "kwf-173022", 2),
                     ("D", "kwf-173604", 1)):
    CASES.append(("trial-32-" + tag, "output/sim/trial-32/in-%s.json" % tag,
                  "output/battle/%s/battle-inspection.json" % insp, n))
# trial-33（2026-10-08 奇迹队打白板）：奇迹五王 + 蜜蕊可 7282 + 昆仑，对白板（四项超属性各 10 万，无阵型代码）；
# 校验[奇迹连打]分段、额外效果次数与各段倍率
CASES.append(("trial-33-miracle", "output/sim/trial-33/in-miracle.json",
              "output/battle/trial-33-miracle/battle-inspection.json", 1))
# trial-35（2026-10-09 异灵与克隆体面板，抓包端口 8001）：1～2 秩序单只打白板（四项防御 10 万）、3 同上白板防御 300 万、
# 4 以撒克隆盖西瑞（魔法）、5 以撒克隆阿特拉斯（物理）、6 秩序 + 昆仑打白板；均不选英雄技
for n in range(1, 7):
    CASES.append(("trial-35-%d" % n, "output/sim/trial-35/in-%d.json" % n,
                  "output/battle/trial-35/battle-inspection.json", n))

# 「新增」场次（2026-10-18 重建规格第二步）：原不在回归里、本次从幸存战报补进来的 28 场。
# 名称与三个路径都取自 tools/trial_rebuild_sources.py 的 SOURCES（group == "新增"），顺序同清单；
# 它们没有旧基线，重建后的输入在 output/sim/rebuilt/ 下。原 89 场里数据丢失的场次仍留在上面的 CASES 里，
# 由 trial_regress.py / regen_trial_inputs.py 的 --skip-missing 跳过（不写进 summary.json）。
for _entry in REBUILD_SOURCES:
    if _entry.get("group") == "新增":
        CASES.append((_entry["name"], _entry["input"], _entry["inspection"], _entry["battle"]))

# 试用时手动卸下的养成插件：`{场次名: ["阵营:单位ID=-插件ID", ...]}`，与 `--unit-plugin` 同一写法。
# tools/regen_trial_inputs.py 生成每场时把这些项追加成 `--unit-plugin`（放进 base_args，第一次装配就带上），
# 与 `_plugin_args` 算出的手工插件参数合并去重；冲突时以本表为准并打印提示。
#
# 依据（用户 2026-10-16 确认）：试用时冥皇（0:3285）和末炎（0:3306）都手动卸了诛敌不息；
# 输入按养成模板 5 自动给它们装了 `星神:诛敌不息`，这是多装的。
# 同档实际值完全重复，没有随机（trial-28-c 31 击 3 个不同值、trial-28-d 冥皇 9 击 3 个值、
# trial-30-yyw+fns+ng-vs-wzmm 36 击 3 个值、trial-28-d 末炎 1 击、trial-31-nocontract 末炎 7 击 3 个值，
# 每个「技能 + 气势 + 暴击」档内取值唯一），与「诛敌不息是每次攻击各自取值的随机增伤」不符。
#
# 收录范围：trial-28-*、trial-29-*、trial-30-*、trial-31-* 里这两个单位**实际存在且装了诛敌不息**的场次，
# 由脚本逐场扫描旧输入得出（不是凭记忆）：trial-28-c 的 0:3285；trial-28-d 的 0:3285 与 0:3306；
# trial-30-yyw+fns+ng-vs-wzmm 的 0:3285；trial-31-nocontract 的 0:3306。
# trial-29-* 与 trial-30-yyw+fns-vs-wzmm 没有这两个单位；trial-28-A、trial-28-b 也没有。
#
# 不收录：trial-11-4 的末炎（0:3306）同样装了诛敌不息、同档实际值也重复，但用户这次只确认了
# trial-28～31，所以留在这里不动。
TRIAL_PLUGIN_OVERRIDES = {
    # 用户 2026-10-16 确认试用时卸下诛敌不息；同档实际值完全重复，没有随机
    "trial-28-c": ["0:3285=-星神:诛敌不息"],
    # 用户 2026-10-16 确认试用时卸下诛敌不息；冥皇 9 击 3 个值、末炎 1 击，同档取值唯一
    "trial-28-d": ["0:3285=-星神:诛敌不息", "0:3306=-星神:诛敌不息"],
    # 用户 2026-10-16 确认试用时卸下诛敌不息；冥皇 36 击 3 个值，同档取值唯一
    "trial-30-yyw+fns+ng-vs-wzmm": ["0:3285=-星神:诛敌不息"],
    # 用户 2026-10-16 确认试用时卸下诛敌不息；末炎 7 击 3 个值，同档取值唯一
    "trial-31-nocontract": ["0:3306=-星神:诛敌不息"],
}

# 白板精英（raceId 166645、单位 1:10001）的面板：由 tools/whiteboard_panel_probe.py 逐场探测确定，
# tools/regen_trial_inputs.py 生成时合并进旧输入的 unit_panels（同一 uid 的字段以这里为准，
# 其他 uid 原样保留）。每项五个字段：超物攻/超魔攻/超物防/超魔防/生命。
# 只收探测「已定」的场次（外加规格固定防御的 10-05 两场）；探测「未定」的场次
# trial-32-D（以及在 2026-10-16-mh-probe 之前的 trial-28-c、trial-28-d、
# trial-30-yyw+fns+ng-vs-wzmm）一律不写，宁可留空也不猜值。
# trial-33-miracle 例外：奇迹队的探测随旧输入一起丢了，四项超属性按奇迹五王机制规格写死 10 万、
# 生命取战报开战生命（2026-10-18 重建规格第二步），不是探测选出来的。
# 探测记录：output/regress/2026-10-16-wb-probe/whiteboard-probe.md 与
# output/regress/2026-10-16-mh-probe/whiteboard-probe.md（后者是修正冥皇与末炎的诛敌不息、
# 月影王给契约的固伤提升只 1 次出手之后重跑的，trial-28-c/28-d/30-ng 三场因此转为「已定」）。
WHITEBOARD_PANELS = {
    # 攻击：白板出伤 5181×48；防御：规格固定 300 万（我方打白板恒为核心 1：854001/854002、1320003），
    # 探测没唯一选中（200 万、300 万 的「含区间」都是 76/76：攻击不高于防御时核心取 1，数据分不出来）
    "10-05-siling": {"超物攻": 100000, "超魔攻": 100000, "超物防": 3000000, "超魔防": 3000000,
                     "生命": 1000005446},
    # 攻击：白板出伤 5181×36；防御：规格固定 300 万（同上），探测没唯一选中
    # （100 万、200 万、300 万 的「含区间」都是 76/76）
    "10-05-anmoyan": {"超物攻": 100000, "超魔攻": 100000, "超物防": 3000000, "超魔防": 3000000,
                      "生命": 1000004021},
    # 攻击：白板出伤 5181×27；防御：探测 10 万 含区间 101/101
    "trial-28-b": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                   "生命": 1000003988},
    # 攻击：无出伤样本，按实验单默认 10 万（白板这一场打不动对面，战报没有掉血）；防御：探测 10 万 含区间 33/33
    "trial-29-qycy": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                      "生命": 1000005576},
    # 攻击：无出伤样本，按实验单默认 10 万；防御：探测 10 万 含区间 5/5
    "trial-29-wzmm": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                      "生命": 1000004345},
    # 攻击：无出伤样本，按实验单默认 10 万；防御：探测 10 万 含区间 84/84
    "trial-30-yyw+fns-vs-wzmm": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000,
                                 "超魔防": 100000, "生命": 1000004539},
    # 攻击：无出伤样本，按实验单默认 10 万；防御：探测 10 万 含区间 75/75 = 100.0%
    # （2026-10-16-mh-probe 重跑：卸掉冥皇的诛敌不息 + 月影王的固伤提升只 1 次出手之后，
    #   本场从「未定」转为「已定」；此前 44/75 是因为 31 击全被判成 0.85 倍）
    "trial-28-c": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                   "生命": 1000005349},
    # 攻击：无出伤样本，按实验单默认 10 万；防御：探测 10 万 含区间 32/32 = 100.0%
    # （同上重跑；此前 22/32）
    "trial-28-d": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                   "生命": 1000004345},
    # 攻击：无出伤样本，按实验单默认 10 万；防御：探测 10 万 含区间 92/92 = 100.0%
    # （同上重跑；此前 56/92）
    "trial-30-yyw+fns+ng-vs-wzmm": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000,
                                    "超魔防": 100000, "生命": 1000004474},
    # 攻击：白板出伤 5181×1；防御：探测 10 万 含区间 87/94
    "trial-31-nocontract": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                            "生命": 1000005252},
    # 攻击：白板出伤 5181×44；防御：探测 10 万 含区间 76/76
    "trial-32-A": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                   "生命": 1000003632},
    # 攻击：白板出伤 5181×41；防御：探测 10 万 含区间 76/76
    "trial-32-A2": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                    "生命": 1000005544},
    # 攻击：无出伤样本，按实验单默认 10 万；防御：探测 10 万 含区间 111/111
    "trial-32-B1": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                    "生命": 1000005414},
    # 攻击：无出伤样本，按实验单默认 10 万；防御：探测 10 万 含区间 101/101
    "trial-32-B2": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                    "生命": 1000005446},
    # 攻击：白板出伤 5181×4；防御：探测 10 万 含区间 113/113（逐点 0：对面有随机增伤，落区间内）
    "trial-32-C1": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                    "生命": 1000005544},
    # 攻击：白板出伤 5181×20；防御：探测 10 万 含区间 76/76
    "trial-32-C2": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                    "生命": 1000004474},
    # 攻击与防御：奇迹五王机制规格写明白板四项超属性各 10 万；
    # 生命取战报开战生命（2026-10-18 重建规格第二步：清单里 panels 为空，四项攻防与生命都由此表提供）
    "trial-33-miracle": {"超物攻": 100000, "超魔攻": 100000, "超物防": 100000, "超魔防": 100000,
                         "生命": 1000005576},
}
