"""试用回归的 66 场：(名称, 旧输入, 战报检查结果, 场次)。trial_regress.py 与 regen_trial_inputs.py 共用。"""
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
