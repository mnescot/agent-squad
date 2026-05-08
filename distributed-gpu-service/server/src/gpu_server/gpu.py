from __future__ import annotations

import logging
from dataclasses import dataclass

log = logging.getLogger(__name__)


@dataclass
class GpuInfo:
    index: int
    name: str
    total_memory_mb: int
    free_memory_mb: int
    compute_capability: str | None = None

    def to_dict(self) -> dict:
        return {
            "index": self.index,
            "name": self.name,
            "total_memory_mb": self.total_memory_mb,
            "free_memory_mb": self.free_memory_mb,
            "compute_capability": self.compute_capability,
        }


def list_gpus() -> tuple[bool, list[GpuInfo]]:
    """Return (cuda_available, [GpuInfo]).

    Tries pynvml first (fast, vendor-managed), falls back to torch.cuda. If
    neither library is installed (e.g. the server is running without the
    optional ``[gpu]`` extras for testing), returns ``(False, [])``.
    """

    try:
        import pynvml  # type: ignore[import-not-found]

        pynvml.nvmlInit()
        try:
            count = pynvml.nvmlDeviceGetCount()
            gpus: list[GpuInfo] = []
            for i in range(count):
                h = pynvml.nvmlDeviceGetHandleByIndex(i)
                name = pynvml.nvmlDeviceGetName(h)
                if isinstance(name, bytes):
                    name = name.decode()
                mem = pynvml.nvmlDeviceGetMemoryInfo(h)
                try:
                    major, minor = pynvml.nvmlDeviceGetCudaComputeCapability(h)
                    cc = f"{major}.{minor}"
                except pynvml.NVMLError:
                    cc = None
                gpus.append(
                    GpuInfo(
                        index=i,
                        name=name,
                        total_memory_mb=mem.total // (1024 * 1024),
                        free_memory_mb=mem.free // (1024 * 1024),
                        compute_capability=cc,
                    )
                )
            return True, gpus
        finally:
            pynvml.nvmlShutdown()
    except Exception as e:  # noqa: BLE001 - pynvml raises a wide tree
        log.debug("pynvml unavailable, falling back to torch: %s", e)

    try:
        import torch  # type: ignore[import-not-found]

        if not torch.cuda.is_available():
            return False, []
        gpus = []
        for i in range(torch.cuda.device_count()):
            props = torch.cuda.get_device_properties(i)
            free, total = torch.cuda.mem_get_info(i)
            gpus.append(
                GpuInfo(
                    index=i,
                    name=props.name,
                    total_memory_mb=total // (1024 * 1024),
                    free_memory_mb=free // (1024 * 1024),
                    compute_capability=f"{props.major}.{props.minor}",
                )
            )
        return True, gpus
    except Exception as e:  # noqa: BLE001
        log.warning("no CUDA backend available: %s", e)
        return False, []
