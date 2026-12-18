import os
import threading

from WDL import Error
from WDL.runtime.backend.cli_subprocess import _SubprocessScheduler
from WDL.runtime.backend.singularity import SingularityContainer

from .resources import resolve


class HPCContainer(SingularityContainer):
    # The upstream subprocess pool is shared by all tasks in this interpreter.
    _resource_limits = None
    _init_lock = threading.Lock()

    @classmethod
    def detect_resource_limits(cls, cfg, logger):
        with cls._init_lock:
            if cls._resource_limits is None:
                options = {k: cfg.get("hpc", k, "auto") for k in ("scheduler", "cpu", "memory")}
                try:
                    scheduler, limits = resolve(os.environ, **options)
                except ValueError as exc:
                    raise Error.RuntimeError(str(exc)) from exc
                _SubprocessScheduler.global_init(limits)
                cls._resource_limits = limits
                logger.info("hpc scheduler=%s cpu=%d mem_bytes=%d",
                            scheduler, limits["cpu"], limits["mem_bytes"])
            return cls._resource_limits

    def process_runtime(self, logger, runtime_eval):
        super().process_runtime(logger, runtime_eval)
        limits = self.detect_resource_limits(self.cfg, logger)
        values = self.runtime_values
        values.setdefault("cpu", 1)
        if not values.get("memory_reservation"):
            values["memory_reservation"] = limits["mem_bytes"]
            logger.warning("No positive runtime.memory, reserving the full hpc memory pool")
        if values["cpu"] > limits["cpu"] or values["memory_reservation"] > limits["mem_bytes"]:
            raise Error.RuntimeError(
                "task exceeds hpc allocation, check [task_runtime] cpu_max and memory_max"
            )
