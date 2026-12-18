import json
import logging
import os
from pathlib import Path
import subprocess
from concurrent.futures import ThreadPoolExecutor
from threading import Event

import pytest
from WDL import Value
from WDL.runtime.backend.cli_subprocess import _SubprocessScheduler
from WDL.runtime.config import Loader

from miniwdl_hpc.backend import HPCContainer
from miniwdl_hpc.resources import resolve

GIB = 2**30
ROOT = Path(__file__).resolve().parents[1]


def test_slurm_caps():
    env = dict(SLURM_CPUS_PER_TASK="16", SLURM_CPUS_ON_NODE="96", SLURM_MEM_PER_CPU="2048")
    assert resolve(env) == ("slurm", {"cpu": 16, "mem_bytes": 32 * GIB})
    assert resolve(env, cpu="20", memory="8 GiB")[1] == {"cpu": 16, "mem_bytes": 8 * GIB}
    env["SLURM_MEM_PER_NODE"] = "4096"
    assert resolve(env, cpu="2", memory="8 GiB")[1] == {"cpu": 2, "mem_bytes": 4 * GIB}


@pytest.mark.parametrize("env", [
    {"LSB_MCPU_HOSTS": "node1 4"}, {"LSB_DJOB_NUMPROC": "4"},
    {"LSB_HOSTS": "node1 node1 node1 node1"},
])
def test_lsf(env):
    assert resolve(env, memory="2 GiB") == ("lsf", {"cpu": 4, "mem_bytes": 2 * GIB})
    with pytest.raises(ValueError, match="memory"):
        resolve(env)


@pytest.mark.parametrize("env,options", [
    ({}, {}), ({"SLURM_JOB_ID": "42"}, {}),
    ({"SLURM_CPUS_PER_TASK": "4", "SLURM_MEM_PER_NODE": "0"}, {}),
    ({"SLURM_NNODES": "2"}, {"cpu": "8", "memory": "4G"}),
    ({"LSB_MCPU_HOSTS": "n1 4 n2 4"}, {"memory": "4G"}),
    ({"SLURM_JOB_ID": "42", "LSB_JOBID": "1"}, {}),
    ({}, {"cpu": "0", "memory": "4G"}), ({}, {"cpu": "2", "memory": "-1"}),
])
def test_unsafe_allocations(env, options):
    with pytest.raises(ValueError):
        resolve(env, **options)


@pytest.mark.parametrize("scheduler", ["manual", "auto"])
def test_local_requires_both_limits(scheduler):
    with pytest.raises(ValueError, match="cpu"):
        resolve({}, scheduler, memory="4 GiB")
    with pytest.raises(ValueError, match="memory"):
        resolve({}, scheduler, cpu="2")
    assert resolve({}, scheduler, "2", "4 GiB") == ("manual", {"cpu": 2, "mem_bytes": 4 * GIB})


@pytest.fixture
def backend(monkeypatch, tmp_path):
    monkeypatch.setattr(HPCContainer, "_resource_limits", None)
    logger = logging.getLogger("test")
    cfg = Loader(logger, filenames=[], overrides={
        "hpc": {"scheduler": "manual", "cpu": "2", "memory": "2 GiB"}
    })
    return HPCContainer(cfg, "test", str(tmp_path)), logger


def test_reservations(backend):
    task, logger = backend
    task.process_runtime(logger, {})
    assert task.runtime_values["cpu"] == 1
    assert task.runtime_values["memory_reservation"] == 2 * GIB
    task.process_runtime(logger, {"cpu": Value.Int(96), "memory": Value.String("32 GiB")})
    assert task.runtime_values["cpu"] == 2
    assert task.runtime_values["memory_reservation"] == 2 * GIB


@pytest.mark.parametrize("cpu,memory", [(2, GIB), (1, 2 * GIB), (1, GIB)])
def test_shared_pool(backend, cpu, memory):
    task, logger = backend
    task.detect_resource_limits(task.cfg, logger)
    started, acquired = Event(), Event()

    def reserve():
        task.detect_resource_limits(task.cfg, logger)
        started.set()
        with _SubprocessScheduler(1, GIB):
            acquired.set()

    with ThreadPoolExecutor(1) as pool:
        with _SubprocessScheduler(cpu, memory):
            future = pool.submit(reserve)
            assert started.wait(3)
            if cpu == 1 and memory == GIB:
                assert acquired.wait(3)
            else:
                assert not acquired.wait(0.1)
        future.result(timeout=3)
        assert acquired.is_set()


@pytest.mark.parametrize("config,scheduler,variables,cpu,gib", [
    ("miniwdl.cfg", "slurm", dict(SLURM_CPUS_PER_TASK="1", SLURM_MEM_PER_NODE="1024"), 1, 1),
    ("miniwdl.cfg", "lsf", dict(LSB_MCPU_HOSTS="n1 1", MINIWDL__HPC__MEMORY="1 GiB"), 1, 1),
    ("local.cfg", "manual", {}, 2, 4),
    ("local.cfg", "manual", dict(MINIWDL__HPC__CPU="16", MINIWDL__HPC__MEMORY="64 GiB"), 16, 64),
])
def test_cli(tmp_path, config, scheduler, variables, cpu, gib):
    # Only emulate the external Singularity CLI for the fixed hello fixture.
    stub = tmp_path / "singularity"
    stub.write_text("""#!/bin/sh
case "$1" in
    --version) echo test ;;
    pull) touch "$2" ;;
    exec) cd work && exec /bin/sh ../command > ../stdout.txt 2> ../stderr.txt ;;
    *) exit 1 ;;
esac
""")
    stub.chmod(0o700)
    env = {k: v for k, v in os.environ.items()
           if not k.startswith(("MINIWDL_", "SLURM_", "LSB_"))}
    env.update(variables, MINIWDL__SINGULARITY__EXE=json.dumps([str(stub)]))
    result = subprocess.run(
        ["miniwdl", "run", "--verbose", "--cfg", ROOT / "examples" / config,
         ROOT / "examples/hello.wdl"],
        cwd=tmp_path, env=env, capture_output=True, text=True, timeout=45,
    )
    assert result.returncode == 0, result.stderr
    assert f"hpc scheduler={scheduler} cpu={cpu} mem_bytes={gib * GIB}" in result.stderr
    assert json.loads(result.stdout)["outputs"]["hello.greetings"] == ["hello 0", "hello 1"]
