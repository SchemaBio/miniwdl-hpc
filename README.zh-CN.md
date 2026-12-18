# miniwdl-hpc

[English](README.md)

**一个工作流提交为一个作业，每个作业只用一个节点。** 在多节点集群中，Slurm 或 LSF 为每个作业选择节点。miniwdl-hpc 在该节点上通过 Singularity 执行工作流中的所有 Task。它们共享作业获配的 CPU 和内存，无需逐个提交到集群排队。

## miniwdl-hpc 解决了什么问题？

**每个 Task 都要排队，首个样本的完整结果可能迟迟出不来。** 假设一次提交 100 个样本，每个 WDL Task 都单独进入集群队列。在繁忙的集群上，样本 1 的最后一步可能排在其他几十个样本的前几步之后。集群一直在计算，用户却可能直到批次接近结束才拿到第一份完整结果。使用 miniwdl-hpc 时，每个样本的工作流只在集群排队一次。只要上游任务完成、作业内有足够的空闲资源，后续任务就可以启动。

**节点可见的资源可能远超作业配额。** 例如，Slurm 只给作业分配了 16 个 CPU，miniwdl 的 Singularity 后端却可能看到节点上的全部 96 个 CPU。按整台节点的资源安排并发，可能导致任务争抢 CPU，或使作业超出内存限制。miniwdl-hpc 按作业的 CPU 和内存预算调度。在 16 个 CPU、内存充足的情况下，两个各需 8 个 CPU 的 Task 可以并行，第三个需要等待资源释放。

要按样本独立交付结果，请为每个样本单独提交一个工作流。插件不会自动拆分包含多个样本的工作流。这种方式的代价是，即使某些步骤只用到少量资源，作业仍会保留已申请的配额。

## 快速开始

### 1. 安装

需要 Linux、Python 3.10 及以上版本和 Singularity。在仓库根目录执行以下命令，确保计算节点也能使用这个 Python 环境。插件依赖 miniwdl 的内部调度接口，当前适配 miniwdl 1.16.x。

```sh
python -m pip install .
miniwdl check examples/hello.wdl
```

### 2. 启用插件

以下提交命令通过 `--cfg` 加载 [examples/miniwdl.cfg](examples/miniwdl.cfg)。如果已有 miniwdl 配置文件，将以下设置合并进去，保留原有的 Singularity 配置。

```ini
[scheduler]
container_backend = hpc

[hpc]
scheduler = auto
cpu = auto
memory = auto
```

### 3. 提交示例工作流

根据集群选择下面一种提交方式。确保作业能访问当前工作目录、Python 环境和 Singularity 命令。[示例工作流](examples/hello.wdl) 使用 `ubuntu:22.04` 镜像。

#### Slurm

申请一个节点，启动一个 miniwdl 进程，为它分配 2 个 CPU 和 4 GiB 内存。

```sh
sbatch --nodes=1 --ntasks=1 --cpus-per-task=2 --mem=4G \
  --wrap='miniwdl run --verbose --cfg examples/miniwdl.cfg examples/hello.wdl'
```

#### LSF

通过 `span[hosts=1]` 将所有计算槽位分配到同一节点。请按所在集群的规则申请内存。示例假设队列已为作业分配至少 4 GiB 总内存。**环境变量 `MINIWDL__HPC__MEMORY` 只设置 miniwdl 的调度预算，不会向 LSF 申请内存。**

```sh
bsub -n 2 -R 'span[hosts=1]' \
  'MINIWDL__HPC__MEMORY="4 GiB" miniwdl run --verbose --cfg examples/miniwdl.cfg examples/hello.wdl'
```

### 4. 验证结果

在作业详细日志中查找 `hpc scheduler=slurm cpu=2 mem_bytes=4294967296`。使用 LSF 时，对应字段为 `scheduler=lsf`。输出 JSON 中的 `hello.greetings` 应为 `["hello 0", "hello 1"]`。

运行自己的工作流时，将提交命令中的 `examples/hello.wdl` 替换为 `single.wdl -i inputs/sample01.json`，按实际需求调整 CPU 和内存。每个样本换用各自的输入文件，单独提交一次。

## 资源识别与配置

* **调度器**　`[hpc]` 中的 `scheduler = auto` 会根据环境变量识别 Slurm 或 LSF。两者同时出现时，请显式指定 `slurm` 或 `lsf`。每份资源分配只运行一个 miniwdl 进程。插件检测到单个作业横跨多个节点时会报错。
* **Slurm**　CPU 取 `SLURM_CPUS_PER_TASK` 和 `SLURM_CPUS_ON_NODE` 中可用的较小值。总内存取 `SLURM_MEM_PER_NODE` 或 `SLURM_MEM_PER_CPU` 乘以检测到的 CPU 数。两者都有时取较小值。内存单位为 MiB，零视为未知。
* **LSF**　CPU 取 `LSB_MCPU_HOSTS`、`LSB_HOSTS` 和 `LSB_DJOB_NUMPROC` 中可用的最小槽位数。需显式指定作业总内存。
* **手动设置**　在 `[hpc]` 中填写 `cpu` 和 `memory`，或使用环境变量 `MINIWDL__HPC__CPU` 和 `MINIWDL__HPC__MEMORY`。这些值可以补充缺失的配额或降低已识别的上限。CPU 必须是正整数，内存使用 miniwdl 支持的格式，如 `8 GiB`。建议为工作流进程和容器开销预留余量。
* **集群作业之外**　必须同时指定 CPU 和内存。插件不会自动使用整台机器的资源。`scheduler = manual` 会忽略所有调度器信息，包括集群分配的上限。

## 并发与资源隔离

miniwdl 按 Task 声明的资源量决定哪些任务可以并行。建议将 `[task_runtime]` 的 `cpu_max` 和 `memory_max` 保持为默认值 0，让 miniwdl 自动将单个 Task 的预留量限制在资源池范围内。

未声明 CPU 的 Task 默认预留 1 个 CPU。内存缺失或为零时，该 Task 会独占整个内存池。需要并行时，请声明 `runtime.cpu` 和 `runtime.memory`，或在 `[task_runtime]` 的 `defaults` 中配置默认值。

调度预算不会强制限制进程的实际资源消耗，也不会自动修改工具的线程参数。请确保工具参数符合配额，并使用集群的 cgroups 实现强制资源隔离。

## 开发与测试

```sh
python -m pip install . pytest
pytest -q
```

测试使用真实的 miniwdl 调度器和命令行，模拟集群环境变量及 Singularity 命令。要验证实际的容器运行环境和集群调度，请在目标集群上提交上面的示例工作流。
