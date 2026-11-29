# MTT S4000 与 Tesla T4 的同卡对照

每张卡各自重新运行完整基线 f0ae20b4 和优化版。完整 Small/1 搜索包含 1,000 个体、51 代和 30 次独立演化。每个试次按原先的三条验证流选择冠军，在 30 条共同测试流上报告工期。下列目录保存全程设备计时、训练进度、逐试次摘要及逐例扩大规模的结果。

- [MTT S4000 完整搜索](s4000/training.csv) · [八种子规模对照](s4000/holdout-summary.csv) · [耗时曲线](s4000/timing-curves.png)
- [Tesla T4 完整搜索](t4/training.csv) · [八种子规模对照](t4/holdout-summary.csv) · [耗时曲线](t4/timing-curves.png)

同一张卡的两版搜索共用演化及工作负载种子。设备之间的正式回放分别使用各自预先登记的八个独立种子。另固定一条共同流，在三个标准规模上逐字节比较两卡的分数、路由及五项时间。真实增加 241/481 个路由选项、加倍工作流、以及全部 1,024 个移动端各自提交工作流的负载也跨设备核对。两卡的逐例哈希在表中按同一物理资源身份计算。[跨卡原始数组摘要](t4/cross-device-arrays.csv) · [T4 大规模压力](t4/stress-cases.csv) · [S4000 千端控制](s4000/all-senders.csv) · [T4 千端控制](t4/all-senders.csv)

T4 在 12 个实际发送端、每个任务 481 个合法目的地时，一批 1,000 对规则由 8.973 秒降至 2.932 秒，快 3.06 倍。另在 1,024 个发送端各自提交四任务工作流时，两条固定输入的已打包设备调用由平均 3.517 秒降至 2.322 秒，快 1.51 倍。同一千端负载在 S4000 上快 2.58 倍。两个设备的八个共同输入合计核对 24 个原始数组，29,357,792 字节完全相同。

## 从归档验证结果

`paper-30.zip` 保存两版各自全部 30 份演化及验证 JSON、30 份测试 CSV、逐代及验证测试时间戳、运行清单和每秒设备采样。验证脚本把每个文件与本仓库早期 CUDA/MUSA 对照的 SHA-256 核验，并检查合计 1,425,960 次去重训练评价。可选绘图从真实时间戳重新计算每代间隔和近 30 秒吞吐。

```sh
scaling=reproduction/gpu/benchmark/scaling
python "$scaling/verify.py" "$scaling/s4000"
report=$(mktemp -d)
python "$scaling/verify.py" "$scaling/t4" --curves "$report"
python -m pip install 'matplotlib>=3.8'
python "$scaling/plot_curves.py" "$report"
```

## 单卡复测

正常 30 试次使用本项目的 `gpu.campaign` 与 `run_mtgp.py` 入口。若复测冻结的配置，请用各卡 `training.csv` 中的正式线程宽度与并发数。种子 50001–50030、三条验证流和 30 条测试流均由 `--profile paper` 决定。旧版和新版分别选新输出目录。[编译与常规入口](../../README.md)

对于逐批回放，在工作目录准备 `base/reproduction`（f0ae20b4）、`opt/reproduction`（本版）、两版编译好的 `lib/base.so` 与 `lib/release.so`，以及指向展开 B04 包的 `package`。以下是 T4 的 Large 对照。将 `work`、`scaling` 设为绝对路径，从相同的真实初代生成 1,000 对规则。两版预热后交替五次，每批墙钟合计输入生成、打包及返回分数的原生调用。基准脚本在计时区间之外准备 Python 输出缓冲区、导出抽样轨迹、计算哈希。

```sh
cd "$work"
export PYTHONPATH="$work/package/src:$work/base/reproduction"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python "$scaling/bench.py" --out "$work/large.csv" --normal --policies 1000 --repeat 5 --trace 8 \
  --scale large --owners 3 --devices 3 1024 --seed 52002700 52002701 52002702 52002703 \
  52002704 52002705 52002706 52002707 --variant base:base:base:64 optimized:opt:release:64
python "$scaling/all_senders.py" --base-lanes 64 --optimized-lanes 64
mkdir -p results
python "$scaling/edge_cases.py" release --engine cuda --out edge-cases.csv
```

填充设备槽位的 Large 对照固定原来的三个发送端、75 个工作流和 120 台服务器。千端全参与的对照单列每端一个四任务工作流，共 4,096 个任务，其墙钟从已打包输入计起。真实工作流和服务器改变时，每行只比较同一行的两版。程序使用双精度，保留原来的平局顺序及逐事件队列更新。

边界用例覆盖 NaN、带符号的零、同刻事件、移动端互连、带余数的 warp 宽度及新旧原生接口的双向调用。每次检查用新的输出文件名。T4 另在 Compute Sanitizer 下分别执行同步和内存检查。[T4 诊断记录](t4/diagnostics.csv)
