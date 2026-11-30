# 「结果分析」文件夹索引（INDEX）

> **同步维护规范**：每次在 `结果分析/` 文件夹中**新增、修改或删除**任何报告、图表、汇总数据或分析脚本时，**必须同步更新本索引文件**，确保每一份分析产物的“内容总结”和“原始数据溯源”均保持准确可查。

**最后更新时间**：2026-11-29

---

## 一、文件总览与内容总结

| 文件路径（相对 `结果分析/`） | 类型 | 更新日期 | 内容总结 |
| --- | --- | --- | --- |
| [INDEX.md](INDEX.md) | 索引文档 | 2026-11-29 | 本文件夹的总索引与数据血缘台账，记录所有分析产物的内容摘要与原始数据来源 |
| [01-满预算MTGP与论文表VII及基线对比分析.md](01-%E6%BB%A1%E9%A2%84%E7%AE%97MTGP%E4%B8%8E%E8%AE%BA%E6%96%87%E8%A1%A8VII%E5%8F%8A%E5%9F%BA%E7%BA%BF%E5%AF%B9%E6%AF%94%E5%88%86%E6%9E%90.md) | 分析报告 | 2026-11-29 | 对已完成论文满预算（1,000×51×30 试次）的 4 个场景（`Small 1`、`Small 3`、`Medium 3`、`Large 3`）进行统计汇总，全面对比论文表 VII、7 种手工启发式基线（含 Wilcoxon 检验）、低预算（Pilot/Long）扩展效应及 3 种子验证集泛化相关性，并记录 `Medium 3` CPU/GPU 局部差异线索 |
| [data/full_budget_summary.csv](data/full_budget_summary.csv) | 汇总数据 | 2026-11-29 | 上述 4 个满预算场景的机器可读统计总表（含均值、标准差、CV、中位数、IQR、论文偏差、Welch `t`、基线降幅、Pilot/Long 对照、验证-测试相关性及 Wilcoxon 检验 `W`/`p` 值） |
| [figures/01_mtgp_vs_baselines_and_paper.png](figures/01_mtgp_vs_baselines_and_paper.png) | 可视化图表 | 2026-11-29 | 分组柱状图：4 场景下实测满预算 MTGP、论文表 VII MTGP 与主要手工基线（HEFT、SDLS、FCFS、MaxMin）的均值对比及相对最优基线降幅标注 |
| [figures/02_mtgp_30trials_distribution_vs_paper.png](figures/02_mtgp_30trials_distribution_vs_paper.png) | 可视化图表 | 2026-11-29 | 2×2 分布图：4 场景 30 独立试次测试均值的箱线图与散点分布，叠加论文表 VII 均值 ± 标准差区间与最优手工基线参考标注 |
| [figures/03_budget_scaling_effect.png](figures/03_budget_scaling_effect.png) | 可视化图表 | 2026-11-29 | 预算扩展对比图：Pilot（8×3）、Long（32×51，Small 1）、论文满预算（1,000×51）MTGP 与最优手工基线的均值 ± 标准差对比 |
| [figures/04_validation_vs_test_correlation.png](figures/04_validation_vs_test_correlation.png) | 可视化图表 | 2026-11-29 | 2×2 相关性散点图：各场景 30 次独立演化中 3 种子验证均值与 30 种子测试均值的线性拟合、Pearson `r` / Spearman `ρ` 及验证最优/测试最优试次标注 |
| [scripts/generate_full_budget_analysis.py](scripts/generate_full_budget_analysis.py) | 复现脚本 | 2026-11-29 | 用于一键重新计算 `data/full_budget_summary.csv` 并生成 `figures/01–04` 四张高分辨率图表（300 DPI）的 Python 脚本 |
| [02-满预算MTGP演化过程与规则特征分析.md](02-%E6%BB%A1%E9%A2%84%E7%AE%97MTGP%E6%BC%94%E5%8C%96%E8%BF%87%E7%A8%8B%E4%B8%8E%E8%A7%84%E5%88%99%E7%89%B9%E5%BE%81%E5%88%86%E6%9E%90.md) | 分析报告 | 2026-11-29 | 对 4 个满预算场景（120 次演化、6,120 代历史、120 对冻结双树）进行 51 代收敛轨迹、最优规则代数分布、种群多样性、双树复杂度与代码膨胀检验、10 个终端特征与 6 个二元算子专业化分工及最优规则实例解读 |
| [data/evolution_convergence_by_gen.csv](data/evolution_convergence_by_gen.csv) | 汇总数据 | 2026-11-29 | 4 场景 × 51 代（0–50）的逐代演化统计表（累计最优/当代最优 3 种子验证均值与标准差、种群唯一规则数、排序树与路由树平均节点数） |
| [data/rule_feature_summary.csv](data/rule_feature_summary.csv) | 汇总数据 | 2026-11-29 | 4 场景下排序树与路由树的 10 个终端特征及 6 个二元函数出现频次、占比与出现率（/30）汇总表 |
| [figures/05_evolution_convergence_curves.png](figures/05_evolution_convergence_curves.png) | 可视化图表 | 2026-11-29 | 2×2 收敛曲线图：4 场景 51 代演化在固定 3 种子验证集上的累计最优中位数及 IQR 区间、当代最优中位数与选中代数中位数 |
| [figures/06_diversity_and_tree_growth.png](figures/06_diversity_and_tree_growth.png) | 可视化图表 | 2026-11-29 | 1×3 组合图：(a) 最终选中规则代数分布；(b) 51 代种群唯一规则数保持曲线；(c) 路由树与排序树平均节点数演化轨迹 |
| [figures/07_terminal_usage_heatmap.png](figures/07_terminal_usage_heatmap.png) | 可视化图表 | 2026-11-29 | 左右双面板热力图：排序树与路由树中 10 个雾计算终端特征在 4 场景下的叶子占比对比，呈现双树专业化分工 |
| [figures/08_function_usage_and_size_vs_perf.png](figures/08_function_usage_and_size_vs_perf.png) | 可视化图表 | 2026-11-29 | 1×2 组合图：(a) 120 对规则中排序树与路由树的 6 个二元函数偏好对比；(b) `Large 3` 路由树节点数与测试工期的负相关散点图（`r = -0.488`） |
| [scripts/generate_evolution_feature_analysis.py](scripts/generate_evolution_feature_analysis.py) | 复现脚本 | 2026-11-29 | 用于一键重新计算 `data/evolution_convergence_by_gen.csv`、`data/rule_feature_summary.csv` 并生成 `figures/05–08` 四张高分辨率图表的 Python 脚本 |
| [03-Medium3跨端差异排查记录.md](03-Medium3%E8%B7%A8%E7%AB%AF%E5%B7%AE%E5%BC%82%E6%8E%92%E6%9F%A5%E8%AE%B0%E5%BD%95.md) | 排查记录 | 2026-11-29 | 针对 `Medium 3` `trial-05` 与 `trial-22` 在 SCNet CPU 与 RTX 3080 Ti GPU 之间出现分叉的逐层排查记录，证实同平台 Python/C++/GPU 100% 等价，差异源于跨平台 `libm` 1-ULP 舍入 |

---

## 二、分析产物与原始数据溯源表

### 专题 01：满预算 MTGP 与论文表 VII 及基线对比分析
- **覆盖产物**：
  - `01-满预算MTGP与论文表VII及基线对比分析.md`
  - `data/full_budget_summary.csv`
  - `figures/01_mtgp_vs_baselines_and_paper.png`
  - `figures/02_mtgp_30trials_distribution_vs_paper.png`
  - `figures/03_budget_scaling_effect.png`
  - `figures/04_validation_vs_test_correlation.png`
  - `scripts/generate_full_budget_analysis.py`
- **所依赖的原始实验数据文件（均相对于仓库根目录 `/home/ai/git/`）**：
  1. **论文表 VII 参考值**：
     - `reproduction/paper_table_vii.csv`
  2. **7 种手工启发式基线（30 测试种子 90000–90029）**：
     - `reproduction/results/baselines.csv`
  3. **低预算 MTGP 对照数据**：
     - Pilot（8 个体 × 3 代 × 3 试次）：`reproduction/results/pilot/*.csv`（其中本次使用 `small-1`、`small-3`、`medium-3`、`large-3` 共 12 份 CSV）
     - Long（32 个体 × 51 代 × 3 试次，Small 1）：`reproduction/results/long/small-1-trial-01..03.csv`
  4. **满预算 MTGP（1,000 个体 × 51 代 × 30 试次）数据**：
     - `Small 1`（RTX 3080 Ti CUDA，与 MTT S4000 逐字节一致）：`reproduction/gpu/benchmark/rtx-3080-ti/raw-results.zip` 内 `search/trials/small-1-trial-01..30/` 下 30 份 `.csv` 与 `.json`
     - `Small 3`（RTX 3080 Ti CUDA）：`GPU测试/fogsim-gpu-evidence-20261127-134932/runs/small3-paper-gpu-20261127-132833/small-3-trial-01..30.{csv,json}`
     - `Medium 3`（RTX 3080 Ti CUDA）：`GPU测试/fogsim-gpu-evidence-20261127-134932/runs/medium3-paper-gpu-20261127-133223/medium-3-trial-01..30.{csv,json}`
     - `Large 3`（RTX 3080 Ti CUDA）：`GPU测试/fogsim-gpu-evidence-20261127-134932/runs/large3-paper-gpu-20261127-145152/large-3-trial-01..30.{csv,json}`
  5. **CPU 端满预算对照核验数据（用于交叉核对 `Small 3` 与 `Medium 3`）**：
     - `Small 3`（CPU）：`result_cputext/small3-paper-20261120-093754/small3-paper-20261120-093754/small-3-trial-01..30.{csv,json}`
     - `Medium 3`（CPU）：`result_cputext/medium3-paper-128570140/medium3-paper-128570140/trial-01..30/medium-3-trial-01..30.{csv,json}`

---

### 专题 02：满预算 MTGP 演化过程与规则特征分析
- **覆盖产物**：
  - `02-满预算MTGP演化过程与规则特征分析.md`
  - `data/evolution_convergence_by_gen.csv`
  - `data/rule_feature_summary.csv`
  - `figures/05_evolution_convergence_curves.png`
  - `figures/06_diversity_and_tree_growth.png`
  - `figures/07_terminal_usage_heatmap.png`
  - `figures/08_function_usage_and_size_vs_perf.png`
  - `scripts/generate_evolution_feature_analysis.py`
- **所依赖的原始实验数据文件（均相对于仓库根目录 `/home/ai/git/`）**：
  1. `Small 1`（30 试次演化历史 `history`、验证映射 `validation`、选中规则 `selected` 与 30 种子测试 CSV）：
     - `reproduction/gpu/benchmark/rtx-3080-ti/raw-results.zip` 内 `search/trials/small-1-trial-01..30/small-1-trial-01..30.{csv,json}`
  2. `Small 3`（30 试次演化历史与测试 CSV）：
     - `GPU测试/fogsim-gpu-evidence-20261127-134932/runs/small3-paper-gpu-20261127-132833/small-3-trial-01..30.{csv,json}`
  3. `Medium 3`（30 试次演化历史与测试 CSV）：
     - `GPU测试/fogsim-gpu-evidence-20261127-134932/runs/medium3-paper-gpu-20261127-133223/medium-3-trial-01..30.{csv,json}`
  4. `Large 3`（30 试次演化历史与测试 CSV）：
     - `GPU测试/fogsim-gpu-evidence-20261127-134932/runs/large3-paper-gpu-20261127-145152/large-3-trial-01..30.{csv,json}`

---

### 专题 03：Medium 3 跨端差异排查记录
- **覆盖产物**：
  - `03-Medium3跨端差异排查记录.md`
- **所依赖的原始实验数据与源码文件（均相对于仓库根目录 `/home/ai/git/`）**：
  1. `Medium 3` GPU 端 30 试次结果：`GPU测试/fogsim-gpu-evidence-20261127-134932/runs/medium3-paper-gpu-20261127-133223/medium-3-trial-01..30.{csv,json}`
  2. `Medium 3` SCNet CPU 端 30 试次结果与日志：`result_cputext/medium3-paper-128570140/medium3-paper-128570140/trial-01..30/medium-3-trial-01..30.{csv,json}` 及 `result_cputext/medium3-paper-128570140/medium3-log/*.log`
  3. 交叉复现比对所用源码：`reproduction/gpu/fitness_core.hpp`、`reproduction/gpu/compact_gp.py`、`reproduction/paper.py`、`reproduction/run_mtgp.py` 及 `python实现/fogsim-0.4.0-B04/fogsim-0.4.0/src/fogsim/training/dual_operators.py`
