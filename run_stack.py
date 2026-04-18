#!/usr/bin/env python3
"""Pokreni agenta (`main.py`) i Streamlit dashboard u dva podprocesa — kao dva prozora na Windowsu.

    python run_stack.py

Okolina (opcionalno)::

    NETWATCH_STREAMLIT_ADDRESS   (zadano 0.0.0.0)
    NETWATCH_STREAMLIT_PORT      (zadano 8501)
    NETWATCH_STREAMLIT_HEADLESS  1 = --server.headless true (npr. Ubuntu bez GUI)

Zaustavljanje: **Ctrl+C** (oba procesa se gasi).
"""

from __future__ import annotations

import os
import signal
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent


def _streamlit_cmd() -> list[str]:
    cmd: list[str] = [
        sys.executable,
        "-m",
        "streamlit",
        "run",
        str(ROOT / "dashboard.py"),
        "--server.address",
        os.environ.get("NETWATCH_STREAMLIT_ADDRESS", "0.0.0.0"),
        "--server.port",
        os.environ.get("NETWATCH_STREAMLIT_PORT", "8501"),
    ]
    if os.environ.get("NETWATCH_STREAMLIT_HEADLESS", "").lower() in ("1", "true", "yes"):
        cmd.extend(["--server.headless", "true"])
    return cmd


def main() -> int:
    procs: list[subprocess.Popen[bytes]] = []

    def terminate_all() -> None:
        for p in procs:
            if p.poll() is None:
                p.terminate()
        deadline = time.monotonic() + 10.0
        for p in procs:
            while p.poll() is None and time.monotonic() < deadline:
                time.sleep(0.15)
        for p in procs:
            if p.poll() is None:
                p.kill()

    def handle_stop(_sig: int, _frame: object | None) -> None:
        terminate_all()
        sys.exit(0)

    signal.signal(signal.SIGINT, handle_stop)
    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, handle_stop)

    agent = subprocess.Popen([sys.executable, str(ROOT / "main.py")], cwd=str(ROOT))
    procs.append(agent)
    time.sleep(1.0)
    dash = subprocess.Popen(_streamlit_cmd(), cwd=str(ROOT))
    procs.append(dash)

    port = os.environ.get("NETWATCH_STREAMLIT_PORT", "8501")
    print("netwatch stack: agent + dashboard pokrenuti.")
    print(f"  Otvori dashboard: http://127.0.0.1:{port}/")
    print("  Zaustavi: Ctrl+C")

    try:
        while True:
            for p in procs:
                rc = p.poll()
                if rc is not None:
                    print(f"Jedan od podprocesa završio (exit {rc}); gasim ostale.")
                    terminate_all()
                    return int(rc) if rc is not None else 1
            time.sleep(0.4)
    except KeyboardInterrupt:
        terminate_all()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
