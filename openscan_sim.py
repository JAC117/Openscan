#!/usr/bin/env python3
"""Openscan Standalone Virtual Ford ECU Simulator + FORScan Communications Inspector.

Runs completely separately from the main Openscan application and exposes:
  1. FORScan-compatible ELM327 / STN2120 TCP endpoint (default: 127.0.0.1:35000)
  2. Simulator Web UI & Live Communications Inspector (default: http://127.0.0.1:35001)
     to switch vehicles, upload real .abt / .ab / Master_Backup.zip dumps, and read/export
     all AT/ST/OBD-II/UDS traffic exchanged with FORScan or Openscan.

Usage:
    python openscan_sim.py
    python openscan_sim.py --profile ford_everest_2022_2026 --log-file forscan_capture.jsonl
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys
import threading
import time
import webbrowser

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

    import uvicorn

    from openscan.database.loader import VehicleDatabase
    from simulator.elm327_tcp_server import Elm327TcpSimulatorServer
    from simulator.web_ui import create_simulator_app

    db = VehicleDatabase()
    profile_ids = ["blank_vehicle", *[p.id for p in db.list_profiles()]]

    parser = argparse.ArgumentParser(description="Openscan Standalone Virtual Ford ECU Simulator (FORScan-ready)")
    parser.add_argument(
        "--profile",
        default="ford_f150_2015_2020",
        choices=profile_ids,
        help="Initial vehicle profile to simulate",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=35000, help="ELM327/STN TCP port (default: 35000)")
    parser.add_argument("--ui-port", type=int, default=35001, help="Config & Comms Inspector UI port (default: 35001)")
    parser.add_argument("--voltage", type=float, default=12.6, help="Simulated battery voltage for ATRV/STVR (default: 12.6)")
    parser.add_argument("--log-file", default=None, help="Optional path to append all captured traffic as JSONL")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the config UI")
    args = parser.parse_args()

    server = Elm327TcpSimulatorServer(
        profile_id=args.profile,
        host=args.host,
        port=args.port,
        battery_voltage=args.voltage,
        log_file=args.log_file,
    )
    server.start()

    ui_url = f"http://{args.host}:{args.ui_port}"
    print("============================================================")
    print("  Openscan Standalone Virtual Ford ECU Simulator (FORScan)  ")
    print("============================================================")
    print(f"  Vehicle     : {server.profile.display_name}")
    print(f"  VIN         : {server.active_vin}")
    print(f"  Battery     : {server.battery_voltage:.1f}V")
    print(f"  ELM/STN TCP : {server.url}")
    print(f"  Inspector UI: {ui_url}")
    if args.log_file:
        print(f"  Log File    : {args.log_file}")
    print("------------------------------------------------------------")
    print("  FORScan Setup (Windows):")
    print("    Settings -> Connection -> Type: WiFi")
    print(f"    IP Address: {args.host}   Port: {server.actual_port}")
    print("  Open Inspector UI to watch & export all live traffic.")
    print("  Press Ctrl+C to stop the simulator.")
    print("============================================================")

    if not args.no_browser:
        def _open() -> None:
            time.sleep(0.8)
            webbrowser.open(ui_url)
        threading.Thread(target=_open, daemon=True).start()

    ui_app = create_simulator_app(server)
    try:
        uvicorn.run(
            ui_app,
            host=args.host,
            port=args.ui_port,
            log_level="warning",
            timeout_graceful_shutdown=5,
        )
    except KeyboardInterrupt:
        pass
    finally:
        print("\n[Simulator] Stopping...")
        server.stop()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
