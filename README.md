# miniwdl-hpc

[简体中文](README.zh-CN.md)

miniwdl-hpc gives each workflow a CPU and memory budget on a standalone
Linux machine or in a Slurm or LSF job.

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

**Local workflows can compete for the same machine.** A single miniwdl
process already schedules tasks by their reservations, but a large `scatter`
doesn't guarantee that the first sample will finish first. Running a separate
process per sample lets each workflow finish independently. Those processes
have separate resource pools and can each see the whole machine. Set a budget
per process and limit how many processes you launch at once.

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

The cluster commands load [examples/miniwdl.cfg](examples/miniwdl.cfg) with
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

### 3. Run the example

Choose one option below. The job must have access to the same working directory,
Python environment and Singularity executable. The [example](examples/hello.wdl)
uses the `ubuntu:22.04` image.

#### Local (no cluster scheduler)

[examples/local.cfg](examples/local.cfg) sets `scheduler = manual`, `cpu = 2`
and `memory = 4 GiB` under `[hpc]`. Both limits are required. Use the cluster
config inside Slurm or LSF jobs because manual mode ignores cluster limits.

```sh
miniwdl run --verbose --cfg examples/local.cfg examples/hello.wdl
```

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

Check the verbose log for `hpc scheduler=manual cpu=2 mem_bytes=4294967296`
locally, or `scheduler=slurm` or `scheduler=lsf` on a cluster.
The output JSON should contain `hello.greetings` with
the value `["hello 0", "hello 1"]`.

For real jobs, replace `examples/hello.wdl` in the submission command with
`single.wdl -i inputs/sample01.json`. Submit again with a different input
file for each sample. Match CPU and memory requests to your workflow.

## Running multiple samples locally

On a machine with 96 CPUs and 384 GiB RAM, five workflows at 16 CPUs and
64 GiB each budget 80 CPUs and 320 GiB in total. This leaves headroom for
the OS, miniwdl and containers. Adjust both limits and the process count to
fit your machine and any other workloads.

For a single-sample workflow `single.wdl` and one JSON file per sample in
`inputs/`, GNU `xargs -P 5` starts a new workflow whenever one of the five
finishes. Each sample gets its own output directory under `runs/`.

```sh
find inputs -maxdepth 1 -type f -name '*.json' -print0 |
  MINIWDL__HPC__CPU=16 MINIWDL__HPC__MEMORY="64 GiB" xargs -0 -r -n 1 -P 5 sh -c '
    sample=$(basename "$1" .json)
    exec miniwdl run --cfg examples/local.cfg --dir "runs/$sample" single.wdl -i "$1"
  ' sh
```

The launcher controls the number of processes. miniwdl-hpc schedules tasks
within each process and has no machine-wide queue.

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
