"""试用回归的场次：(名称, 旧输入, 战报检查结果, 场次)。trial_regress.py 与 regen_trial_inputs.py 共用。"""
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
