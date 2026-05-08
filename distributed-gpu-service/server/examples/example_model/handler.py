"""Example inference handler.

The InferenceManager imports this file once per worker, calls ``load`` once,
then ``predict`` per request. ``load`` returns whatever state ``predict``
wants (model, tokenizer, ...). ``payload`` is the JSON body the client
posted under ``payload``.
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

import torch
import torch.nn as nn


def load(model_dir: str) -> dict[str, Any]:
    device = torch.device("cuda" if torch.cuda.is_available() else "cpu")
    model = nn.Linear(8, 1).to(device)
    weights_path = Path(model_dir) / "model.pt"
    if weights_path.is_file():
        model.load_state_dict(torch.load(weights_path, map_location=device))
    model.eval()
    return {"model": model, "device": device}


def predict(state: dict[str, Any], payload: dict[str, Any]) -> dict[str, Any]:
    features = payload.get("features")
    if not isinstance(features, list):
        raise ValueError("payload.features must be a list of 8 numbers")
    x = torch.tensor([features], dtype=torch.float32, device=state["device"])
    with torch.no_grad():
        y = state["model"](x).cpu().tolist()[0]
    return {"prediction": y}
