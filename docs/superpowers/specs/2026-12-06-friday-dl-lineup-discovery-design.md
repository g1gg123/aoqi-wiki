# 计划 2：每周五新精灵深度学习阵容发现闭环设计

> **状态**：设计草案（待评审后拆分实现计划）  
> **日期**：2026-12-06  
> **前置依赖**：[计划 1：PVP 推荐系统升级为统一开源求解器架构](2026-12-06-pvp-open-source-solver-design.md)（特别是 `LineupGenome`、`OR-Tools CP-SAT` 约束采样与 `LineupScorer` 接口）  
> **集成目标**：无缝挂接至现有 [周五更新工作流](../../../.agents/skills/friday-update/SKILL.md)（作为阶段 4 之后的新增自动化阶段）

---

## 1. 目标与闭环全景

每周五官方更新后，你完成新精灵/新词条的数据同步与插件建模（现有 `friday-update` 阶段 0~4），系统需要**自动回答一个核心实战问题**：
> **「本周刚出的新精灵到底强不强？在我当前背包和当前排位/竞技场环境下，围绕它（或融入它）能组出哪几套最有统治力的强势阵容？」**

对照「**求解器出候选 → 模型打分 → 模拟器/实战验证 → 结果喂回模型**」的四步闭环，本项目具备两个得天独厚的工程条件：
1. **已有高保真本地战斗模拟器 (`aoqi_sim`) + 真实战报校准体系 (`weekend_feedback.py`)**：不必依赖纯手工真机打几百局攒样本，可以用离线多进程模拟器大规模生成监督数据，再用周末真实战报做纠偏。
2. **本机算力充裕**：**32 线程 CPU**（适合多进程跑 `aoqi_sim` 采集/验证） + **NVIDIA GeForce RTX 4080 Laptop GPU**（毫秒级批量推理、几分钟完成轻量神经网络增量微调）。

### 为什么不用参考图里的 `clip_vision.onnx`？
参考图里的 `clip_vision.onnx` 适用于「只能截图、没有底层结构化数据」的黑盒视觉方案。咱们仓库已经完整解析了官方 SWF 图鉴、技能数值、词条、面板、9 宫格站位与契约/英雄技结构——直接把**结构化数值 + 技能机制特征 + 9 宫格空间关系**送入神经网络，信息密度高两个数量级，推理速度更快，而且天然支持**未见过的新精灵零样本泛化（Zero-Shot）**。

---

## 2. 整体数据流与周五运行飞轮

```mermaid
flowchart LR
    subgraph Friday["每周五触发（紧接 friday-update 阶段 3/4）"]
        F0["新精灵数据 & 插件就绪<br/>lingchu.json + plugins/ + roster.json"]
        F1["特征抽取器<br/>提取新精灵面板/属性/机制词条向量"]
    end

    subgraph ColdStart["冷启动主动探测（约 5~10 分钟）"]
        P1["CP-SAT 强制含新精灵采样<br/>300~600 套多样合法阵"]
        P2["选 Top-20 锚点守阵<br/>32 线程模拟器快速跑批 (1~2 种子)"]
        P3["新精灵专属探针样本入库<br/>data/ml_datasets/friday_probe/"]
    end

    subgraph Train["RTX 4080 增量微调（约 2~5 分钟）"]
        M1["历史经验池 (时间衰减加权)<br/>+ 真实战报 (高权重)<br/>+ 本周探针样本 (高权重)"]
        M2["增量微调神经网络打分模型<br/>Set-Transformer (输出 μ, σ)"]
    end

    subgraph Discover["大范围搜索发现强势阵容（约 5~10 分钟）"]
        D1["计划 1 求解器 (pymoo / MAP-Elites)<br/>挂载 HybridScorer"]
        D2["模型毫秒级海选 10,000+ 候选<br/>UCB = μ + β·σ 选出 Top 60"]
        D3["aoqi_sim 高保真精评<br/>打全量环境池 / 重点守阵 + 独立 holdout"]
    end

    subgraph Feedback["产物输出 & 周末反哺"]
        O1["《本周新精灵强阵报告》<br/>Top-5 推荐阵 + AQ…LEGEND 代码<br/>+ 新精灵环境强度评级"]
        O2["周末实战采集<br/>weekend_feedback.py → 真实胜负喂回数据集"]
    end

    F0 --> F1 --> P1 --> P2 --> P3 --> M1
    M1 --> M2 --> D1
    D1 <--> D2
    D2 --> D3 --> O1
    D3 -->|"精评真实模拟结果回流"| M1
    O1 -.-> O2 -.->|"高权重纠偏样本"| M1
```

---

## 3. 核心难点破局：周五新精灵「零历史数据」冷启动

如果在模型里只把每只精灵编码成一个离散 `pet_id` Embedding，那么**每周五新出的精灵是一个从未见过的 OOV（Out-Of-Vocabulary）ID**，模型完全不知道它强不强、该站前排还是后排、怕什么克制。

因此本设计采用 **「属性/机制特征零样本泛化 + 主动学习探针蒸馏」** 双保险策略：

### 3.1 零样本泛化特征工程（`aoqi_sim/ml/features.py`）
每只精灵在任意一格都表示为**固定维度的结构化特征向量**（彻底摆脱对固定精灵 ID 的强依赖）：

| 特征组 | 维度估算 | 数据来源（全部现成可抽取） | 作用 |
| :--- | :---: | :--- | :--- |
| **基础面板（归一化）** | ~12 维 | `aoqi_sim/initial.py` + `roster.json`（攻/魔/防/魔防/血/速/暴击/格挡/闪避/命中/破击/极限战力） | 捕捉数值膨胀与先手/坦度定位 |
| **身份与品阶** | ~25 维 | 官方图鉴：系别（主/副属性 One-Hot）、职业（利爪/神盾/魔法/英雄/召唤等）、阶位（SP/灵初/神启等） | 捕捉属性克制与基础职业模板 |
| **机制词条多热向量** | ~48 维 | 扩展 `recommend_search.py` 的 `TAG_RULES` + `plugins/` 解析：驱散/净化、免控/霸体、反隐、破盾/真伤、禁疗、降魂/吸魂、复活/复生、锁血/免死、援护/嘲讽、连携/追击、偷气/控气、变身、护盾、群攻/穿排/切后排、领域/印记等 | **冷启动核心**：新精灵即便第一次出现，模型一看它的机制词条组合就能立刻类比历史同类核心 |
| **技能数值摘要** | ~12 维 | 解析技能倍率、攻击目标类型（单体/横排/纵列/全体/最低血）、气势消耗/初始气势、是否带英雄技/通灵技/元能技 | 区分爆发手、启动器、辅助工具人 |
| **9 宫格空间编码** | ~8 维 | `row (0..2)`, `depth (0..2)`, 是否前排/中排/后排、是否携带神使/绑定契约/召唤主、是否本队英雄技/通灵技授予者 | 刻画「站在哪一格」的站位战术意义 |
| **全局对局上下文** | ~24 维 | 场景类型（排位/经典/传奇）、排位防御之力 `buff_id`、双方阵型加成 `affix (0..9)`、双方开战总速度差 `speed_margin`、双方总战力差、先手归属 | 决定先手生死线与赛季 Buff 适配度 |

> **关键设计**：可选附加一个低维、带 Dropout（训练时 50% 概率置零）的 `species_id_residual` 嵌入，用于记住老精灵特有的奇异机制交互；而训练时频繁丢弃 ID 嵌入会逼迫神经网络**必须学会仅靠面板 + 机制词条 + 空间位置做出准确预测**，从而天然适配周五新精灵。

### 3.2 周五主动学习探针（Active Distillation，10 分钟快启）
拿到新精灵特征后，不直接盲信旧模型的 Zero-Shot 预测，而是立刻执行一次「低成本真跑探针」：
1. 用计划 1 的 **OR-Tools CP-SAT** 设置硬约束 `must_include_species=[new_race_id]`，结合现有主流核心，采样 **300~500 套结构多样的合法新精灵阵容**（涵盖不同站位、不同英雄技/通灵技搭配、不同先手速攻/续航流派）。
2. 在 **20 条代表性锚点守阵**上跑 1~2 颗随机种子（总计约 6,000~12,000 场内存仿真；32 线程机器约耗时 **5~8 分钟**）。
3. 将这批真实模拟胜负样本赋予**高采样权重**，和历史经验池一起在 RTX 4080 上做 **2~3 分钟增量微调**。
4. 微调后的模型瞬间掌握了「新精灵在当前引擎里的真实强度、最怕的克星、最搭的队友和最优站位」，随后驱动计划 1 求解器对上万套候选做大范围寻优。

---

## 4. 深度学习模型演进路线（三档渐进，杜绝过度设计）

遵循先立基线、再上深度、最后自博弈的严谨科研节奏，分三阶段演进：

### 阶段一（D2）：表格代理基线（LightGBM / CatBoost）
- **输入**：攻方聚合特征 + 守方聚合特征 + 对位差值（同排/同列属性克制矩阵、速度差、战力差、关键机制攻防匹配如「敌有回血 × 我有禁疗」）。
- **输出**：预测胜率 $\hat{p} \in [0, 1]$（训练多模型 Ensemble 给出不确定度方差 $\sigma$）。
- **为什么必须先做这一步**：1 天就能跑通全链路，用来验证特征工程有没有信息量、测出「排名相关性 Spearman $\rho$」和「Top-20 召回率」的硬基线。如果深度学习打不过 LightGBM 基线，绝不盲目上线。

### 阶段二（D3，主力推荐架构）：双边九宫格跨注意力网络（Symmetric Pairwise Set-Transformer）

专门针对奥奇传说「9 宫格 × 双边对阵」量身设计的轻量神经网络（参数量控制在 **1M ~ 5M**，RTX 4080 上单次 batch=1024 推理 < 5ms，增量微调 < 3 分钟）：

```mermaid
flowchart TD
    A["攻方 9 格单位特征<br/>(B, 9, D_unit)"] --> E1["共享 Unit Encoder MLP<br/>+ 9宫格位置编码"]
    B["守方 9 格单位特征<br/>(B, 9, D_unit)"] --> E2["共享 Unit Encoder MLP<br/>+ 9宫格位置编码"]
    C["全局上下文<br/>场景 · Buff · 速度差 · 阵型加成"] --> G["Context Encoder"]

    E1 --> SA1["攻方 Self-Attention (2层)<br/>学习队内配合/契约/前后排保护"]
    E2 --> SA2["守方 Self-Attention (2层)<br/>学习守阵体系结构"]

    SA1 --> CA["双向 Cross-Attention (2层)<br/>攻方每个格位关注守方对位威胁与克制关系"]
    SA2 --> CA

    CA --> Pool["Attention Pooling (攻/守全局表示)"]
    Pool --> Fusion["拼接融合 + Global Context"]
    G --> Fusion

    Fusion --> Head1["主预测头 (Ensemble / Evidential)<br/>预测胜率 μ + 不确定度 σ"]
    Fusion --> Head2["辅助预测头 (多任务正则)<br/>预测: 平均回合数 · 我方存活数 · 先手率"]
```

**架构亮点**：
- **共享权重 Unit Encoder**：同一只精灵出现在攻方或守方共用一套理解，样本效率翻倍。
- **Self-Attention + Cross-Attention**：天然建模「谁站谁后面护位」「谁和谁打连携」「我方反隐对位敌方隐身」等高阶交互，彻底突破手工特征的组合上限。
- **多任务辅助头（Multi-Task Learning）**：同时预测「胜率、回合数、存活数、先手率」，大幅降低过拟合，且能直接拼出近似 `rank_score`。
- **不确定度估计（Deep Ensemble，如 5 个独立随机初始化的轻量模型）**：
  - 推理时输出均值 $\mu$ 和标准差 $\sigma$；
  - 交给计划 1 求解器的评分采用 **UCB（Upper Confidence Bound）**：$\text{score} = \mu + \beta \cdot \sigma$。
  - **价值巨大**：模型「不确定」的新奇阵容（高 $\sigma$）也会被送进 `aoqi_sim` 真跑验证，再把结果喂回训练，形成教科书级的**贝叶斯主动探索闭环**，防止模型陷入盲目保守。

### 阶段三（D4，进阶）：新环境攻防自博弈（Self-Play / AlphaMeta）
当单一固定守阵池不够用时（例如周五新精灵不仅强在进攻，还会迅速改变周末排位守阵格局）：
- 维护一个 **Meta League（环境联赛池）**：包含历史真实主流守阵 + 上一轮发现的最强新精灵阵（攻/守互换）。
- 每轮用求解器 + 深度学习模型搜出「打当前联赛池胜率最高的新阵 $L_{t+1}$」，验证通过后把 $L_{t+1}$ 也加入对手池，迭代 3~5 轮（近似 PSRO / 虚构自博弈思想）。
- 最终输出**近似纳什均衡的「攻防双优强势阵容」**——不仅能打上周的老守阵，还能预判并反制别人用本周新精灵摆出的守阵。

---

## 5. 数据飞轮与防偏差机制（把结果喂回去）

### 5.1 统一经验池设计（`data/ml_datasets/`，加入 `.gitignore` 或定期归档）
使用列式存储 **Parquet**（`pyarrow`），按周分区落盘，每条记录代表一次 `(攻阵, 守阵, 场景)` 的汇总仿真或真实战报：

```text
data/ml_datasets/
  schema_version.json
  sim_rollouts/          # 计划 1 求解器 & recommend_attack/sweep 运行时自动沉淀
    2026-12-W1.parquet
  friday_probes/         # 每周五新精灵主动探测产生的样本
    2026-12-06-probe.parquet
  real_pvp/              # 从 weekend_feedback / data/pvp_benchmarks 导入的真实战报
    real_battles.parquet
```

每条记录包含：`attacker_code`、`defender_hash`、`defender_json_ref`、`scene`、`buff_id`、`seeds_count`、`win_rate`、`avg_rounds`、`avg_alive`、`first_side_rate`、`runaway_rate`、`unsupported_avg`、`source_type (sim|probe|real)`、`sim_engine_version`、`timestamp`。

### 5.2 样本加权与防偏差铁律
1. **三类样本加权**：
   - `real_pvp`（真实玩家战报）：最高权重（如 `5.0x`），并且仅把与实机校准一致的样本作为锚点，防止模型学偏。
   - `friday_probe`（本周新精灵探针）：高权重（如 `3.0x`），保证增量微调迅速吸收新机制。
   - `sim_rollouts`（历史模拟样本）：基础权重 `1.0x`，按周数指数衰减（如每周 ×0.85），机制大改的精灵旧样本自动打折。
2. **防模拟器漏洞污染（极其重要）**：
   - 凡是触发 `runaway_rate > 0`（单回合出手 >5 次）或 `unsupported_avg` 过高的模拟样本，**禁止当作高胜率正样本喂入训练集**，避免深度学习模型专门去「学会卡模拟器 Bug 刷分」。
3. **数据泄露隔离**：
   - 训练/验证集划分严格按 **守阵分组（GroupKFold by defender）** 或 **时间切分（历史周训、本周验证）**，严禁同一对 `(攻阵, 守阵)` 的不同随机种子同时出现在训练集和测试集。

---

## 6. 与现有「周五更新工作流」的无缝集成

在现有 [.agents/skills/friday-update/SKILL.md](../../../.agents/skills/friday-update/SKILL.md) 的阶段 4 之后，新增 **阶段 4.5：新精灵强势阵容自动发现（全自动，约 15~25 分钟，无人值守）**：

```powershell
# 1. 一键运行周五新精灵探针 + 增量微调 + 求解器寻优
.venv-solver\Scripts\python.exe tools/friday_discover.py `
  --week 2026-12-06 `
  --new-species 7788 7789 `
  --mode ranked `
  --roster output/roster.json `
  --capture-dir capture `
  --out tmp/weekly/2026-12-06/discover
```

### 自动输出产物（`tmp/weekly/<week>/discover/`）
1. **`report.md`（人读一页纸强阵简报）**：
   - **新精灵环境评级**：单卡融入现有体系的边际胜率增益（带新精灵 vs 不带新精灵的对照差值）；
   - **Top 5 推荐阵容**：可直接复制进游戏的 `AQ…LEGEND` 阵型代码、面向全量守阵池的加权通吃率与 Wilson 95% 区间、最克/最怕守阵列表、养成差距提示（复用 `recommend_jobs.analyze_build_gaps`）；
   - **互补阵容包（2~3 套）**：不同节奏/流派的替补方案；
   - **红线声明**：原样标注模拟参考与养成不自动同步提示。
2. **`candidates.json`**：结构化报告，可直接导入 Web UI 查看与单场回放。
3. **更新后的模型权重**：保存到 `models/surrogate/latest.pt`（记录版本号与验证集 Spearman $\rho$，若微调后验证集指标退步则自动回滚，绝不覆盖好模型）。

### 周末反哺闭环
周末打完排位/竞技场后，照常运行 `python tools/weekend_feedback.py run`：
- 真实战报同步入 `data/ml_datasets/real_pvp/`；
- 自动核验「周五深度学习推荐的强阵」在实战中的真实胜率偏差，并在下周一/下周五训练时作为高权重样本喂回模型。

---

## 7. 代码目录规划与分期实施路线图

### 7.1 新增代码目录与 C 盘空间硬性约束

> **硬性约束（C 盘空间保护）**：实施 D1–D4 全过程严禁大量占用 C 盘空间（单次任务 C 盘新增占用不得超过 **500 MB**）：
> 1. **重型环境放 `D:\aoqi-envs\`**：PyTorch (CUDA) / LightGBM 等深度学习虚拟环境统一建在 **`D:\aoqi-envs\aoqi-dl`**（位于 D 盘且在 `d:\aoqi-wiki` 之外，避开 `d:\aoqi-wiki` 的 Low Mandatory Level ACL 导致 `ctypes` 失败的问题，同时保证 C 盘 0 增长）。
> 2. **禁止在 C 盘留缓存**：安装依赖一律使用 `pip install --no-cache-dir`（或将 `PIP_CACHE_DIR`、`TORCH_HOME`、`HF_HOME`、`TMP`/`TEMP` 显式指向 `D:\aoqi-envs\.cache`），装完后不保留 2~3 GB 的 wheel 缓存。
> 3. **数据与权重全部落 D 盘并控上限**：经验池 `data/ml_datasets/`（Parquet 压缩存储）、模型权重 `models/`（仅保留 `latest.pt` 与 1 份回滚备份，自动清理旧检查点）与中间产物全部位于 `d:\aoqi-wiki\`（D 盘），禁止往 C 盘用户目录写大文件。

```text
aoqi_sim/
  ml/
    __init__.py
    features.py            # 静态图鉴 + 插件词条 + 9宫格特征提取器（零样本泛化核心）
    dataset.py             # Parquet 经验池读写、版本衰减、去刷分过滤、按守阵切分
    baseline_gbdt.py       # 阶段一：LightGBM/CatBoost 表格代理基线
    model_transformer.py   # 阶段二：PyTorch 双边九宫格 Set-Transformer + Ensemble
    trainer.py             # RTX 4080 训练/增量微调、验证集门控与自动回滚
    surrogate_scorer.py    # 实现计划 1 的 LineupScorer 接口 (SurrogateScorer / HybridScorer)
    friday_pipeline.py     # 周五一键探测 → 微调 → 寻优 → 报告编排
    self_play.py           # 阶段三：Meta League 攻防自博弈演进
tools/
  ml_collect.py            # 离线批量跑模拟器攒冷启动初始数据集
  ml_train.py              # 训练/评估代理模型并输出指标报告
  friday_discover.py       # 周五新精灵强阵自动发现一键入口
models/                    # .gitignore（本地模型权重与版本元数据）
data/ml_datasets/          # .gitignore（本地 Parquet 经验池）
```

### 7.2 分期里程碑与硬验收指标

| 阶段 | 核心任务 | 硬验收指标（全部通过才进下一阶段） |
| :--- | :--- | :--- |
| **D1：特征与初始经验池**（3~4 天） | 完成 `features.py`、`dataset.py`、`ml_collect.py`；利用现有 184 条守阵 + 计划 1 CP-SAT 采样，夜间离线跑 2~5 万场内存仿真建立初始冷启动训练集 | 1. 特征提取对全量灵初图鉴无报错、无 NaN；<br>2. 剔除新精灵 ID 后特征向量仍可区分主流定位；<br>3. 初始数据集 ≥ 20,000 条有效对局样本，零 `runaway` 污染。 |
| **D2：GBDT 代理基线 + `HybridScorer` 闭环**（3 天） | 实现 `baseline_gbdt.py` 与 `surrogate_scorer.py`，挂载进计划 1 的 `pymoo` 求解器跑通「模型筛 → 模拟器精评」闭环 | 1. 留出守阵测试集上，预测胜率与模拟真值的 **Spearman 秩相关 $\rho \ge 0.70$**；<br>2. Top-20 候选召回率（真强阵被模型排进前 15% 的比例）**$\ge 80\%$**；<br>3. 同等最终胜率下，求解器总耗时较纯 `SimulatorScorer` 缩短 **≥ 40%**。 |
| **D3：PyTorch Set-Transformer + RTX 4080 训练 & 主动学习**（5~7 天） | 实现 `model_transformer.py`、`trainer.py`（5 模型 Deep Ensemble + UCB 探索 + 增量微调） | 1. 在相同留出测试集上，Spearman $\rho$ 与 Top-20 召回率**严格超越 D2 基线**（目标 $\rho \ge 0.80$）；<br>2. **模拟「历史周五回测」**（人为抹掉某只已上线新核心的全部历史样本，当作全新未知精灵走冷启动探针 + 微调）：能在 20 分钟内自动发现包含该核心的高胜率强阵，且 holdout 胜率显著优于无模型纯随机采样；<br>3. RTX 4080 增量微调耗时 **≤ 5 分钟**。 |
| **D4：周五一键工作流集成 + 自博弈探索**（4~5 天） | 实现 `friday_discover.py`、`self_play.py`；挂接 `friday-update/SKILL.md` 与 `weekend_feedback.py` 真实战报回流 | 1. 端到端一键跑完「新精灵探针 → 微调 → 求解器寻优 → 生成 `report.md` + `AQ…LEGEND` 代码」，全流程无人值守 **≤ 30 分钟**；<br>2. 连续 2 个真实周五实战检验，推荐阵容经玩家周末实战验证并反哺数据集，模型校准误差不退步。 |

---

## 8. 风险清单与对策

| 风险 | 表现 | 缓解对策 |
| :--- | :--- | :--- |
| **模拟器与真机存在机制偏差** | 深度学习把某只未精校新精灵的「模拟器假强势机制」放大成假 T0 阵 | 1. 优先对 `friday-update` 的 Tier 2 核心做最小真机校验后再跑发现；<br>2. `report.md` 显式标出阵容里包含的 `"status": "待验证"` 插件清单，提醒用户先试用再投入资源；<br>3. 周末真实战报高权重回流持续纠偏。 |
| **模型过拟合旧环境** | 周五微调后只认老牌霸主，新精灵无论怎么改都被压低分 | 1. 探针阶段强制 `must_include_species` 保证正负样本均衡；<br>2. UCB 探索项 $\mu + \beta \sigma$ 保底把高不确定度新阵送去真跑模拟器；<br>3. 训练时对 `species_id` 施加高 Dropout，迫使模型依赖机制词条泛化。 |
| **新精灵插件刚写完还没进背包** | 周五玩家想先评估「值不值得抽/养」，此时 `roster.json` 里还没有该精灵 | 求解器与特征提取器支持 `--virtual-species <raceId>`（按满配白板/账号平均养成水准构造虚拟满配实例），实现**「先算强不强，再决定抽不抽」**。 |
| **单卡/多卡组合爆炸导致探针时间超标** | 周五一次出 3~4 只新精灵，逐只跑探针耗时太长 | 按 `friday-update` 阶段 2 的分级结果，**只对 Tier 1 / Tier 2 的 PVP 新精灵触发发现流程**（跳过 PVE 工具宠），并支持多只新精灵合并在同一批探针里联合采样。 |
