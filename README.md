# miniwdl-hpc

[简体中文](README.zh-CN.md)

**One workflow per job, one node per workflow.** On a multi-node cluster,
Slurm or LSF places each job on an available node. Inside that job, miniwdl-hpc
runs all WDL tasks locally through Singularity. Tasks share the job's CPU and
memory budget without entering the cluster queue individually.

## What problems does miniwdl-hpc solve?

**Repeated queueing can delay the first complete sample.** Imagine submitting
100 samples to a busy cluster. If every WDL task enters the queue separately,
the final step for sample 1 may wait behind early steps for dozens of other
samples. The cluster stays busy, yet users may wait until late in the batch
to see the first result. With one job per sample, each workflow queues once.
As dependencies finish and resources free up within the job, the next tasks
can start without another trip through the cluster queue.

**The resources visible on a node can exceed the job allocation.** On a
96-CPU node, miniwdl's Singularity backend may see all 96 CPUs even when
Slurm grants the job only 16. Scheduling against the whole node can cause
CPU contention or push the job over its memory limit. miniwdl-hpc uses the
job's CPU and memory budget for scheduling. With 16 CPUs and enough memory,
two 8-CPU tasks can run together. A third waits for resources.

Submit one workflow per sample to deliver results independently. The plugin
does not split a batch workflow. The trade-off is that the job holds its
allocation even during steps that use fewer resources.

## Quick start

### 1. Install

Use Linux, Python 3.10+ and Singularity. Run these commands from the repository
root in an environment available on compute nodes. The plugin uses miniwdl's
private subprocess scheduler, so this release targets miniwdl 1.16.x.

```sh
python -m pip install .
miniwdl check examples/hello.wdl
```

### 2. Enable the backend

The commands below load [examples/miniwdl.cfg](examples/miniwdl.cfg) with
`--cfg`. To use your own config, merge these settings into it and keep
your existing Singularity settings.

```ini
[scheduler]
container_backend = hpc

[hpc]
scheduler = auto
cpu = auto
memory = auto
```

### 3. Submit the example

Choose your scheduler. The job must have access to the same working directory,
Python environment and Singularity executable. The [example](examples/hello.wdl)
uses the `ubuntu:22.04` image.

#### Slurm

Request one node and one miniwdl process with two CPUs.

```sh
sbatch --nodes=1 --ntasks=1 --cpus-per-task=2 --mem=4G \
  --wrap='miniwdl run --verbose --cfg examples/miniwdl.cfg examples/hello.wdl'
```

#### LSF

Keep all slots on one host with `span[hosts=1]`. Request memory using your site's policy. The example assumes your
queue grants at least 4 GiB total to the job. The environment variable only
sets the miniwdl budget and does not request memory from LSF.

```sh
bsub -n 2 -R 'span[hosts=1]' \
  'MINIWDL__HPC__MEMORY="4 GiB" miniwdl run --verbose --cfg examples/miniwdl.cfg examples/hello.wdl'
```

### 4. Verify the result

Check the verbose job log for `hpc scheduler=slurm cpu=2 mem_bytes=4294967296`
(or `scheduler=lsf`). The output JSON should contain `hello.greetings` with
the value `["hello 0", "hello 1"]`.

For real jobs, replace `examples/hello.wdl` in the submission command with
`single.wdl -i inputs/sample01.json`. Submit again with a different input
file for each sample. Match CPU and memory requests to your workflow.

## Budget rules

* `[hpc] scheduler = auto` detects Slurm or LSF from environment variables.
  Set `slurm` or `lsf` explicitly if both appear. Use one process per allocation.
  The plugin rejects jobs that visibly span multiple nodes.
* Slurm uses the smaller available value of `SLURM_CPUS_PER_TASK` and
  `SLURM_CPUS_ON_NODE`. It uses `SLURM_MEM_PER_NODE` or
  `SLURM_MEM_PER_CPU` multiplied by detected CPUs, taking the lower total
  if both exist. Values are interpreted in MiB. Zero is treated as unknown.
* LSF uses the smallest available slot count from `LSB_MCPU_HOSTS`,
  `LSB_HOSTS` and `LSB_DJOB_NUMPROC`. Specify total memory explicitly.
* Set `cpu` and `memory` in `[hpc]` or use `MINIWDL__HPC__CPU` and
  `MINIWDL__HPC__MEMORY`. These fill missing values or lower detected limits.
  CPU must be a positive integer. Memory follows miniwdl units, e.g. `8 GiB`.
  Leave headroom for the workflow process and container overhead.
* Outside a job, set both values. No automatic host-wide fallback is used.
  `scheduler = manual` ignores all scheduler metadata, including detected caps.

## What is enforced

miniwdl schedules concurrent tasks by their declared reservations. Leave
`[task_runtime]` options `cpu_max` and `memory_max` at zero for miniwdl's
automatic per-task clamping. A task without CPU reserves one core. Missing
or zero memory reserves the entire pool, serializing that task. Declare
`runtime.cpu` and `runtime.memory` or set appropriate `[task_runtime] defaults`
to permit concurrency.

Reservations do not enforce process limits or change tool thread arguments.
Use cluster cgroups for hard isolation and ensure tool settings fit the job.

## Development

```sh
python -m pip install . pytest
pytest -q
```

The tests use the real miniwdl scheduler and CLI with simulated allocation
variables and a Singularity stand-in for the hello workflow. Use the commands
above to verify the container runtime and scheduler on your cluster.
