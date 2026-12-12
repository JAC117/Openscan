"""Tests verifying FORScan-compatible ELM327/STN2120 emulation and live communications capture/export."""

from __future__ import annotations

import json
from pathlib import Path
import socket

from fastapi.testclient import TestClient

from simulator.elm327_tcp_server import Elm327TcpSimulatorServer
from simulator.web_ui import create_simulator_app


def _send_elm(sock: socket.socket, cmd: str) -> str:
    sock.sendall((cmd + "\r").encode("ascii"))
    buf = b""
    while not buf.endswith(b">"):
        chunk = sock.recv(4096)
        if not chunk:
            break
        buf += chunk
    return buf.decode("ascii", errors="ignore").replace(">", "").strip()


def test_forscan_handshake_obd2_and_functional_7df(tmp_path: Path) -> None:
    log_file = tmp_path / "forscan_capture.jsonl"
    server = Elm327TcpSimulatorServer(
        profile_id="ford_everest_2022_2026",
        host="127.0.0.1",
        port=0,
        battery_voltage=12.8,
        log_file=log_file,
    )
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as sock:
            # 1. FORScan ELM327 + STN2120 identification & voltage check
            assert _send_elm(sock, "ATZ") == "ELM327 v2.3"
            # Echo is ON right after ATZ, so ATE0 echoes itself before turning echo off
            ate0_resp = _send_elm(sock, "ATE0")
            assert "OK" in ate0_resp
            assert _send_elm(sock, "ATL0") == "OK"
            assert _send_elm(sock, "ATS1") == "OK"
            assert _send_elm(sock, "ATH0") == "OK"
            assert _send_elm(sock, "ATI") == "ELM327 v2.3"
            assert _send_elm(sock, "AT@1") == "OBDII to RS232 Interpreter"
            assert _send_elm(sock, "ATRV") == "12.8V"
            assert "STN2120" in _send_elm(sock, "STI")
            assert "OBDLink EX r1.0" in _send_elm(sock, "STDI")
            assert _send_elm(sock, "STSN") == "113010987654"
            assert _send_elm(sock, "STMFR") == "ScanTool.net"

            # Protocol queries
            assert _send_elm(sock, "ATSP0") == "OK"
            assert _send_elm(sock, "ATDP") == "ISO 15765-4 (CAN 11/500)"
            assert _send_elm(sock, "ATDPN") == "A6"
            assert _send_elm(sock, "STP33") == "OK"
            assert _send_elm(sock, "STPR") == "33"
            assert "500 kbaud" in _send_elm(sock, "STPRS")
            assert _send_elm(sock, "STPBRR") == "500000"

            # 2. Functional 0x7DF OBD-II Mode 01 (with trailing expected-frame-count digit "01001"!)
            assert _send_elm(sock, "ATSH7DF") == "OK"
            pid00 = _send_elm(sock, "01001")
            assert pid00.startswith("41 00 ")

            pid01 = _send_elm(sock, "0101")
            assert pid01.startswith("41 01 ")

            pid0c = _send_elm(sock, "010C")
            assert pid0c.startswith("41 0C ")

            # 3. Functional 0x7DF OBD-II Mode 09 VIN (ATH0 + ATCAF1 multi-frame 0:/1:/2: output)
            vin_resp = _send_elm(sock, "0902")
            assert "014" in vin_resp
            assert "0: 49 02 01" in vin_resp
            # Extract hex bytes from lines starting with "N:" and verify ASCII VIN
            hex_bytes = bytearray()
            for line in vin_resp.splitlines():
                if ":" in line:
                    hex_bytes.extend(bytes.fromhex(line.split(":", 1)[1].strip()))
            assert bytes(hex_bytes[3:20]).decode("ascii") == "MNARXXMAWR0000001"

            # Mode 09 Cal ID & ECU Name
            assert "49 04 01" in _send_elm(sock, "0904")
            assert "49 0A 01" in _send_elm(sock, "090A")

            # 4. Switch to ATH1 + ATS0 and test UDS multi-DID 0x22, 0x19 subfunctions, 0x27 Security Access, 0x3E 0x80
            assert _send_elm(sock, "ATH1") == "OK"
            assert _send_elm(sock, "ATS0") == "OK"
            assert _send_elm(sock, "ATSH726") == "OK"
            assert _send_elm(sock, "ATCRA72E") == "OK"

            # Multi-DID 0x22: Part Number (F113) + Active Session (D100) + ECU Serial (F18C)
            multi_did = _send_elm(sock, "22F113D100F18C")
            assert "72E10" in multi_did  # ISO-TP First Frame from BCM (0x72E)
            assert "62F113" in multi_did

            # UDS 0x19 subfunction 0x01 (DTC count) and 0x0A (supported DTCs)
            dtc_cnt = _send_elm(sock, "1901FF")
            assert "5901FF01" in dtc_cnt
            dtc_sup = _send_elm(sock, "190A")
            assert "590AFF" in dtc_sup

            # UDS 0x27 Security Access (Request Seed -> Send Key -> Request Seed again returns 000000)
            seed_resp = _send_elm(sock, "2701")
            assert "6701" in seed_resp
            key_resp = _send_elm(sock, "2702AABBCC")
            assert "6702" in key_resp
            unlocked_seed = _send_elm(sock, "2701")
            assert "6701000000" in unlocked_seed

            # UDS 0x3E 0x80 (TesterPresent with suppressPositiveResponse)
            assert _send_elm(sock, "ATR0") == "OK"
            assert _send_elm(sock, "3E80") == ""
            assert _send_elm(sock, "ATR1") == "OK"

            # Unhandled / bad command triggers '?' and gets flagged as unknown in logs
            assert _send_elm(sock, "ZZZZ") == "?"

        # Verify JSONL file was written with all captured exchanges
        assert log_file.exists()
        jsonl_lines = [json.loads(line) for line in log_file.read_text(encoding="utf-8").splitlines() if line.strip()]
        assert len(jsonl_lines) >= 25
        assert any(e["raw_tx"] == "0902" and "MNARXXMAWR0000001" in e["rx_summary"] for e in jsonl_lines)
        assert any(e["raw_tx"] == "ZZZZ" and e["unknown"] is True for e in jsonl_lines)

        # Verify Web UI REST + Export + WebSocket endpoints
        sim_app = create_simulator_app(server)
        with TestClient(sim_app) as client:
            logs_res = client.get("/api/sim/logs").json()
            assert logs_res["count"] >= 25

            unknown_res = client.get("/api/sim/logs?only_unknown=true").json()
            assert any(e["raw_tx"] == "ZZZZ" for e in unknown_res["entries"])

            obd_res = client.get("/api/sim/logs?kind=OBD2&search=0902").json()
            assert obd_res["count"] == 1
            assert obd_res["entries"][0]["kind"] == "OBD2"

            # Export txt / json / csv
            txt_exp = client.get("/api/sim/logs/export?format=txt")
            assert txt_exp.status_code == 200
            assert "MNARXXMAWR0000001" in txt_exp.text

            json_exp = client.get("/api/sim/logs/export?format=json")
            assert json_exp.status_code == 200
            assert len(json_exp.json()) >= 25

            csv_exp = client.get("/api/sim/logs/export?format=csv")
            assert csv_exp.status_code == 200
            assert "raw_tx,raw_rx" in csv_exp.text

            # Live WebSocket stream delivers snapshot and live entries
            with client.websocket_connect("/ws/sim/logs") as ws:
                snap = ws.receive_json()
                assert snap["type"] == "snapshot"
                assert len(snap["entries"]) >= 25

                # Send a live command while WebSocket is connected
                with socket.create_connection(("127.0.0.1", server.actual_port), timeout=2.0) as sock2:
                    assert "12.8V" in _send_elm(sock2, "ATRV")

                live_msg = ws.receive_json()
                assert live_msg["type"] == "entry"
                assert live_msg["entry"]["raw_tx"] == "ATRV"
                assert live_msg["entry"]["raw_rx"] == "12.8V"

            # Clear logs
            assert client.post("/api/sim/logs/clear").status_code == 200
            assert client.get("/api/sim/logs").json()["count"] == 0
    finally:
        server.stop()


def test_forscan_functional_7df_works_on_profiles_without_explicit_pcm() -> None:
    """Profiles without a 0x7E0 PCM module (e.g. F-150 starter) still answer 0x7DF OBD-II VIN queries."""
    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as sock:
            _send_elm(sock, "ATZ")
            _send_elm(sock, "ATE0")
            _send_elm(sock, "ATH1")
            _send_elm(sock, "ATS0")
            _send_elm(sock, "ATSH7DF")
            pid00 = _send_elm(sock, "0100")
            assert pid00.startswith("7E8")
            assert "4100" in pid00

            vin_frames = _send_elm(sock, "0902")
            assert "7E81014490201" in vin_frames
    finally:
        server.stop()


def test_simulator_web_ui_js_syntax_and_origin_guard(tmp_path: Path) -> None:
    """Ensure SIM_UI_HTML has valid JavaScript syntax (no unescaped CR/LF in regex) and blocks cross-origin POSTs."""
    import re
    import shutil
    import subprocess
    from simulator.web_ui import SIM_UI_HTML

    m = re.search(r"<script>(.*)</script>", SIM_UI_HTML, re.S)
    assert m is not None
    js_code = m.group(1)
    assert r"replace(/\r/g" in js_code
    assert r"replace(/\n/g" in js_code

    if shutil.which("node"):
        js_file = tmp_path / "sim_ui_check.js"
        js_file.write_text(js_code, encoding="utf-8")
        proc = subprocess.run(["node", "--check", str(js_file)], capture_output=True, text=True)
        assert proc.returncode == 0, f"JS syntax error in SIM_UI_HTML: {proc.stderr}"

    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    server.start()
    try:
        app = create_simulator_app(server)
        with TestClient(app) as client:
            blocked = client.post(
                "/api/sim/logs/clear",
                headers={"Origin": "https://evil.example"},
            )
            assert blocked.status_code == 403
            allowed = client.post(
                "/api/sim/logs/clear",
                headers={"Origin": "http://127.0.0.1:35001"},
            )
            assert allowed.status_code == 200

            from starlette.websockets import WebSocketDisconnect

            try:
                with client.websocket_connect(
                    "/ws/sim/logs", headers={"Origin": "https://evil.example"}
                ):
                    raise AssertionError("Cross-origin WebSocket should have been rejected")
            except WebSocketDisconnect as exc:
                assert exc.code == 1008
    finally:
        server.stop()


def test_spaced_at_st_commands_bare_cr_and_atcra_preservation() -> None:
    """Spaced AT/ST commands, bare CR wakeup, 3-char OBD count suffix, and ATCRA persistence across ATSH must all work."""
    server = Elm327TcpSimulatorServer(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as sock:
            # Bare CR wakeup must immediately return '>' prompt instead of stalling
            assert _send_elm(sock, "") == ""

            # Spaced AT/ST commands
            assert _send_elm(sock, "AT Z") == "ELM327 v2.3"
            assert "OK" in _send_elm(sock, "AT E0")
            assert _send_elm(sock, "AT H1") == "OK"
            assert _send_elm(sock, "AT S0") == "OK"
            assert _send_elm(sock, "ST P33") == "OK"
            assert _send_elm(sock, "AT SH 726") == "OK"
            assert _send_elm(sock, "AT CRA 72E") == "OK"

            vin_resp = _send_elm(sock, "22 F1 90")
            assert "72E101462F190" in vin_resp

            # Setting ATSH without clearing ATCRA preserves ATCRA filter (0x72E blocks 0x7E8 response)
            assert _send_elm(sock, "ATSH 7E0") == "OK"
            assert _send_elm(sock, "22F190") == "NO DATA"

            # Bare ATCRA clears filter so 0x7E0 responds normally
            assert _send_elm(sock, "AT CRA") == "OK"
            pcm_vin = _send_elm(sock, "22F190")
            assert "7E8101462F190" in pcm_vin

            # 3-char OBD command with trailing expected-frame-count digit ("031" -> Mode 03)
            assert _send_elm(sock, "ATSH 7DF") == "OK"
            mode03 = _send_elm(sock, "031")
            assert mode03.startswith("7E8")
            assert "43" in mode03
    finally:
        server.stop()


def test_concurrent_clients_isolated_bus_and_malformed_isotp_recovery() -> None:
    """Two simultaneous clients must not clobber each other's CAN bus, and malformed ATCAF0 frames must not drop the socket."""
    server = Elm327TcpSimulatorServer(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)
    server.start()
    try:
        with (
            socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as hs_sock,
            socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as hs2_sock,
        ):
            for s in (hs_sock, hs2_sock):
                _send_elm(s, "ATZ")
                _send_elm(s, "ATE0")
                _send_elm(s, "ATH1")
                _send_elm(s, "ATS0")

            # Client 1 stays on HS-CAN targeting BCM (0x726)
            assert _send_elm(hs_sock, "STP33") == "OK"
            assert _send_elm(hs_sock, "ATSH726") == "OK"

            # Client 2 switches to HS2-CAN targeting APIM (0x7D0)
            assert _send_elm(hs2_sock, "STP53") == "OK"
            assert _send_elm(hs2_sock, "STPBR 500000") == "OK"
            assert _send_elm(hs2_sock, "ATSH7D0") == "OK"

            # Both clients must still reach their respective ECUs without bus cross-talk
            assert "72E101462F190" in _send_elm(hs_sock, "22F190")
            assert "7D8101462F190" in _send_elm(hs2_sock, "22F190")

            # Malformed Consecutive Frame in ATCAF0 mode returns DATA ERROR and keeps socket alive
            assert _send_elm(hs_sock, "ATCAF0") == "OK"
            assert _send_elm(hs_sock, "0000000000000000") == "DATA ERROR"
            assert _send_elm(hs_sock, "ATCAF1") == "OK"
            assert "72E101462F190" in _send_elm(hs_sock, "22F190")
    finally:
        server.stop()


def test_forscan_ignition_key_on_and_physical_pcm_fallback() -> None:
    """ATIGN must report ON, ATMA emits bus heartbeat, and physical 0x7E0 PCM responds on non-blank profiles."""
    from simulator.web_ui import SIM_UI_HTML

    # Verify refresh() only sets sel.value on initial load (prevents 3s poll snapping dropdown back)
    assert "const firstInit = sel.options.length === 0;" in SIM_UI_HTML

    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as sock:
            _send_elm(sock, "ATZ")
            _send_elm(sock, "ATE0")
            _send_elm(sock, "ATH1")
            _send_elm(sock, "ATS0")

            assert _send_elm(sock, "ATIGN") == "ON"
            assert _send_elm(sock, "ATCS") == "T:00 R:00"
            assert "STN2120" in _send_elm(sock, "STIX")

            atma = _send_elm(sock, "ATMA")
            assert "201" in atma and "STOPPED" in atma

            # Physical PCM (0x7E0) responds on F-150 starter profile so FORScan sees key ON
            assert _send_elm(sock, "ATSH7E0") == "OK"
            assert _send_elm(sock, "ATCRA7E8") == "OK"
            assert "7E8101462F190" in _send_elm(sock, "22F190")
            assert "7E81014490201" in _send_elm(sock, "0902")

        # Blank vehicle must NOT expose a phantom 0x7E0 PCM
        server.switch_profile("blank_vehicle")
        with socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as sock2:
            _send_elm(sock2, "ATZ")
            _send_elm(sock2, "ATE0")
            _send_elm(sock2, "ATSH7E0")
            assert _send_elm(sock2, "22F190") == "NO DATA"
    finally:
        server.stop()


def test_forscan_exact_captured_log_sequence_atsh0007e0_and_did_0200() -> None:
    """Replay the exact FORScan Windows WiFi probe sequence (ATTP6 + ATSH0007E0 + STCAFCP7E0,7E8 + 2202001)."""
    server = Elm327TcpSimulatorServer(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as sock:
            assert _send_elm(sock, "ATWS") == "ELM327 v2.3"
            assert "OK" in _send_elm(sock, "ATE0")
            assert _send_elm(sock, "ATL0") == "OK"
            assert _send_elm(sock, "ATH0") == "OK"
            assert _send_elm(sock, "ATS0") == "OK"
            assert _send_elm(sock, "ATRD") == "FF"
            assert _send_elm(sock, "ATCAF1") == "OK"
            assert _send_elm(sock, "STCCFCP") == "OK"
            assert _send_elm(sock, "ATTP6") == "OK"
            assert _send_elm(sock, "ATAL") == "OK"
            assert _send_elm(sock, "ATSH0007E0") == "OK"
            assert _send_elm(sock, "STCAFCP7E0,7E8") == "OK"

            # FORScan's primary vehicle-awake PCM probe (DID 0x0200 + trailing count '1')
            resp = _send_elm(sock, "2202001")
            assert resp == "62020000"

            # Non-CAN fallback protocol (ATTP1 J1850) must return NO DATA
            assert _send_elm(sock, "ATTP1") == "OK"
            assert _send_elm(sock, "ATSHC410F5") == "OK"
            assert _send_elm(sock, "2202001") == "NO DATA"
    finally:
        server.stop()


def test_forscan_stpx_and_stcsegr1_vehicle_identification_sequence() -> None:
    """Replay exact FORScan v2.3+ STPX + STCSEGR1 vehicle identification sequence from captured log."""
    server = Elm327TcpSimulatorServer(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as sock:
            assert _send_elm(sock, "ATWS") == "ELM327 v2.3"
            assert "STN2120" in _send_elm(sock, "STI")
            assert "OK" in _send_elm(sock, "STCSEGR1")
            assert "OBDLink EX r1.0" in _send_elm(sock, "STDI")
            assert "OK" in _send_elm(sock, "ATE0")
            assert _send_elm(sock, "ATL0") == "OK"
            assert _send_elm(sock, "ATH0") == "OK"
            assert _send_elm(sock, "ATR1") == "OK"
            assert _send_elm(sock, "ATS0") == "OK"
            assert _send_elm(sock, "ATCAF1") == "OK"
            assert _send_elm(sock, "STCCFCP") == "OK"
            assert _send_elm(sock, "ATTP6") == "OK"
            assert _send_elm(sock, "ATSH0007E0") == "OK"
            assert _send_elm(sock, "STCAFCP7E0,7E8") == "OK"

            # Ignition-ON & TesterPresent checks
            assert _send_elm(sock, "2202001") == "62020000"
            assert _send_elm(sock, "3E001") == "7E00"

            # All FORScan vehicle-identification STPX DID reads must return reassembled single-line hex (STCSEGR1 + ATH0)
            de00 = _send_elm(sock, "STPXd:22DE00,r:1")
            assert de00.startswith("62DE00") and "\r" not in de00 and ":" not in de00

            cal_id = _send_elm(sock, "STPXd:22F124,r:1")
            assert cal_id.startswith("62F124")
            assert bytes.fromhex(cal_id[6:]).decode("ascii") == "MB3G-14C204-AVF"

            cal_cfg = _send_elm(sock, "STPXd:22F10A,r:1")
            assert cal_cfg.startswith("62F10A")
            assert bytes.fromhex(cal_cfg[6:]).decode("ascii") == "MB3G-12A650-AVF"

            strategy = _send_elm(sock, "STPXd:22F188,r:1")
            assert strategy.startswith("62F188")
            assert bytes.fromhex(strategy[6:]).decode("ascii") == "MB3G-14C204-AVF"

            vin = _send_elm(sock, "STPXd:22F190,r:1")
            assert vin == "62F190" + "MNARXXMAWR0000001".encode("ascii").hex().upper()

            part_num = _send_elm(sock, "STPXd:22F113,r:1")
            assert part_num.startswith("62F113")
            assert bytes.fromhex(part_num[6:]).decode("ascii") == "MB3G-12A650-AVF"

            # Temporary header h:726 must target BCM without overwriting state.tx_id (0x7E0)
            bcm_part = _send_elm(sock, "STPXh:726,d:22F113,r:1")
            assert bcm_part.startswith("62F113")
            assert bcm_part != part_num
            # Subsequent command without h: still targets PCM (0x7E0)
            assert _send_elm(sock, "STPXd:22F113,r:1") == part_num

            # r:0 suppresses response and returns OK
            assert _send_elm(sock, "STPXd:3E00,r:0") == "OK"
    finally:
        server.stop()


def test_forscan_atar_clears_atcra_filter_for_module_scan() -> None:
    """ATAR (Automatically Receive) must clear ATCRA7E8 so FORScan can scan all other modules (BCM, APIM, IPC, etc.)."""
    server = Elm327TcpSimulatorServer(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)
    server.start()
    try:
        with socket.create_connection(("127.0.0.1", server.actual_port), timeout=3.0) as sock:
            _send_elm(sock, "ATWS")
            _send_elm(sock, "STCSEGR1")
            _send_elm(sock, "ATE0")
            _send_elm(sock, "ATL0")
            _send_elm(sock, "ATH0")
            _send_elm(sock, "ATS0")
            _send_elm(sock, "ATCAF1")
            _send_elm(sock, "ATTP6")

            # FORScan sets ATCRA7E8 for 0x7DF OBD-II queries
            assert _send_elm(sock, "ATSH0007DF") == "OK"
            assert _send_elm(sock, "ATCRA7E8") == "OK"
            assert _send_elm(sock, "STCAFCP7E0,7E8") == "OK"
            assert _send_elm(sock, "STPXd:0902,r:1").startswith("490201")

            # Then FORScan switches to BCM (0x726) and sends ATAR to clear ATCRA7E8
            assert _send_elm(sock, "ATSH000726") == "OK"
            assert _send_elm(sock, "ATAR") == "OK"
            assert _send_elm(sock, "STCAFCP726,72E") == "OK"
            bcm_dtc = _send_elm(sock, "STPXd:19028F,r:1")
            assert bcm_dtc.startswith("5902FF")
            bcm_de00 = _send_elm(sock, "STPXd:22DE00,r:1")
            assert bcm_de00.startswith("62DE00")

            # And switches to HS2-CAN (STP53 + STPBR500000) to scan APIM (0x7D0)
            assert _send_elm(sock, "STCCFCP") == "OK"
            assert _send_elm(sock, "STP53") == "OK"
            assert _send_elm(sock, "STPBR500000") == "OK"
            assert _send_elm(sock, "ATSH0007D0") == "OK"
            assert _send_elm(sock, "STCAFCP7D0,7D8") == "OK"
            apim_dtc = _send_elm(sock, "STPXd:19028F,r:1")
            assert apim_dtc.startswith("5902FF")
    finally:
        server.stop()
