"""Run inference against the example model registered with ``gpuc register-model``."""

from __future__ import annotations

from gpu_client import GpuClient
from gpu_client.config import ClientConfig


def main() -> None:
    with GpuClient(ClientConfig.load()) as client:
        result = client.predict(
            "linreg",
            {"features": [0.1, 0.2, 0.3, 0.4, 0.5, 0.6, 0.7, 0.8]},
            version="1",
        )
        print(result)


if __name__ == "__main__":
    main()
