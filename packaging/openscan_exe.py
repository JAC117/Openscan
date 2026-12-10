#!/usr/bin/env python3
"""Standalone executable entrypoint for Openscan (compiled via PyInstaller)."""

from __future__ import annotations

import argparse
import multiprocessing
import os
from pathlib import Path
import socket
import sys
import threading
import time
import urllib.request
import webbrowser


def _ensure_backend_on_path() -> None:
    """Allow running this entrypoint directly from source as well as frozen."""
    if not getattr(sys, "frozen", False):
        backend_dir = Path(__file__).resolve().parents[1] / "backend"
        if backend_dir.is_dir() and str(backend_dir) not in sys.path:
            sys.path.insert(0, str(backend_dir))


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
    for _ in range(60):
        try:
            with urllib.request.urlopen(health_url, timeout=0.5) as resp:
                if resp.status == 200:
                    print(f"[Openscan] Ready! Opening {url} ...")
                    webbrowser.open(url)
                    return
        except Exception:
            time.sleep(0.25)


def main() -> int:
    multiprocessing.freeze_support()
    _ensure_backend_on_path()

    parser = argparse.ArgumentParser(
        prog="Openscan",
        description="Openscan — Open-Source Ford/Lincoln/Mazda As-Built & UDS Diagnostics",
    )
    parser.add_argument("--host", default="127.0.0.1", help="Bind host (default: 127.0.0.1)")
    parser.add_argument("--port", type=int, default=8000, help="Preferred port (default: 8000)")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open the web browser")
    parser.add_argument("--backup-dir", type=Path, default=None, help="Custom directory for As-Built backups")
    args = parser.parse_args()

    print("==========================================")
    print("  Openscan — Open-Source Ford/Mazda Tool  ")
    print("==========================================")

    import uvicorn
    from openscan.api.app import create_app

    app = create_app(backup_dir=args.backup_dir)
    port = find_available_port(args.port, host=args.host)
    client_host = "127.0.0.1" if args.host in ("0.0.0.0", "::", "") else args.host
    url = f"http://{client_host}:{port}"

    if not args.no_browser:
        threading.Thread(target=open_browser_when_ready, args=(url,), daemon=True).start()

    backup_root = args.backup_dir or (Path.home() / ".openscan" / "backups")
    print(f"[Openscan] Workstation URL : {url}")
    print(f"[Openscan] Backups Folder  : {backup_root}")
    print("[Openscan] Press Ctrl+C or close this window to stop.\n")

    try:
        uvicorn.run(
            app,
            host=args.host,
            port=port,
            log_level="info",
            access_log=False,
            timeout_graceful_shutdown=5,
        )
        return 0
    except KeyboardInterrupt:
        print("\n[Openscan] Shutting down cleanly.")
        return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except SystemExit:
        raise
    except Exception as exc:
        import traceback

        traceback.print_exc()
        print(f"\n[Openscan] Fatal startup error: {exc}")
        if os.name == "nt" and sys.stdin and sys.stdin.isatty():
            input("Press Enter to close...")
        raise SystemExit(1)
