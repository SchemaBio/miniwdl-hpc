"""Resolve a single-node allocation without querying the scheduler."""

from collections.abc import Mapping

from WDL._util import parse_byte_size


def positive(value: str, name: str) -> int:
    if not value.isdecimal() or int(value) < 1:
        raise ValueError(f"{name} must be a positive integer, got {value!r}")
    return int(value)


def slurm(env):
    for key in ("SLURM_JOB_NUM_NODES", "SLURM_NNODES", "SLURM_STEP_NUM_NODES"):
        if key in env and positive(env[key], key) != 1:
            raise ValueError("hpc requires a single Slurm node")
    cpus = [positive(env[k], k) for k in ("SLURM_CPUS_PER_TASK", "SLURM_CPUS_ON_NODE")
            if k in env]
    cpu = min(cpus, default=None)
    # Per-CPU memory refers to allocated CPUs, before any user CPU cap.
    memory = []
    for key, factor in (("SLURM_MEM_PER_NODE", 1), ("SLURM_MEM_PER_CPU", cpu)):
        if key in env and factor and env[key] != "0":
            memory.append(positive(env[key], key) * factor * 2**20)
    return cpu, min(memory, default=None)


def lsf(env):
    slots = []
    if "LSB_MCPU_HOSTS" in env:
        fields = env["LSB_MCPU_HOSTS"].split()
        if len(fields) != 2:
            raise ValueError("expected a single host and slot count in LSB_MCPU_HOSTS")
        slots.append(positive(fields[1], "LSB_MCPU_HOSTS"))
    if "LSB_HOSTS" in env:
        hosts = env["LSB_HOSTS"].split()
        if len(set(hosts)) != 1:
            raise ValueError("expected a single host in LSB_HOSTS")
        slots.append(len(hosts))
    if "LSB_DJOB_NUMPROC" in env:
        slots.append(positive(env["LSB_DJOB_NUMPROC"], "LSB_DJOB_NUMPROC"))
    # LSF memory requests can be per job, host or slot depending on site policy.
    return min(slots, default=None), None


def resolve(env: Mapping[str, str], scheduler="auto", cpu="auto", memory="auto"):
    scheduler = scheduler.lower()
    if scheduler == "auto":
        has_slurm = any(k.startswith("SLURM_") for k in env)
        has_lsf = any(k in env for k in ("LSB_JOBID", "LSB_HOSTS", "LSB_MCPU_HOSTS",
                                         "LSB_DJOB_NUMPROC"))
        if has_slurm and has_lsf:
            raise ValueError("ambiguous allocation, set [hpc] scheduler to slurm or lsf")
        scheduler = "slurm" if has_slurm else "lsf" if has_lsf else "manual"
    if scheduler == "slurm":
        cores, size = slurm(env)
    elif scheduler == "lsf":
        cores, size = lsf(env)
    elif scheduler == "manual":
        cores, size = None, None
    else:
        raise ValueError("[hpc] scheduler must be auto, slurm, lsf or manual")

    if cpu != "auto":
        cap = positive(cpu, "[hpc] cpu")
        cores = min(cores, cap) if cores else cap
    if memory != "auto":
        try:
            cap = parse_byte_size(memory)
            if cap <= 0:
                raise ValueError()
        except (ValueError, OverflowError) as exc:
            raise ValueError("set [hpc] memory to a positive size such as 8 GiB") from exc
        size = min(size, cap) if size else cap
    if not cores or not size:
        missing = "cpu" if not cores else "memory"
        raise ValueError(f"cannot detect {scheduler} {missing}, set [hpc] {missing} explicitly")
    return scheduler, {"cpu": cores, "mem_bytes": size}
