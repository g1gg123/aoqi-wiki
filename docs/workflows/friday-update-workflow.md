# 奥奇传说 · 周五新精灵极简更新工作流（SOP）

> **配套 AI Skill**：[SKILL.md](../../.agents/skills/friday-update/SKILL.md)  
> 下周五直接对 AI 说 **「跑一下周五更新工作流」** 即可自动按本流程执行；也可以照本文命令行手动分步执行。

---

## 为什么这套流程能把「一整天」压到「15～30 分钟」

1. **止损分级**：不是每只新精灵都值得跑 0 误差精校——只有进排位/竞技场主流、且文案存在高危歧义的 1～2 只才上真机，其余用草案放行或通用解析兜底。
2. **只测歧义点**：真机只验证 1～3 个说不准的口径（加减/乘法、满血触发、基数归属、文案背离等），不重复测已覆盖的通用句型。
3. **周末实战反哺**：冷门分支（如极罕见的阵亡触发支、高阈值支）周五不硬测，等周末排位真实战报重放真的暴露分叉再精准补修；`tools/weekend_feedback.py`（`status` / `live` / `run`）把这条闭环自动化。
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
    DONE1 --> S5["阶段 5\n周末实战反哺\nstatus → live → run\n产出《下周修复单》"]
    S5 --> S3
```

---

## 六步操作清单（阶段 0～5）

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

### 阶段 5：周末实战反哺（替代周五提前穷举，已自动化）

> 一句话：**周五不穷举，周末用真实战报倒逼**。三个命令构成完整闭环，产物全部落在
> `%TEMP%\aoqi_weekend_feedback\` 下，不污染 git 仓库。

#### 5.1 开打前/打完后先做离线体检（秒级，不跑模拟）

```powershell
python tools/weekend_feedback.py status
```

输出：实采总场次、按场景分布（arena / rank / legend）、`calibration_ready` vs `calibration_blocked`
与未同步差值，以及**每条阻塞记录的具体缺失字段 + 可执行补录建议**：

- 缺 `attacker_formation_code` → 给出 `air_pvp_export.py backfill-code --record <key>` 模板；
- 缺 `defender` → 提示先在游戏里查看该对手守阵（`16_24_F` / `16_6_2`）再重新导入，
  或补 `--defender-json`；同时给出 `lookup-defender --record <key>` 回查命令；
- 缺 `scene` / `actual_winner` → 给出 `--scene` 重导入 / `reparse` 命令。

`--json` 可拿机器可读版本（同一份 `bench_status()` 的返回值）。

#### 5.2 周末开打时挂机采集（可选）

```powershell
python tools/weekend_feedback.py live --poll 1.0
```

等价于 `python tools/air_pvp_export.py live`（参数原样透传），启动与退出都会提示「打完后跑 run」。
不想用包装入口时直接跑 `air_pvp_export.py live` 也一样。

#### 5.3 一键跑完整闭环，产出《下周修复单》

```powershell
python tools/weekend_feedback.py run
```

四步串联（每一步都幂等）：

1. `air_pvp_export.py sync-calibration` 增量同步就绪样本（`--no-sync` 可跳过）；
2. `pvp_calibration.py eval --run-sim --seeds 0,1,…,9` 与 `pvp_calibration.py diagnose --run-sim`，
   产出 `eval.json` / `eval.md` / `diagnose.json` / `diagnose.md`；
3. 与基线快照比对：样本数、判对率、Brier、**新增错判场 / 翻盘判对场 / 持续错判场**；
   基线优先取 `--baseline <old_eval.json>`，否则取 `--history-dir` 里最近一次快照（本工具写出的
   `baseline.json`，带错判场清单）；
4. 生成 `summary.json` 与 **`next_week_fix_sheet.md`（下周修复单草稿）**。

默认产物目录 `%TEMP%\aoqi_weekend_feedback\<YYYYMMDD-HHMMSS>`；常用参数：

```powershell
python tools/weekend_feedback.py run --no-sync --seeds 0,1,2,3,4,5,6,7,8,9 --min-samples 20
python tools/weekend_feedback.py run --baseline "C:\somewhere\eval.json" --out-dir "D:\tmp\feedback"
```

《下周修复单》包含四块：

1. **校准门禁状态**：场次是否 ≥ 20、判对率是否达到 `85%–90%`、Brier 读数，以及
   「攻阵推荐 UI 只展示 Wilson 95% 区间 + 相对排序、不承诺真实胜率」的口径提示；
2. **错判场清单**：sample_id 与实采 `record_key` 对照、场景、对手、实际胜方、预测胜率、
   诊断归因摘要，并按新增 / 翻盘 / 持续三档分类；
3. **阻塞样本补录清单**：逐条缺失字段 + 采集侧原因 + 可执行命令；
4. **下一周推荐行动**：先补齐阻塞样本 → 持续错判场优先定性 → 新增错判场做法医 → 修完复跑。

#### 5.4 修复与回归

- 只对**实战中真实触发并导致偏差**的机制开单补测修复；实战没碰到的冷门分支继续保持 `待验证`。
- 修完机制后再跑一次 `python tools/weekend_feedback.py run`，确认判对率不退步、Brier 不上升；
  两次快照会自动对比，新增/翻盘/持续三档一目了然。
- 需要看逐条重放细节时，仍用 `web_main.py`（`#/trial-replay`、`#/arena`）配合诊断视图。
