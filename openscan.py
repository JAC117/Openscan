#!/usr/bin/env python3
"""Openscan Single-File Launcher.

Usage:
    python openscan.py              # Auto-setup, start server, and open browser
    python openscan.py --port 8080  # Use a custom port
    python openscan.py --no-browser # Start server without opening browser
    python openscan.py --rebuild    # Force rebuild of frontend bundle
"""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import sys
import threading
import time
import urllib.request
import webbrowser

ROOT_DIR = Path(__file__).resolve().parent
BACKEND_DIR = ROOT_DIR / "backend"
FRONTEND_DIR = ROOT_DIR / "frontend"
VENV_DIR = BACKEND_DIR / ".venv"


def venv_python() -> Path:
    if os.name == "nt":
        return VENV_DIR / "Scripts" / "python.exe"
    return VENV_DIR / "bin" / "python"


def ensure_backend_venv() -> Path:
    py = venv_python()
    if not py.exists():
        print("[Openscan] Creating Python virtual environment in backend/.venv ...")
        subprocess.run([sys.executable, "-m", "venv", str(VENV_DIR)], check=True)
        print("[Openscan] Installing backend dependencies ...")
        subprocess.run(
            [str(py), "-m", "pip", "install", "--upgrade", "pip"],
            check=True,
        )
        subprocess.run(
            [str(py), "-m", "pip", "install", "-e", str(BACKEND_DIR)],
            check=True,
        )
    else:
        # Quick check that openscan is importable in the existing venv
        check = subprocess.run(
            [str(py), "-c", "import openscan, uvicorn, fastapi"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        if check.returncode != 0:
            print("[Openscan] Installing missing backend dependencies ...")
            subprocess.run(
                [str(py), "-m", "pip", "install", "-e", str(BACKEND_DIR)],
                check=True,
            )
    return py


def ensure_frontend_build(*, force_rebuild: bool = False) -> None:
    dist_index = FRONTEND_DIR / "dist" / "index.html"
    if dist_index.exists() and not force_rebuild:
        return

    npm = (shutil.which("npm.cmd") if os.name == "nt" else None) or shutil.which("npm")
    if not npm:
        raise RuntimeError(
            "Node.js / npm is required only when rebuilding the frontend (--rebuild). "
            "Run 'git pull' to get the pre-built frontend/dist bundle, or install Node.js 20+ from https://nodejs.org."
        )

    if not (FRONTEND_DIR / "node_modules").exists():
        print("[Openscan] Installing frontend dependencies (npm install) ...")
        subprocess.run([npm, "install"], cwd=str(FRONTEND_DIR), check=True, shell=(os.name == "nt"))

    print("[Openscan] Building frontend production bundle (npm run build) ...")
    subprocess.run([npm, "run", "build"], cwd=str(FRONTEND_DIR), check=True, shell=(os.name == "nt"))


def find_available_port(preferred: int, host: str = "127.0.0.1") -> int:
    bind_host = host if host not in ("", "*") else "0.0.0.0"
    for port in (preferred, *range(preferred + 1, preferred + 20)):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
            try:
                sock.bind((bind_host, port))
                return port
            except OSError:
                continue
    return preferred


def open_browser_when_ready(url: str) -> None:
    health_url = f"{url}/api/v1/health"
    for _ in range(40):
        try:
            with urllib.request.urlopen(health_url, timeout=0.5) as resp:
                if resp.status == 200:
                    print(f"[Openscan] Ready! Opening {url} ...")
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)


def main() -> int:
    parser = argparse.ArgumentParser(description="Launch Openscan from a single command.")
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Preferred port (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser")
    parser.add_argument("--rebuild", action="store_true", help="Force rebuild of the frontend bundle")
    args = parser.parse_args()

    print("==========================================")
    print("  Openscan — Open-Source Ford/Mazda Tool  ")
    print("==========================================")

    py = ensure_backend_venv()
    ensure_frontend_build(force_rebuild=args.rebuild)

    port = find_available_port(args.port, host=args.host)
    client_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    url = f"http://{client_host}:{port}"

    if not args.no_browser:
        threading.Thread(target=open_browser_when_ready, args=(url,), daemon=True).start()

    print(f"[Openscan] Starting workstation server at {url} (bind={args.host}:{port}, Ctrl+C to stop)")
    cmd = [
        str(py),
        "-m",
        "uvicorn",
        "openscan.api.app:app",
        "--host",
        args.host,
        "--port",
        str(port),
        "--timeout-graceful-shutdown",
        "5",
    ]
    proc = subprocess.Popen(cmd, cwd=str(BACKEND_DIR))

    def _stop_child(signum: int | None = None) -> None:
        if proc.poll() is not None:
            return
        if os.name == "nt":
            proc.terminate()
        else:
            sig = signal.SIGINT if signum == signal.SIGINT else signal.SIGTERM
            proc.send_signal(sig)

    if hasattr(signal, "SIGTERM"):
        signal.signal(signal.SIGTERM, lambda signum, _frame: _stop_child(signum))

    try:
        while True:
            try:
                rc = proc.wait()
                return 0 if rc in (-signal.SIGTERM, -signal.SIGINT) else rc
            except KeyboardInterrupt:
                _stop_child(signal.SIGINT)
                print("\n[Openscan] Shutting down cleanly.")
                try:
                    proc.wait(timeout=10)
                except (subprocess.TimeoutExpired, KeyboardInterrupt):
                    proc.kill()
                    proc.wait()
                return 0
    finally:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(timeout=10)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait()


if __name__ == "__main__":
    raise SystemExit(main())
