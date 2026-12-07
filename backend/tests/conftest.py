"""Shared pytest fixtures for Openscan tests using the standalone TCP ELM327 simulator."""

from __future__ import annotations

from pathlib import Path
import sys

import pytest

# Make standalone simulator/ package importable during tests (append so root openscan.py never shadows backend/openscan)
REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.append(str(REPO_ROOT))

from simulator.elm327_tcp_server import Elm327TcpSimulatorServer  # noqa: E402


@pytest.fixture()
def standalone_sim_url() -> str:
    """Start a standalone TCP ELM327/STN simulator on an ephemeral port for integration tests."""
    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    server.start()
    try:
        yield server.url
    finally:
        server.stop()
