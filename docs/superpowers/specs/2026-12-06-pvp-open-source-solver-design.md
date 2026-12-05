# 计划 1：PVP 推荐系统升级为统一开源求解器架构设计

> **状态**：设计草案（待评审后拆分实现计划）  
> **日期**：2026-12-06  
> **适用范围**：单守阵破阵推荐（替代/升级 `aoqi_sim/recommend_search.py`） + 环境守阵池通用强阵寻优（升级 `aoqi_sim/recommend_sweep.py`）  
> **关联文档**：[计划 2：每周五新精灵深度学习阵容发现闭环](2026-12-06-friday-dl-lineup-discovery-design.md)

---

## 1. 背景与现状诊断

### 1.1 现有推荐算法回顾
当前仓库的 PVP 推荐系统由 [recommend.py](../../../aoqi_sim/recommend.py)、[recommend_candidates.py](../../../aoqi_sim/recommend_candidates.py)、[recommend_search.py](../../../aoqi_sim/recommend_search.py)、[recommend_eval.py](../../../aoqi_sim/recommend_eval.py) 和 [recommend_sweep.py](../../../aoqi_sim/recommend_sweep.py) 组成，采用**模板库驱动 + 7 算子手写启发式局部搜索 + 多进程蒙特卡洛仿真**的路线：
- **单守阵模式**（`recommend.py`）：从本人代码、历史守阵迁移（约 184 条）、历史战报胜阵生成初始候选，再用 7 个手写变异算子（`position_swap`、`counter_sub`、`skill_switch`、`crossover`、`affix_switch`、`speed_boost`、`hero_guard`）在精英的 1~2 步邻域里做局部爬山。
- **扫榜模式**（`recommend_sweep.py`）：只从现有模板库里选出候选，对 184 条守阵库做批量评估打分，**尚不具备面向整个守阵池的自动搜索/寻优能力**。

### 1.2 核心痛点
1. **搜索空间被历史模板锁死**：局部搜索只在旧模板的 1~2 步变异邻域内游走。面对周五刚上线的新精灵、或高难特化守阵（如排位 `buff_id=26 繁花成阵`），如果模板库里没有接近的骨架，很难跨过局部最优从零拼出全新克制阵。
2. **规则约束与搜索逻辑强耦合**：合法性规则散落在 `lineup._validate_decoded_formation`、`REPAIR_ORDER` 降级修补、以及各个算子的手写过滤里，导致大量搜索预算浪费在生成非法候选或被动删组件上。
3. **单守阵与多守阵架构割裂**：`recommend.py` 和 `recommend_sweep.py` 各管各的流程，无法复用同一套搜索框架，也缺少标准化的「外部打分器（Scorer）」插件接口来承接计划 2 的深度学习代理模型。

### 1.3 与参考案例（「糖果大作战」PVE 求解器）的本质异同
参考思路「把怎么摆变成一道搜索题：目标写清楚、约束写清楚，剩下的交给求解器」完全正确，但在落地到奥奇 PVP 时必须区分两类问题的边界：
- **纯逻辑 PVE 题（如糖果大作战）**：状态空间小、转移规则可写成精确线性/布尔方程，用枚举或 SAT/CP-SAT 一次即可求得全局精确解。
- **奥奇 PVP 布阵问题**：属于 **「强组合硬约束 + 高维度黑盒随机仿真目标」**。
  - **硬约束是精确且声明式的**（9 宫格排布、5+1/6+1 人数、本体唯一/皮肤归并、禁选、契约/召唤/星轮/通灵/英雄技资格、先手速度差余量、强制包含某新精灵等）→ **最适合交给约束规划求解器（CP-SAT）精确求解与修复**。
  - **目标函数是黑盒随机仿真**（必须跑 `aoqi_sim` 或代理模型才知道胜率、先手率、回合数、存活数）→ **必须交给开源黑盒优化/多目标进化/质量多样性求解器来驱动迭代搜索**。

因此，本设计采用 **「声明式约束求解器 + 开源黑盒优化求解器 + 统一目标/评估接口」** 的三层解耦架构。

---

## 2. GitHub 开源求解器选型对比与推荐组合

### 2.1 候选开源项目评估

| 开源项目 | GitHub 仓库 | 定位与核心算法 | 在奥奇 PVP 中的优势 | 局限性 | 结论 |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **Google OR-Tools (CP-SAT)** | `google/or-tools` | 工业级约束规划 / 布尔可满足性求解器 | 毫秒级求解复杂离散组合约束（6+1/5+1、本体互斥、契约绑定、英雄技授予者、速度下界、必带新精灵），可同时做「从零生成合法阵」与「最小改动修复非法解」 | 不能直接优化黑盒战斗胜率 | **必选：约束与合法化内核** |
| **pymoo** | `anyoptimization/pymoo` | 成熟的 Python 多目标优化框架（NSGA-II / NSGA-III / GA / Custom Operators） | 原生支持**自定义离散编码、自定义交叉/变异/修复算子、多目标帕累托前沿**（同时优化胜率、先手安全度、回合数、覆盖率），批评估接口天然适配 `EvalPool` 多进程并行 | 不自带质量多样性网格 | **首选主求解器（M2 起）** |
| **pyribs** | `icaros-usc/pyribs` | 质量多样性（Quality-Diversity / MAP-Elites / CMA-ME）搜索库 | 不只找 1 套最高分阵，而是按特征网格（如核心体系 × 阵型节奏/先手档）**同时产出多套风格迥异的顶尖强阵**，极其契合「多套互补通用阵」与「给深度学习造高质量多样数据集」 | 需要定义合理的行为描述符（BC） | **首选多样化求解器（M3 起）** |
| **Optuna** | `optuna/optuna` | 贝叶斯优化（TPE / NSGAII / 多保真 Hyperband Pruner） | 极易接入、`SuccessiveHalving / Hyperband` 多保真早停（先跑 3 种子淘汰弱阵，再跑 30 种子精评）非常贴合咱们的粗筛/精评机制 | 对「9 宫格集合 + 变长关联关系」这类图结构搜索不如自定义算子的 pymoo 灵活 | **备选/专用于低维连续或超参/技能配置精调** |
| **Nevergrad** | `facebookresearch/nevergrad` | Meta 开源黑盒优化工具箱 | 算法全（进化/粒子群/组合优化），开箱即用 | 对强结构化硬约束和自定义合法修复算子支持较弱 | 不作为主选 |
| **Z3** | `Z3Prover/z3` | 微软 SMT 求解器 | 逻辑表达强 | 在纯整数/线性组合计数（速度总和、配额计数）上性能与易用性不如 OR-Tools CP-SAT | 不作为主选 |

### 2.2 推荐最终技术栈组合
采用 **「OR-Tools CP-SAT + pymoo (NSGA-II/GA) + pyribs (MAP-Elites)」** 组合：
1. **底层约束核（`OR-Tools CP-SAT`）**：把所有游戏合法性规则 + 用户自定义硬约束写成声明式模型，对外提供 `sample_legal(...)`（从零采样合法阵）和 `repair_to_legal(...)`（把优化器变异出的半合法解做最小汉明距离修复）。
2. **默认优化求解器（`pymoo`）**：负责单守阵破阵与环境池通用阵的定向多目标进化搜索；把现有的 7 个领域算子封装为 `pymoo` 的 `Mutation / Crossover` 插件，并叠加**从零构筑/骨架重组**算子，彻底打破模板邻域限制。
3. **多样性发现求解器（`pyribs`）**：用于环境池「通用强阵组合（Portfolio）」发现与周五新精灵「多套不同流派强势阵容」探索（同时服务计划 2 的数据采集）。

---

## 3. 统一三层架构设计

```mermaid
flowchart TD
    subgraph Input["统一问题定义 (SolverProblem)"]
        R["背包 roster.json + 官方静态表"]
        C["硬约束 Constraints<br/>模式 5+1/6+1 · 禁选 · 速度下界 · 必带精灵"]
        T1["目标 A: 单守阵破阵<br/>1 个 opponent + 场景/防御之力"]
        T2["目标 B: 环境池通用强阵<br/>N 条守阵库 + rank/power/uniform 权重"]
    end

    subgraph ConstraintLayer["第 1 层：声明式约束层 (OR-Tools CP-SAT)"]
        CP["ConstraintModel<br/>· 合法候选从零生成<br/>· 最小距离合法性修复<br/>· 速度/克制/必选核心先验筛选"]
    end

    subgraph SearchLayer["第 2 层：开源黑盒优化层 (Unified Solver Engine)"]
        S1["pymoo (NSGA-II / GA)<br/>定向破阵 & 多目标优化"]
        S2["pyribs (MAP-Elites)<br/>多流派质量多样性网格发现"]
        Seed["热启动注入<br/>模板库 + 历史守阵迁移 + CP-SAT 冷启动采样"]
    end

    subgraph EvalLayer["第 3 层：统一评估与打分协议 (Scorer Protocol)"]
        E1["SimulatorScorer<br/>复用 recommend_eval.EvalPool<br/>粗筛 → 边界补种 → 精评"]
        E2["SurrogateScorer (计划 2 挂点)<br/>深度学习毫秒级批量打分"]
        E3["HybridScorer (计划 2 挂点)<br/>模型海选 Top-K → 模拟器精评"]
    end

    subgraph Output["统一输出与验收"]
        Out1["Top-N 合法阵型 + AQ…LEGEND 代码"]
        Out2["Holdout 独立验证 + 帕累托/多样性报告"]
        Out3["Web UI / CLI / 计划 2 数据集落盘"]
    end

    Input --> ConstraintLayer
    Input --> SearchLayer
    Seed --> SearchLayer
    SearchLayer <--> |"候选生成 / 修复"| ConstraintLayer
    SearchLayer <--> |"批量打分 batch_score()"| EvalLayer
    EvalLayer --> Output
```

---

## 4. 关键模块与数学/接口契约

### 4.1 决策变量与基因编码（`LineupGenome`）
为让 `pymoo`、`pyribs` 和 `OR-Tools` 共享同一种清晰的数据表达，定义一个可序列化、可哈希、与 `formation_code` 双向无损映射的 `LineupGenome`：

```python
@dataclass(frozen=True)
class LineupGenome:
    slots: Tuple[Optional[int], ...]          # 长度 9，每格存背包本体 base_race_id（或 None）
    carried: Tuple[Tuple[int, int], ...]      # 同格携带 (slot_idx, companion_base_race_id)
    links: Tuple[Tuple[str, int, int], ...]   # ("契约"|"召唤", host_slot, target_base_race_id)
    hero_skill_id: Optional[int]              # 英雄技 ID
    psychic_skill_id: Optional[int]           # 通灵技 ID
    transforms: Tuple[Tuple[int, int, int], ...]  # (slot_idx, target_slot, attr_idx)
    affix: int                                # 阵型加成 0..9
```

- **本体归一**：求解器内部只操作去重后的 `base_race_id`（皮肤自动映射为背包内最高战力实例），极大压缩组合空间（从全图鉴数千只收敛到背包有效 PVP 池 60~150 只）。
- **双向无损转换**：
  - `genome.to_formation_code(roster, src) -> str`（生成官方 `AQ…LEGEND` 代码并过往返校验）
  - `LineupGenome.from_formation_code(code, roster, src) -> LineupGenome`（把现有模板/守阵迁移直接转为热启动种群）

### 4.2 第 1 层：OR-Tools CP-SAT 约束模型（`aoqi_sim/solver/constraints.py`）

把游戏合法性规则和用户战术约束拆成**硬约束（Hard Constraints）**与**软先验（Soft Priors）**：

1. **硬约束（任何候选必须 100% 满足）**：
   - **人数上限**：$\sum_{s=0}^{8} \sum_{p \in P} x_{s,p} \le M$（经典/排位 $M=6$，传奇 5+1 模式 $M=5$ 主力；且每格最多 1 只主力 $\sum_p x_{s,p} \le 1$）。
   - **本体唯一性**：同一 `base_race_id` 在主力 + 替补/召唤/携带中至多出现 1 次：$\sum_s x_{s,p} + y_p \le 1$。
   - **禁选名单**：若 $p \in \text{BanSpecies}$，则强制 $x_{s,p}=0, y_p=0$；禁用英雄技/通灵技对应布尔变量为 0。
   - **技能授予合法性**：选中某英雄技 $h$ 时，必须存在对应合法授予者 $p \in \text{Grantors}(h)$ 在场上：$\sum_{s, p \in \text{Grantors}(h)} x_{s,p} \ge z_h$；通灵技同理。
   - **契约 / 召唤 / 星轮配额**：按 `aoqi_sim/scheme.py` 与 `lineup.py` 的官方表约束配对合法性与星轮配额上限。
   - **必带 / 固定位约束**（支持用户手动锁卡 & 计划 2 周五强制测试新精灵）：
     - `must_include_species`: $\sum_{s} x_{s,p} + y_p \ge 1$
     - `locked_slots`: 指定某格固定站某只精灵。
2. **可选战术约束（可开关，支持单守阵特化与快筛）**：
   - **先手速度阈值**：$\sum_{s,p} \text{speed}(p) \cdot x_{s,p} + \text{affix\_speed}(\text{affix}) \ge \text{enemy\_speed} + \Delta_{\text{safe}}$（例如 $\Delta_{\text{safe}} = 80$，直接从源头过滤掉被抢先手的脆皮阵）。
   - **机制对策保底**：当守阵具备 `heal/revive/stealth/shield` 标签时，可要求至少携带 1 只对应克制标签精灵（`anti_heal/soul_drain/anti_stealth/shield_break`），也可作为软加分项避免过约束。
3. **两大核心操作**：
   - `sample_diverse(n, seed)`：通过随机线性目标扰动 + 排除已生成解（No-good cuts），在毫秒级从零采出 $n$ 套结构迥异、100% 合法的初始阵容。
   - `repair(raw_genome)`：当进化算子（交叉/变异）破坏了本体唯一、人数上限、契约合法或英雄技授予时，构造最小编辑距离目标 $\min \sum |x - x_{\text{raw}}|$，用 CP-SAT 在 <10ms 内修回最近合法解，替代当前粗糙的 `REPAIR_ORDER` 删组件逻辑。

### 4.3 第 2 层：双场景统一目标函数（`aoqi_sim/solver/objectives.py`）

#### 场景 A：单守阵破阵（`SingleDefenderObjective`）
- **主目标 $f_1$（最大化）**：复用 [recommend_eval.py](../../../aoqi_sim/recommend_eval.py) 的 `rank_score`（Wilson 95% 下界 − 稳定性惩罚：报错、刷分护栏、僵局、不支持机制、先手临界风险）。
- **次目标 $f_2$（最大化，用于 NSGA-II 多目标帕累托）**：稳健性指标（`first_side_rate` 先手率 + 归一化最低存活数 `worst_alive` − 归一化平均回合数 `avg_rounds`）。
- **突破瓶颈的关键机制**：
  - 初始种群 = **50% 现有模板/守阵迁移（热启动） + 50% CP-SAT 从零采样（含高频核心 & 对策标签组合，冷启动）**；
  - 这样既不丢掉旧模板的强下限，又能跳出旧模板邻域搜出全新破阵思路。

#### 场景 B：环境守阵池通用强阵（`MetaPoolObjective`）
- **输入**：从 `capture/` 按模式筛选出的守阵池 $D = \{d_1, \dots, d_K\}$（如排位 Top 30 或全量 184 条），配合权重 $w_i$（复用 [recommend_sweep.py](../../../aoqi_sim/recommend_sweep.py) 的 `rank` / `power` / `uniform` 三种加权口径）。
- **分阶段降本评估（防止算力爆炸）**：
  - 每次迭代不在全量 184 条守阵上全跑，而是用**分层抽样锚点池（Anchor Pool）**：
    - 粗评层：从 184 条中按聚类/代表性挑出 **15~20 条典型锚点守阵** × 1~2 颗种子；
    - 精评层：Top-K 候选在 **50~184 条全量守阵** × 3~5 颗种子上做全量扫榜验收。
- **双模式目标**：
  1. **单套通吃最强阵**：最大化加权通吃率 $\sum_i w_i \cdot \text{rank\_score}(x, d_i)$，次目标最大化 $\ge 70\%$ 胜率覆盖占比与最差 20% 守阵的 CVaR（尾部抗崩盘能力）。
  2. **多套互补阵容包（Team Portfolio，基于 `pyribs` MAP-Elites）**：
     - 定义 2D 行为描述符（Behavior Descriptor），例如：
       - 轴 1：**阵容骨架/体系特征**（如主力英雄技类别或前排坦克/速攻属性向量投影）
       - 轴 2：**先手/节奏特征**（全队开战总速度分位 / 均回合节奏）
     - MAP-Elites 自动填满不同格子，产出一组「各有所长」的强阵，最后用贪心最大集合覆盖（Maximum Set Coverage）挑出 2~3 套互补进攻阵（A 阵打续航守阵、B 阵打速攻守阵），解决现有 `recommend_sweep` 中「单套上限 11/30 而互补组合可达 17+/30」的痛点。

### 4.4 第 3 层：统一评估器协议（`Scorer`，为计划 2 预留标准挂点）

```python
class LineupScorer(Protocol):
    def score_batch(
        self,
        genomes: Sequence[LineupGenome],
        defenders: Sequence[DefenderSpec],
        budget: EvalBudget,
    ) -> Sequence[ScoreResult]:
        """批量返回每个候选的预测/实测评分、置信区间/不确定度与诊断指标。"""
        ...
```

三种实现可无缝热插拔：
1. **`SimulatorScorer`（计划 1 落地）**：直接封装现有的 `recommend_eval.EvalPool` + `DefenderCache` + 共享内存上下文缓存（`shm_enabled`），保证 100% 与游戏引擎同口径，零重复造轮子。
2. **`SurrogateScorer`（计划 2 接入）**：调用 PyTorch/ONNX 深度学习模型，单次前向推理在 RTX 4080 上毫秒级评估数千套候选，返回 `(pred_win_rate, uncertainty)`。
3. **`HybridScorer`（计划 2 主力运行模式）**：每代求解器用 `SurrogateScorer` 先筛 500~2000 套候选 → 取 UCB（高预测分 + 高不确定度）Top 20~40 套送 `SimulatorScorer` 真跑引擎校验 → 把实测胜负结果实时写入回放池。

---

## 5. 环境兼容与代码目录规划

### 5.1 本机 Python 环境策略（关键工程约束）
核实当前机器环境：
- 默认 `python` 为 **Python 3.8.6**（原 `aoqi_sim` 依赖极简，仅 `requests / openpyxl / pytest`）；
- 本机已安装 **Python 3.10**、**Python 3.13**、**`uv`**，且配备 **NVIDIA RTX 4080 Laptop GPU** + **32 线程 CPU**。
- 较新版本的 `ortools`、`pymoo`、`pyribs`、`torch` 均已停止支持 Python 3.8，**Python 3.10 是与 PyTorch CUDA + OR-Tools + pymoo + pyribs 兼容性最稳定的甜点版本**。

**推荐落地方案**：
1. 使用 `uv venv .venv-solver --python 3.10` 在项目下建立独立虚拟环境（加入 `.gitignore`），安装 `requirements-solver.txt`（`ortools`, `pymoo`, `pyribs`, `numpy`, `scipy`；计划 2 再叠加 `torch`, `lightgbm`, `pyarrow`）。
2. 验证 `aoqi_sim` 核心引擎在 Python 3.10 下能否直接跑通全部 `pytest` 单测（因为引擎为纯 Python 标准库实现，迁移到 3.10 几乎零成本，还能额外获得约 10%~20% 的 Python 解释器提速）。
3. 保留原有 Python 3.8 脚本零破坏：若 `ortools/pymoo` 未安装，旧版 `recommend.py` 默认后端仍可正常运行；传入 `--solver pymoo` 或 `--solver map_elites` 时切换到新求解器引擎。

### 5.2 目标代码目录结构（新增写面，不破坏旧逻辑）

```text
aoqi_sim/
  solver/
    __init__.py
    genome.py              # LineupGenome 编解码、签名、与 formation_code 互转
    constraints.py         # OR-Tools CP-SAT 约束建模、采样、最小编辑距离修复
    objectives.py          # SingleDefenderObjective & MetaPoolObjective & Portfolio 覆盖
    scorer.py              # LineupScorer 协议 + SimulatorScorer (复用 EvalPool)
    operators.py           # pymoo 适配的领域算子（复用 recommend_search 的 7 算子 + 骨架重组）
    engine_pymoo.py        # pymoo NSGA-II / GA 求解器封装
    engine_pyribs.py       # pyribs MAP-Elites 多样性求解器封装
    runner.py              # 统一入口：单守阵 / 多守阵求解、早停、holdout 验证、报告导出
tools/
  solve_pvp.py             # 新统一 CLI 入口（支持 --target single / pool，兼容旧 recommend_attack 参数）
tests/sim/
  test_solver_constraints.py
  test_solver_pymoo.py
  test_solver_pyribs.py
```

---

## 6. 分期实施路线图（Milestones）

### M1：环境打通 + 基因编码 + OR-Tools CP-SAT 约束内核（预计 2~3 天）
- **交付物**：
  - 建立 Python 3.10 `uv` 虚拟环境，跑通现有 `aoqi_sim` 回归测试；
  - 实现 `genome.py` 与 `constraints.py`（5+1/6+1、本体去重、禁选、英雄技/通灵技授予、契约/召唤、先手速度下界、必带新精灵）。
- **验收标准**：
  - CP-SAT 从零采样的 100 套阵容，通过 `lineup._validate_decoded_formation` 和 `formation_code` 往返校验的合法率达到 **100%**；
  - 对随机破坏的 100 套非法阵容，`repair()` 成功修回合法解的比例 **≥ 98%**，单次修复耗时 **< 20ms**；
  - 支持「强制包含某只指定 `raceId`」的从零合法配阵。

### M2：单守阵开源求解器落地（`pymoo` NSGA-II + `SimulatorScorer`）（预计 3~4 天）
- **交付物**：
  - 实现 `scorer.py`（复用 `EvalPool` + 磁盘上下文快照 + 共享内存）、`operators.py`、`engine_pymoo.py`、`runner.py` 与 `tools/solve_pvp.py`；
  - 支持「模板热启动 + CP-SAT 冷启动」混合初始种群，多目标优化（`rank_score` × 稳健性）。
- **验收标准（A/B 对照）**：
  - 在至少 10 条代表性排位/竞技场守阵（含 `hard` 高难守阵如 `buff_id=26 繁花成阵`）上，与现有 `recommend_attack.py --preset standard` 做同预算（相同仿真总场次）A/B 对比：
    - 独立 `holdout`（30 颗不交种子）Top-3 平均胜率**不低于旧版，且在高难守阵上明显提升（目标 +5pp 以上）**；
    - **零模板冷启动测试**（关掉历史模板库和守阵迁移，纯靠 CP-SAT + pymoo 从背包搜）：仍能稳定搜出可击败目标守阵的合法高胜率攻阵。

### M3：多守阵环境池通用强阵 + `pyribs` MAP-Elites 互补阵容包（预计 3~4 天）
- **交付物**：
  - 实现锚点守阵池分层抽样（Anchor Pool）与 `MetaPoolObjective`；
  - 实现 `engine_pyribs.py`（MAP-Elites）及贪心最大覆盖组合器（输出「单套最强通吃阵」+「2~3 套互补阵容包」）。
- **验收标准**：
  - 在 184 条全量守阵库（或排位子集）的独立 holdout 评估中，搜出的单套通用阵加权通吃率高于现有 `recommend_sweep.py` 纯模板最佳；
  - 产出的 3 套互补阵容包（Oracle 联合覆盖率）较单套最佳提升 **≥ 15 个百分点**。

### M4：集成到 `recommend_jobs.py` 与 Web UI + 数据落盘接口（预计 2 天）
- **交付物**：
  - 在 `recommend_jobs.py` 注册新求解器后端选项，在 Web 界面支持切换「单守阵求解 / 环境池求解」、勾选「必带新精灵 / 先手速度余量」；
  - 每次求解运行自动将 `(attacker_genome, defender_spec, sim_stats)` 结构化追加写入对局经验池，为**计划 2**提供现成训练数据。

---

## 7. 红线与风险控制

1. **继承既有两条不可逾越红线**：
   - 任何 CLI/Web 输出必须原样保留：`模拟参考（Wilson 95% 置信区间 + 相对排序），不承诺真实胜率` 与 `星灵/星神/养成方案不随阵型代码自动同步`。
   - 搜索期种子与 `holdout` 验证种子严格不交，防止求解器过拟合随机种子。
2. **防 Reward Hacking（模拟器刷分漏洞）**：
   - 从零搜索比模板微调更容易意外撞出引擎里的机制叠加漏洞（单回合出手 >5 次），因此 `SimulatorScorer` 必须继续强制执行 `RUNAWAY_ACTIONS_PER_TURN = 5` 硬护栏和 `unsupported_unique` 惩罚。
3. **求解器超时兜底**：
   - CP-SAT 单次调用必须加严格超时（如 `max_time_in_seconds = 0.05`），超时自动降级回轻量确定性修复，保证主进化循环永不卡死。
