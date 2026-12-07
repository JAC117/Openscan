#!/usr/bin/env python3
"""Openscan Standalone Virtual Ford ECU Simulator.

Runs completely separately from the main Openscan application and exposes
an ELM327 / STN2120-compatible TCP endpoint (default: socket://127.0.0.1:35000).

Usage:
    python openscan_sim.py
    python openscan_sim.py --profile ford_mustang_2015_2023 --port 35000
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
VENV_DIR = BACKEND_DIR / ".venv"


def _ensure_in_venv() -> None:
    """Re-exec inside backend/.venv if available so dependencies are guaranteed."""
    py = VENV_DIR / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    if py.exists() and Path(sys.prefix).resolve() != VENV_DIR.resolve():
        raise SystemExit(subprocess.call([str(py), str(Path(__file__).resolve()), *sys.argv[1:]]))


def main() -> int:
    _ensure_in_venv()
    sys.path.insert(0, str(BACKEND_DIR))
    sys.path.append(str(ROOT_DIR))

    from openscan.database.loader import VehicleDatabase
    from simulator.elm327_tcp_server import Elm327TcpSimulatorServer

    db = VehicleDatabase()
    profile_ids = [p.id for p in db.list_profiles()]

    parser = argparse.ArgumentParser(description="Openscan Standalone Virtual Ford ECU Simulator")
    parser.add_argument(
        "--profile",
        default="ford_f150_2015_2020",
        choices=profile_ids,
        help="Vehicle profile to simulate",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=35000, help="TCP port (default: 35000)")
    args = parser.parse_args()

    server = Elm327TcpSimulatorServer(profile_id=args.profile, host=args.host, port=args.port)
    server.start()

    print("========================================================")
    print("  Openscan Standalone Virtual Ford ECU Simulator (STN)  ")
    print("========================================================")
    print(f"  Vehicle : {server.profile.display_name}")
    print(f"  VIN     : {server.profile.sample_vin}")
    print(f"  Modules : {len(server.profile.modules)} (HS-CAN & MS-CAN)")
    print(f"  Endpoint: {server.url}")
    print("--------------------------------------------------------")
    print("  In Openscan, select 'ELM327 / STN Wi-Fi / TCP' and")
    print(f"  connect to: {server.url}")
    print("  Press Ctrl+C to stop the simulator.")
    print("========================================================")

    try:
        while True:
            time.sleep(1.0)
    except KeyboardInterrupt:
        print("\n[Simulator] Stopping...")
        server.stop()
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
