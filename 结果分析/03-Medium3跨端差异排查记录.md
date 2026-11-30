# Medium 3 试次 05 与 22 跨端差异排查记录

**排查日期**：2026-11-29  
**问题现象**：核对 `Medium 3`（1,000 个体 × 51 代 × 30 试次）的 SCNet 超算 CPU 结果与 AutoDL RTX 3080 Ti GPU 结果时，28/30 个试次逐字节完全一致，仅 **`trial-05`**（GPU 均值 `2,014.13 s` vs CPU `1,932.62 s`）和 **`trial-22`**（GPU `2,114.24 s` vs CPU `1,975.02 s`）出现分叉；同期 `Small 3` 全部 30/30 个试次（900/900 条测试）逐值完全一致。

---

## 一、核心结论

**该差异并非 GPU（CUDA）仿真内核或 `compact_gp` 算子的 Bug，而是 SCNet 超算平台与 Ubuntu/AutoDL 平台之间的跨平台底层数学库（`libm`）1-ULP 舍入差异引发的演化分叉。**

在相同的 Ubuntu Linux + Python 3.12 环境下，**纯 Python 仿真（`fogsim-0.4.0-B04` + DEAP `dual_operators`）、C++ CPU 内核（`fitness_core.hpp` + `compact_gp`）与 RTX 3080 Ti GPU 三者 100% 逐字节一致**。

---

## 二、排查证据链

| 验证步骤 | 实测结果 | 排除项 |
| --- | --- | --- |
| 1. 全量 30 试次 JSON 扫描 | 28/30 试次全 51 代逐字节一致；仅 `trial-05` 于 Gen 4（`unique`: 968 vs 969）、`trial-22` 于 Gen 7（`best`: 2271.49 vs 2208.47）首次分叉 | 非系统性偏差 |
| 2. 本地 `g++ -ffp-contract=off` 编译 `fitness_core.hpp` 复现 | `trial-05` Gen 4 得 `unique=968`；`trial-22` Gen 7 得 `best=2271.485703`，与 RTX 3080 Ti GPU 100% 一致 | 排除 CUDA 硬件、驱动、编译器及多线程归约问题 |
| 3. C++ 内核 vs 纯 Python 逐个体比对 | `trial-05` Gen 0–3：**0 / 3,809** 差异；`trial-22` Gen 6：**0 / 969** 差异 | 排除 `fitness_core.hpp` 与 `fogsim-0.4.0-B04` 仿真语义差异 |
| 4. `compact_gp` vs DEAP `dual_operators` 逐个体比对 | `trial-05` Gen 0–4：**0 / 5,000** 差异；`trial-22` Gen 0–7：**0 / 8,000** 差异 | 排除双树遗传算子实现差异 |
| 5. Gen 3 适应度最小间隔检查 | 发现多对仅相差 **1.0 ULP（`4.55 × 10⁻¹³`）** 的适应度边界值 | 证实存在对 1-ULP 舍入敏感的边界个体 |

---

## 三、根因与影响评估

- **触发机制**：`reproduction/paper.py` 生成工作流到达时间调用 `rng.expovariate(.01)`，底层依赖操作系统 `glibc`/`libm` 的 `math.log()`。不同平台 `glibc` 版本（如超算旧版 `glibc 2.17` vs Ubuntu `glibc 2.35/2.39`，后者在 glibc 2.29 重写了 `log()`）在极少数双精度输入上存在 1 ULP 差异；当该差异恰好命中离散调度/排序阈值时，通过锦标赛选择与遗传算子放大为另一条合法演化分支。
- **影响评估**：
  - 不影响 GPU 后端正确性（同平台下与纯 Python 100% 等价）；
  - 对 `Medium 3` 总体统计影响极微：GPU 均值 `2,056.19 ± 120.37 s` vs SCNet CPU 均值 `2,048.83 ± 122.52 s`，仅差 `7.36 s`（`0.36%`）。
