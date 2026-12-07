# Openscan

An open-source, cross-platform Ford, Lincoln, and Mazda automotive diagnostics and **As-Built configuration** platform targeting modern CAN-based vehicles (2008+, HS-CAN 500 kbps & MS-CAN 125 kbps, ISO 15765-2/4 ISO-TP + ISO 14229 UDS).

> **Safety Warning**: Writing modified As-Built data to a vehicle's Electronic Control Units (ECUs) can alter safety-critical systems or cause module faults if done improperly. Openscan enforces **Read-Only Mode** by default for hardware adapters, automatic pre-write `.abt` backups, Ford checksum verification, and diff confirmation before every UDS `0x2E` write. Always keep a verified factory backup.

## Features

- **Hardware Transport Adapters**:
  - **ELM327 / STN11xx / STN2120** (OBDLink EX, vLinker FS, Wi-Fi ELM327): USB/Bluetooth serial port auto-discovery, Wi-Fi/TCP `socket://` support, and automatic electronic HS-CAN/MS-CAN switching on STN adapters.
  - **Linux SocketCAN** (`can0` / `vcan0`): Direct CAN interface support with pure-Python ISO-TP framing.
- **Standalone ECU Simulator (Separate Utility)**:
  - Runs independently via `openscan_sim.py` / `launch_simulator.bat` as an ELM327/STN2120 TCP bridge (`socket://127.0.0.1:35000`) for testing without a physical vehicle.
- **Dual-Mode As-Built Editor**:
  - **Plain-English Editor**: Searchable, categorized toggles & dropdowns powered by a schema-validated community YAML database.
  - **As-Built Hex Editor**: Authentic `726-27-01 | 0100 | 0001 | 0057` tabular hex grid with real-time Ford checksum calculation and diff highlighting.
- **DTC Diagnostics (UDS `0x19` / `0x14`)**:
  - Scan all HS-CAN & MS-CAN modules for ISO 14229 3-byte DTCs with Failure Type Byte (FTB), status bit flags, Ford-specific fault descriptions, recommended checks, and per-module or full-vehicle DTC clearing.
- **Mode 22 Live Data & Oscilloscope (UDS `0x22`)**:
  - Real-time multi-channel SVG oscilloscope, live KPI min/max readouts, community YAML PID definitions, and one-click CSV telemetry export.
- **Service Procedures (UDS `0x31` / `0x11`)**:
  - KOEO on-demand self-tests, Battery Monitoring System (BMS) reset (protected by Write Mode), and clean ECU soft/hard resets.
- **Backup, Compare & Restore**:
  - Import and compare both **FORScan `.abt`** text backups and **Motorcraft `.ab`** XML files.
  - Mandatory automatic timestamped `.abt` backups to `~/.openscan/backups/<VIN>/` before every write.
- **Live CAN / UDS Bus Monitor**:
  - Real-time WebSocket stream of raw CAN frames and decoded UDS services (`0x10`, `0x11`, `0x14`, `0x19`, `0x22`, `0x2E`, `0x31`, `0x3E`, `0x7F`).

## Quick Start (Single-File Launch)

### One-Command / One-Click Launch
- **Windows**: Double-click **`launch_openscan.bat`** (or run `python openscan.py`)
- **macOS / Linux**: Run **`python3 openscan.py`** (or `./openscan.py`)

`openscan.py` automatically creates the Python virtual environment, installs dependencies, builds the frontend UI on first launch, starts the local workstation server, and opens your browser.

Options:
```bash
python3 openscan.py --port 8080    # Use a custom port
python3 openscan.py --rebuild      # Rebuild frontend bundle
python3 openscan.py --no-browser   # Start headless without opening browser
```

### Development Mode (Manual)
```bash
cd backend && python3 -m venv .venv && source .venv/bin/activate && pip install -e ".[dev]"
uvicorn openscan.api.app:app --reload --port 8000
```
```bash
cd frontend && npm install && npm run dev
```

### Run Tests
```bash
cd backend
pytest -v
```

## Contributing Community Definitions

Vehicle and module As-Built definitions live in `database/vehicles/*.yaml` and are validated against `database/schema/vehicle_profile.schema.json`. Submit a PR with new vehicle profiles or verified bitfield definitions and run `pytest tests/test_database.py` to validate.

## License

MIT License — see [LICENSE](LICENSE).
