"""``gpuc`` - command-line client for the distributed GPU service."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
from pathlib import Path

from rich.console import Console
from rich.table import Table

from .client import GpuClient
from .config import ClientConfig

console = Console()
err_console = Console(stderr=True, style="red")


def _build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="gpuc", description=__doc__)
    p.add_argument("--server", help="GPU server URL (overrides config)")
    p.add_argument("--token", help="API token (overrides config)")
    p.add_argument("--config", help="Path to config TOML")

    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("health", help="Server health check")
    sub.add_parser("gpus", help="List GPUs on the server")

    sj = sub.add_parser("submit", help="Submit a job")
    sj.add_argument("dir", help="Job directory (entrypoint + requirements.txt)")
    sj.add_argument("-n", "--name", required=True)
    sj.add_argument("-e", "--entrypoint", default="train.py")
    sj.add_argument("--gpus", type=int, default=1)
    sj.add_argument("--timeout", type=int, default=None)
    sj.add_argument("--no-install", action="store_true")
    sj.add_argument("--no-follow", action="store_true")
    sj.add_argument(
        "--arg", action="append", default=[], help="Repeatable: passed to entrypoint"
    )
    sj.add_argument(
        "--env", action="append", default=[], help="KEY=VALUE, repeatable"
    )

    sub.add_parser("jobs", help="List recent jobs")

    gj = sub.add_parser("job", help="Show one job")
    gj.add_argument("job_id")

    cj = sub.add_parser("cancel", help="Cancel a job")
    cj.add_argument("job_id")

    lj = sub.add_parser("logs", help="Stream logs for a running or finished job")
    lj.add_argument("job_id")

    da = sub.add_parser("get", help="Download a job artifact")
    da.add_argument("job_id")
    da.add_argument("remote", help="Remote path (relative to output/)")
    da.add_argument("local", help="Local destination path")

    rm = sub.add_parser("register-model", help="Upload a model")
    rm.add_argument("dir")
    rm.add_argument("-n", "--name", required=True)
    rm.add_argument("-v", "--version", default="1")

    sub.add_parser("models", help="List registered models")

    pi = sub.add_parser("predict", help="Run inference")
    pi.add_argument("model")
    pi.add_argument("--version", default="1")
    pi.add_argument(
        "--payload", help="JSON string", required=True
    )

    return p


async def _stream_logs(client: GpuClient, job_id: str) -> int:
    last_status = None
    last_exit = None
    async for frame in client.astream_logs(job_id):
        kind = frame.get("stream")
        if kind == "control" and frame.get("event") == "ended":
            last_status = frame.get("status")
            last_exit = frame.get("exit_code")
            console.print(
                f"[bold]job ended[/bold]: status={last_status} exit={last_exit}"
            )
            continue
        line = frame.get("line", "")
        style = "red" if kind == "stderr" else None
        console.print(line, style=style, highlight=False)
    return 0 if last_status == "succeeded" else 1


def main(argv: list[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    try:
        cfg = ClientConfig.load(
            Path(args.config) if args.config else None,
            server_url=args.server,
            token=args.token,
        )
    except RuntimeError as e:
        err_console.print(str(e))
        return 2

    with GpuClient(cfg) as client:
        try:
            return _dispatch(client, args)
        except Exception as e:  # noqa: BLE001
            err_console.print(f"error: {e}")
            return 1


def _dispatch(client: GpuClient, args: argparse.Namespace) -> int:
    if args.cmd == "health":
        console.print_json(data=client.health())
        return 0

    if args.cmd == "gpus":
        info = client.gpus()
        if not info["cuda_available"]:
            console.print("[yellow]CUDA not available on server[/yellow]")
            return 0
        t = Table(title=f"{info['device_count']} GPU(s)")
        for col in ("idx", "name", "free / total (MB)", "compute"):
            t.add_column(col)
        for d in info["devices"]:
            t.add_row(
                str(d["index"]),
                d["name"],
                f"{d['free_memory_mb']} / {d['total_memory_mb']}",
                d.get("compute_capability") or "?",
            )
        console.print(t)
        return 0

    if args.cmd == "submit":
        env = {}
        for kv in args.env:
            if "=" not in kv:
                err_console.print(f"--env must be KEY=VALUE, got {kv!r}")
                return 2
            k, v = kv.split("=", 1)
            env[k] = v
        spec = {
            "name": args.name,
            "entrypoint": args.entrypoint,
            "args": args.arg,
            "env": env,
            "gpus": args.gpus,
            "install_requirements": not args.no_install,
        }
        if args.timeout:
            spec["timeout_seconds"] = args.timeout
        result = client.submit_job(args.dir, spec, follow=False)
        job_id = result["job_id"]
        console.print(f"submitted [bold]{job_id}[/bold]")
        if args.no_follow:
            return 0
        return asyncio.run(_stream_logs(client, job_id))

    if args.cmd == "jobs":
        out = client.list_jobs()
        t = Table(title="jobs")
        for col in ("id", "name", "status", "submitted", "exit"):
            t.add_column(col)
        for j in out["jobs"]:
            t.add_row(
                j["id"],
                j["name"],
                j["status"],
                j["submitted_at"],
                str(j["exit_code"]) if j["exit_code"] is not None else "-",
            )
        console.print(t)
        return 0

    if args.cmd == "job":
        console.print_json(data=client.get_job(args.job_id))
        return 0

    if args.cmd == "cancel":
        client.cancel_job(args.job_id)
        console.print(f"cancelled {args.job_id}")
        return 0

    if args.cmd == "logs":
        return asyncio.run(_stream_logs(client, args.job_id))

    if args.cmd == "get":
        path = client.download_artifact(args.job_id, args.remote, args.local)
        console.print(f"wrote {path}")
        return 0

    if args.cmd == "register-model":
        out = client.register_model(args.name, args.version, args.dir)
        console.print(f"registered {out['name']}:{out['version']}")
        return 0

    if args.cmd == "models":
        out = client.list_models()
        t = Table(title="models")
        t.add_column("name")
        t.add_column("version")
        for m in out["models"]:
            t.add_row(m["name"], m["version"])
        console.print(t)
        return 0

    if args.cmd == "predict":
        try:
            payload = json.loads(args.payload)
        except json.JSONDecodeError as e:
            err_console.print(f"--payload must be JSON: {e}")
            return 2
        out = client.predict(args.model, payload, version=args.version)
        console.print_json(data=out)
        return 0

    return 2


if __name__ == "__main__":
    sys.exit(main())
