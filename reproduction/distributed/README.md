# 去中心化雾工作流路由

每个移动设备为自己已经到达的工作流选择执行节点。每个执行节点只维护自己的负载和已收到的预约。策略可以直接上线，无须离线搜索或预训练。输入、任务依赖、候选节点、传输时间和工期指标均沿用仓库的 B04 有限泊松流实验。

[九个场景的实验结果](RESULTS.md) · [与 Q-routing、HEFT、D2CIT、DRL-EA 等工作的关系](RELATED_WORK.md)

## 决策如何产生

父任务完成后，设备获得本次同时就绪的全部子任务。它已经知道自己的 DAG、每个子任务在各候选资源上的上传、计算与下载时间。这些静态服务参数与 B04 的输入相同。一个目的地可以在上传期间继续处理其他任务，从计算开始到下载完成则始终被该任务独占。

1. 对每项任务，取各候选资源中最小的“上传＋计算＋下载”时间。沿 DAG 反向求最长路径，得到每个任务完成之后仍然需要的最短关键路径时间。发送端用这些时间估计哪些分支还有余量。
2. 发送端先用本地缓存挑选可能有价值的目的地。单个任务最多询问八个按得分选出的远端，再加一个轮流探测的远端。同批每多一个子任务，按得分选择的名额增加一个。一个节点为整批只回答一次，返回自己的清空时刻、忙碌比例、所知的工作流完工下界和未开工或正在运行的任务数。回复长度固定。
3. 每个设备维护一个时间值，表示在当前已经执行的调度前缀下，至少要到什么时候才能完成已经暴露的工作。工作流发布和任务就绪提供这个条件下界，节点在探测请求和答复中用取最大值的方式交换它。设备据此估算分支可以多花多少时间。其他工作流的 DAG、将来的工作流和计分的预热截止点都不传给路由器。实验用的离线最优性下界独立于这些通告。
4. 发送端按剩余关键路径从长到短分配本批任务，每分配一个就把预计占用时间记到账上，同时通知目的地。紧迫的任务偏好早完工的资源。有余量的分支可以选择较慢的资源，为那些只有少量快速选项的任务腾出容量。执行节点按队列中任务的剩余关键路径选择下一个任务。
5. 已完成任务回传实际开工时刻。设备对各目的地分别学习“自己的缓存还解释不了的排队时间”，用于下一次选取探测对象。服务端的忙碌比例是对过去实际占用时间的指数加权估计，时间常数为 120 秒。

### 成本和收敛

对一个就绪任务，令候选节点的预计完工时刻为 `F`，本批已探测候选中的最快时刻为 `F₀`，时刻差为 `Δ = F − F₀`。从共享下界减去该任务的预计完工时刻和下游关键路径，就得到时间余量。取正余量的一半作为可用预算 `B`，并将它限制在最快方案预计延迟的 80% 内。发送端选择使 `Δ + P − 0.98 min(Δ, B)` 最小的目的地。

`P` 的单位是秒，等于服务占用时长乘上容量价格。价格包括节点的历史忙碌程度，以及该节点对当前 DAG 其他任务的价值。某个节点对许多任务都接近最快时，它的占用代价更高。余量为零时，后一项消失。所有场景使用同一组参数。设最快候选的容量代价为 `P₀`。直接与该候选比较，即得选中任务的预测额外延迟满足 `Δ ≤ P₀ + 0.98 B`。这个界描述一次决策和已收到的报价。

共识更新只取最大值。信息源停止变化后，只要相关设备之间仍通过共同资源持续交换消息，最终都会学到这些设备见过的最大值。在论文生成器中，每台移动设备都能访问同一组远端节点。若有 R 个远端节点，一台持续派发的设备最多经过 R 次就绪批次就会通过轮询覆盖它们。对默认的同步控制模型，最后一次新下界出现之后，按“每台活动设备均完成一轮轮询”计，若持有该值的设备继续派发，至多两轮就能传播到全部活动设备。有限工作流停止发送消息时，最后一条通告可能只到达部分节点。

一个发送端收到某目的地第 n 次完成反馈后，排队残差估计等于 n 个非负实测残差之和除以 n＋3。对持续采样且残差平稳遍历的目的地，该估计收敛到相应均值。对于仓库的有限输入，只要每个任务有可用候选、服务时间和消息延迟有界，路由就一定终止。每个就绪任务都能选到资源，运行中的任务必然完成，有限输入也排除了某个等待任务永远被新任务插队的可能。沿 DAG 拓扑顺序归纳即可覆盖所有任务。

## 最优性证据

对每个测量工作流，把资源竞争全部放宽，逐任务取最短端到端耗时，沿最长依赖路径累加，再加上该工作流的到达时间。对所有测量工作流取最大值，最后减去第一个测量工作流的到达时间，即得离线最优工期的下界。所有预热任务都在实际模拟中执行和争用资源。

对于汇合点，还可以假设其父任务在某个给定期限前全部完成。对每台可选机器，根据最早可开始时间和各任务的最短占用量，求它最多能处理几个候选父任务。把这个容量展开成槽位，尝试为所有父任务做二分图匹配。如果连放宽后的匹配都不存在，原期限就不可能达到。沿 DAG 传播这些下界，并为浮点运算向下留出保守误差。代码在每次实验中核对下界与实际可行解。

若策略工期为 `A`，离线最优值为 `OPT`，上述下界为 `L > 0`，则每个实例满足 `L ≤ OPT ≤ A`，实际相对最优差距至多为 `A/L − 1`。汇总报告同时保留逐例差距和均值之比。若 MTGP 平均工期为 G，新方法平均工期为 A，则 (G−A)/(G−L) 是它消除的可改进空间占比的保守下界。即使有预知未来的算法，分母也至多为 G−L，此处三个量都在同一组种子上取均值。六任务实例另用完整枚举求连续时间最优值，并用向下取整的 CP-SAT 松弛交叉验证。枚举每种合法的依赖顺序及资源选择，对固定机器顺序尽早开工。任意可行调度按其开工顺序都对应这些分支之一，因此可以完整覆盖允许知晓未来、允许主动等待的离线调度。

一般在线输入有明确的下限。两个资源完成第一个任务都需一秒。若在 ε 秒时，第二个一秒任务只能在第一个任务选中的资源上运行，在线工期就是两秒，而预知未来的方案只需 1＋ε 秒。两个输入在第一次选路时不可区分。测试包含这个反例。论文生成器的具体表现由逐实例实验证书给出。

### 现有 MTGP 规则能观察到什么

在 B04 的一个分叉汇合实例族上，可以对整个 MTGP 表达式类证明差距。根与汇合任务各在本机运行 0.25 秒。中间 k 个任务同时就绪，有相同的有序候选列表。每个任务在本机执行需 100 秒，在任一台边缘机上需上传 1 秒、计算 9 秒、下载 1 秒，边缘机共有 k 台。

原引擎会在同一个事件中派发全部兄弟任务，然后才处理上传到达事件。对任何给定的候选，兄弟任务观察到的全部十个 GP 终端值完全相同。训练出的表达式是确定的，平局的处理顺序也相同，所以这些任务必然全去同一台机器。无论如何训练、也无论怎样对等待队列排序，工期至少是 **1.5＋10k 秒**。终端实测来自原 B04 决策回调。[构造、观测与完整规则回放](indistinguishable.py)

新协议在同一批就绪任务中立即为每次分配记账，依次使用 k 台不同的边缘机。整批工期为 **11.5 秒**，恰好等于根、任一分支及汇合节点形成的路径下界。在四分支实例上，完整枚举也得到 11.5 秒，原终端集合上的任何确定性树至少需要 41.5 秒。这是对固定输入族和固定可观测信息的结论。论文的随机工作负载另行统计。

## 复现

从仓库根目录运行。路由与矩阵模拟使用 NumPy，汇合下界与统计分析使用 SciPy，微型算例交叉验证使用 OR-Tools。原始 B04 的物理事件引擎及 DAX 由本仓库提供。

```bash
export PYTHONPATH="$PWD/reproduction:$PWD/python实现/fogsim-0.4.0-B04/fogsim-0.4.0/src"
export OPENBLAS_NUM_THREADS=1 OMP_NUM_THREADS=1
python -m pip install numpy scipy ortools pytest matplotlib
python reproduction/run_baselines.py --dax "python实现/fogsim-0.4.0-B04/fogsim-0.4.0/dax" --methods SlackRouting --instances 1 --out /tmp/fog-nine.csv
python -m distributed.evaluate run --scales small --devices 3 --first-seed 90000 --count 1 --methods slack earliest --out /tmp/fog-one.csv
python -m distributed.evaluate run --out /tmp/public.csv
python -m distributed.evaluate run --first-seed 190000 --out /tmp/fresh.csv
python -m distributed.evaluate fixed path/to/instance.json --warmup 0 --method slack
python -m distributed.verify exact --out /tmp/tiny-exact.csv
python -m distributed.verify parity --out /tmp/parity.csv
python -m distributed.verify frozen --out /tmp/frozen-replay.csv
python -m pytest -q reproduction/distributed/test_protocol.py
```

矩阵实现批量计算“任务 × 候选节点”的延迟和价格。事件仍按 B04 的先后与同刻优先级执行。轨迹复核让同一个在线策略真正运行在原 B04 引擎内，逐任务比对目的地、派发时刻、开工时刻和完工时刻，并核对每个工作流、事件数和探测数。

### GPU 批量模拟

按[GPU 构建说明](../gpu/README.md#构建和核对)编译共享库并设置对应的环境变量。一个 GPU 工作组独立推进一条测试流，组内线程并行估计候选节点的完工时刻。工作组内的任务仍按同一事件时钟和预约顺序派发。GPU 实现的是本工作区实验报告使用的默认零控制延迟策略。非零控制延迟和消融配置沿用 CPU 模拟器。

从仓库根目录运行，沿用上方的 PYTHONPATH 和 DAX。批大小决定一次送入显卡的独立流数量，较大的批次需要更多主机和设备内存。

```bash
study_pkg="$PWD/python实现/fogsim-0.4.0-B04/fogsim-0.4.0"
python reproduction/run_baselines.py --engine musa --methods SlackRouting --instances 8 --batch-size 24 --dax "$study_pkg/dax" --out /tmp/musa-baselines.csv
python -m distributed.evaluate run --engine musa --scales small medium large --devices 1 2 3 --first-seed 90000 --count 30 --batch-size 24 --methods slack --out /tmp/musa-slack.csv
python -m distributed.evaluate fixed path/to/instance.json --engine musa --warmup 0
python -m distributed.verify_gpu verify --engine musa --batch-size 16 --out /tmp/musa-verified.json
python -m distributed.verify_gpu benchmark --engine musa --batch-size 24 --repeats 3 --out /tmp/musa-timing.json
```

两种硬件后端共享设备策略代码，在 NVIDIA 设备上选择 `--engine cuda`。验证入口核对冻结的逐任务轨迹摘要、工期、事件数和控制消息计数，并覆盖候选不交叠、跨移动设备和超大时钟等固定输入。计时入口在相同主机、相同预生成工作流上交替运行单进程 CPU 矩阵模拟与 GPU 批量模拟。GPU 墙钟包括打包、传输、执行和结果取回。实验表中的 `wall_seconds` 对 GPU 是整批墙钟按流数均摊。工作流生成和离线下界在这个计时区间之外。

三组计时均在 MTT S4000 和同机 Xeon Gold 6430 上完成。每批 24 条预生成测试流，取三次整批墙钟的中位数。

| 场景 | 单进程 NumPy | S4000 含打包、传输与取回 | 加速比 |
|---|---:|---:|---:|
| 小规模，1 台移动设备 | 3.078 秒 | 0.594 秒 | 5.18 倍 |
| 中规模，2 台移动设备 | 6.570 秒 | 1.685 秒 | 3.90 倍 |
| 大规模，3 台移动设备 | 17.833 秒 | 7.132 秒 | 2.50 倍 |

完整命令还要生成工作流、核对下界并写 CSV。同机交替运行三次 `distributed.evaluate run --methods slack`，除耗时栏外两端输出一致。九场景各 8 个种子（`--count 8`）时，4 进程 CPU 为 **8.04 秒**，GPU 以 `--batch-size 24` 运行是 **12.17 秒**。集中模拟大规模三设备的 96 条流（`--scales large --devices 3 --count 96`）时，4 进程 CPU 为 **20.06 秒**，GPU 以 `--batch-size 96` 运行是 **17.42 秒**。小批量可以直接选 CPU，大批量可利用更多并行的独立事件流。S4000 全量回归核对 540 条轨迹、1,270,120 项任务和 3,837,360 个事件。[实机三轮计时及核验数据](../gpu/benchmark/slack-routing/s4000.json)

### 实验口径

- 公开组使用种子 90000–90029。独立组使用 190000–190029。每组都覆盖 Small、Medium、Large 和一至三台移动设备。算法在两组评测之前已冻结。
- Small、Medium、Large 各有 40、60、120 台远端执行节点，边缘与云各占一半。三种规模分别预热 10、15、25 个工作流，计分 20、30、50 个。每台移动设备独立生成平均间隔为 100 秒的泊松到达流。
- 每个场景的 MTGP 完整预算为 1,000 个体、51 代、30 次独立演化。按种子配对比较全部演化的均值，并与仅按三条验证流选出的最强冻结规则比较。还记录了逐测试实例事后从 30 对规则中挑出的最好成绩。
- 对全部试次的工期比，在训练试次和测试种子两维分别重采样。验证优胜规则固定，按测试种子进行配对重采样。均使用 10,000 次重采样和 95% 百分位区间。验证优胜规则的配对胜负另给出精确符号检验及跨场景、跨测试组的 Holm 校正。
- 同序列对照在原 B04 引擎内保留验证优胜 MTGP 的排序树，只替换其路由。消融同时包括保持相同探测预算的最早完工、按队长分配和仅用发送端反馈。关闭容量代价、共享信息、反馈或预约时，各用同一批输入。
- 原 B04 的控制决策为零耗时。延迟实验在请求时取快照，将答复排入独立事件，延迟 0.05 秒或 1 秒才让发送端看到快照、确认目的地并允许上传。多个就绪批次可同时等待回复。同一发送端收到下一批回复时，仍记得自己在两者之间已确认的预约，其他发送端只能观察各自请求时的信息。分别统计请求、答复与目的地预约，完成反馈随实际结果返回。

五个原先没有满预算历史的场景另附原始训练输出，其余四个场景直接读取原仓库档案。下列命令可在已有实验目录上重新审计，也可在临时目录中从历史重新选择规则、回放验证和生成对照。纯 CPU 也能回放冻结的 GP 规则。若已按上级目录的说明配置原生后端，可把 `--engine python` 换为 `musa` 或 `cuda`。

```bash
study=reproduction/distributed/results
dax="python实现/fogsim-0.4.0-B04/fogsim-0.4.0/dax"
scratch=$(mktemp -d)
unzip -q "$study/mtgp-additional.zip" -d "$scratch/trials"
python -m distributed.mtgp collect --extra "$scratch/trials" --out "$scratch"
python -m distributed.mtgp replay --rules "$scratch/rules.json" --dax "$dax" --engine python --out "$scratch/mtgp-fresh.csv"
python -m distributed.hybrid --rules "$scratch/rules.json" --out "$scratch/hybrid.csv"
python -m distributed.workflow_metrics --rules "$scratch/rules.json" --out "$scratch/workflows.csv"
python -m distributed.burst --rules "$scratch/rules.json" --out "$scratch/burst.csv"
python -m distributed.indistinguishable --rules "$scratch/rules.json" --out "$scratch/indistinguishable.csv"
python reproduction/run_baselines.py --dax "$dax" --first-seed 190000 --out "$scratch/reference-heuristics-fresh.csv"
python -m distributed.controls run "$scratch"
python -m distributed.audit "$study"
python -m distributed.analyze "$study"
python -m distributed.controls summarize "$study"
python -m distributed.plot "$study"
```
