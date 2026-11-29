# 奥奇传说 · 周五新精灵极简更新工作流（SOP）

> **配套 AI Skill**：[SKILL.md](../../.agents/skills/friday-update/SKILL.md)  
> 下周五直接对 AI 说 **「跑一下周五更新工作流」** 即可自动按本流程执行；也可以照本文命令行手动分步执行。

---

## 为什么这套流程能把「一整天」压到「15～30 分钟」

1. **止损分级**：不是每只新精灵都值得跑 0 误差精校——只有进排位/竞技场主流、且文案存在高危歧义的 1～2 只才上真机，其余用草案放行或通用解析兜底。
2. **只测歧义点**：真机只验证 1～3 个说不准的口径（加减/乘法、满血触发、基数归属、文案背离等），不重复测已覆盖的通用句型。
3. **周末实战倒逼**：冷门分支（如极罕见的阵亡触发支、高阈值支）周五不硬测，等周末排位真实战报重放真的暴露分叉再精准补修。
4. **重活全交给工具与底层执行**：拉资源、SWF diff、写插件 JSON、写单测、读战报判读都走脚本与 `dsh_dispatch.py`，人只做 **1 次拍板 + 最多 1 次启动跑批**。

---

## 流程图总览

```mermaid
flowchart LR
    S0["阶段 0\n备份旧图鉴 + 拉最新 SWF"] --> S1["阶段 1\n自动 diff 新精灵/词条/覆盖缺口"]
    S1 --> S2{"阶段 2\n3 分钟人工分级拍板"}
    S2 -->|"Tier 0: 不上场/已覆盖"| DONE0["直接跳过\n通用解析兜底"]
    S2 -->|"Tier 1: 常规新宠"| S3["阶段 3\nAI/DSH 写草案插件 + 单测\n(status: 待验证)"]
    S2 -->|"Tier 2: 主流核心 + 有歧义"| S3B["阶段 3\nAI/DSH 写草案 + 单测"]
    S3 --> DONE1["周五收工\n等待周末排位战报倒逼"]
    S3B --> S4["阶段 4\n仅针对歧义点跑 2~6 场真机\n自动判读升级 实战验证"]
    S4 --> DONE1
```

---

## 五步操作清单

### 阶段 0：备份上周基线 & 拉取最新官方资源（1 分钟）

```powershell
$week = Get-Date -Format "yyyy-MM-dd"
$wdir = "tmp/weekly/$week"
New-Item -ItemType Directory -Force -Path "$wdir/prev" | Out-Null
Copy-Item "output/lingchu.json" "$wdir/prev/lingchu.json" -ErrorAction SilentlyContinue
Copy-Item "output/lingchu-provenance.json" "$wdir/prev/lingchu-provenance.json" -ErrorAction SilentlyContinue

# 联网同步最新 SWF 并导出灵初技能表与召唤图鉴
python client_main.py
python summon_main.py
```

> **踩坑提醒**：不要用 `--offline-cache` 判断有没有新精灵；先跑 `client_main.py` 联网刷新后再比对。

---

### 阶段 1：全自动增量盘点（2 分钟）

```powershell
# 1. 列出本周新增灵初本体 + 背包有没有
python tools/newest_lingchu.py --since "$wdir/prev/lingchu.json" --roster output/roster.json --limit 10

# 2. 对比新旧 battleconfig SWF（路径见 prev 与当前 output/lingchu-provenance.json）
python tools/config_diff.py snapshot --battleconfig "<旧battleconfig.swf>" --label 上周 --all-tables --out "$wdir/snap-prev.json"
python tools/config_diff.py snapshot --battleconfig "<新battleconfig.swf>" --label 本周 --all-tables --out "$wdir/snap-curr.json"
python tools/config_diff.py diff --a "$wdir/snap-prev.json" --b "$wdir/snap-curr.json" --out "$wdir/config-diff"

# 3. 扫一遍当前未建模子句覆盖情况（只看本周新增/改动的 raceId）
python battle_sim_main.py coverage --lingchu output/lingchu.json --out "$wdir/coverage"
```

产出物：
- `$wdir/config-diff/config-diff.md`：本周新增/修订的技能文案、词条、状态名清单
- `$wdir/coverage/`：本周新宠的未建模子句缺口

---

### 阶段 2：3 分钟人工分级拍板（最省时间的一步）

看一眼 AI 整理的《本周增量与歧义清单》，给每只新精灵/新词条拍板档位：

| 档位 | 什么时候选 | 本周工作量 |
| :--- | :--- | :--- |
| **Tier 0（跳过）** | PVE 宠、低阶形态、不会上 PVP，或全都是已覆盖旧句型 | 0 分钟（不动手） |
| **Tier 1（草案放行）** | 可能会用，但没明显坑，先按文案上线跑着 | AI 自动写插件（标 `待验证`）+ 单测，**不打真机** |
| **Tier 2（定向精校）** | 进排位/竞技场主力，且存在高危歧义点 | 只针对圈出的 1～3 个歧义点打 2～6 场真机 |

#### 奥奇 7 大高频踩坑自查（决定要不要进 Tier 2）

1. **加减法还是乘法 / 上下限**：减伤、增伤、属性衰减是线性加减还是乘算？最低/最高停在哪？
2. **零值与免伤边界**：满血 `+0` 治疗算不算回血？盾吸收 `att=0` 或闪避算不算命中？
3. **数值基数归属**：盾/回血/固伤百分比按施法者自身（`owner`）还是目标基础生命/面板算？
4. **阵亡态与结算顺序**：死亡清不清标记？阵亡通灵/复活时先走插件还是先走处理器？
5. **文案与实机背离**：文案写的附加回血/清除/额外效果，实机可能没生效或条件更严。
6. **变身与回合末规则**：新变身是否归入 `TRANSFORMED_STATUSES`？通灵立即回合算不算完整回合结束？
7. **场景门控与镜像隔离**：是否吃 `[竞技专精]`（精灵试用不发）？镜像内战需不需要锁 `enemy_only`？

---

### 阶段 3：自动起草插件 & 跑通单测（挂后台）

- 由 AI 通过 `dsh_dispatch.py` 批量完成 Tier 1 + Tier 2 的插件 JSON 与单元测试：
  - 精灵插件放 `plugins/spirits/<品质>/<raceId>-<原名>.json`（遵循 [plugins/spirits/README.md](../../plugins/spirits/README.md)）
  - 词条插件放 `plugins/entries/<词条名>.json`
  - 未跑真机的一律标 `"status": "待验证"`
  - **原则上不改 `aoqi_sim/engine.py`**，优先纯插件落地
- 若本周没有 Tier 2，**到此即可收工**。

---

### 阶段 4：Tier 2 定向真机验证（按需，仅测歧义点）

```powershell
# 1. 先离线预检批次（无需管理员权限）
python tools/trial_auto/run_batch.py --batch "$wdir/trial-batch.json" --out "output/精灵试用/auto/verify-$week" --dry-run-resources

# 2. 预检通过后，在管理员 PowerShell 点一次启动（后台挂机跑完）
python tools/trial_auto/run_batch.py --batch "$wdir/trial-batch.json" --out "output/精灵试用/auto/verify-$week" --capture-stop battle_end --skip-battle
```

跑完后把 `output/精灵试用/auto/verify-$week/` 交给 AI / `dsh_dispatch.py` 判读：
- 只核对阶段 2 圈出的 1～3 个歧义点；
- 修完偏差后把对应插件升级为 `"status": "实战验证"`；
- 简明结论直接记进插件 `note`（或一页精简简报 `docs/research/$week-周五更新验证简报.md`）。

---

### 阶段 5：周末实战倒逼（替代周五提前穷举）

- 周末排位/竞技场榜单更新后，用已有 `arena_rank` + `web_main.py` 重放查看器回放实战战报；
- **实战中真正打出首分叉/伤害偏差的分支**再开单补测修复，实战没碰到的冷门分支继续保持 `待验证` 即可。
