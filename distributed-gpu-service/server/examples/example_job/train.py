"""Tiny training example - confirms CUDA is wired up and writes a model file.

The server invokes the script as ``python train.py [args...]`` from inside
the job's ``src/`` directory, with ``CUDA_VISIBLE_DEVICES`` set to the
allocated devices and ``GPU_OUTPUT_DIR`` pointing at where to save artifacts.
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path

import torch
import torch.nn as nn


def main() -> None:
    p = argparse.ArgumentParser()
    p.add_argument("--steps", type=int, default=200)
    p.add_argument("--lr", type=float, default=1e-2)
    args = p.parse_args()

    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    print(f"using device: {device}")
    if device.type == "cuda":
        print(f"  name: {torch.cuda.get_device_name(0)}")

    torch.manual_seed(0)
    x = torch.randn(1024, 8, device=device)
    true_w = torch.randn(8, 1, device=device)
    y = x @ true_w + 0.1 * torch.randn(1024, 1, device=device)

    model = nn.Linear(8, 1).to(device)
    opt = torch.optim.SGD(model.parameters(), lr=args.lr)
    loss_fn = nn.MSELoss()

    for step in range(args.steps):
        pred = model(x)
        loss = loss_fn(pred, y)
        opt.zero_grad()
        loss.backward()
        opt.step()
        if step % 20 == 0:
            print(f"step {step:4d}  loss={loss.item():.4f}")

    out_dir = Path(os.environ.get("GPU_OUTPUT_DIR", "output"))
    out_dir.mkdir(parents=True, exist_ok=True)
    torch.save(model.state_dict(), out_dir / "model.pt")
    print(f"wrote {out_dir/'model.pt'}")


if __name__ == "__main__":
    main()
