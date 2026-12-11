"""Regression tests for security, ECU write safety, ISO-TP flow control, and YAML VIN prefixes."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
import threading

import pytest
from fastapi.testclient import TestClient

from openscan.adapters.elm327 import Elm327StnAdapter
from openscan.adapters.socketcan import SocketCanAdapter
from openscan.api.app import create_app
from openscan.database.loader import VehicleDatabase
from simulator.web_ui import SIM_UI_HTML


def test_cross_origin_mutating_request_blocked_and_localhost_allowed(tmp_path: Path) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        # Cross-origin POST from external website must be rejected with 403
        blocked = client.post(
            "/api/v1/connection/safety",
            json={"write_enabled": True},
            headers={"Origin": "https://evil.example"},
        )
        assert blocked.status_code == 403

        # Localhost origin is allowed through the middleware (returns 400 only because not connected)
        allowed = client.post(
            "/api/v1/connection/safety",
            json={"write_enabled": True},
            headers={"Origin": "http://localhost:5173"},
        )
        assert allowed.status_code == 400

        # Preflight CORS check rejects untrusted origin and permits localhost
        pre_bad = client.options(
            "/api/v1/health",
            headers={
                "Origin": "https://evil.example",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert "access-control-allow-origin" not in {k.lower() for k in pre_bad.headers}

        pre_ok = client.options(
            "/api/v1/health",
            headers={
                "Origin": "http://127.0.0.1:8000",
                "Access-Control-Request-Method": "POST",
            },
        )
        assert pre_ok.headers.get("access-control-allow-origin") == "http://127.0.0.1:8000"


def test_status_is_lock_free_while_session_lock_held(tmp_path: Path) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    session = app.state.session
    results: list[bool] = []

    with session._lock:
        t = threading.Thread(target=lambda: results.append(session.status().connected))
        t.start()
        t.join(timeout=1.0)
        assert not t.is_alive(), "status() blocked while session._lock was held!"
        assert results == [False]


def test_write_skips_ecu_reset_when_readback_verification_fails(
    tmp_path: Path, standalone_sim_url: str, monkeypatch
) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        assert client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": standalone_sim_url},
        ).status_code == 200
        assert client.post("/api/v1/vehicle/scan").status_code == 200
        assert client.post("/api/v1/connection/safety", json={"write_enabled": True}).status_code == 200

        session = app.state.session
        assert session.uds is not None
        orig_write = session.uds.write_data_by_identifier

        # Simulate an ECU that acknowledges 0x2E without actually persisting the new bytes
        monkeypatch.setattr(session.uds, "write_data_by_identifier", lambda *args, **kwargs: None)
        reset_called = False

        def _track_reset(*args, **kwargs):
            nonlocal reset_called
            reset_called = True
            return b"\x51\x02"

        monkeypatch.setattr(session.uds, "ecu_reset", _track_reset)

        res = client.post(
            "/api/v1/modules/BCM/asbuilt/write",
            json={"blocks": {"726-27-01": "0100000100"}, "reset_module": True},
        )
        assert res.status_code == 200
        data = res.json()
        assert data["verified"] is False
        assert data["module_reset"] is False
        assert reset_called is False
        monkeypatch.setattr(session.uds, "write_data_by_identifier", orig_write)


def test_write_rejects_mismatched_live_did_length(
    tmp_path: Path, standalone_sim_url: str, monkeypatch
) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        assert client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": standalone_sim_url},
        ).status_code == 200
        assert client.post("/api/v1/vehicle/scan").status_code == 200
        assert client.post("/api/v1/connection/safety", json={"write_enabled": True}).status_code == 200

        session = app.state.session
        assert session.uds is not None
        orig_read = session.uds.read_data_by_identifier
        calls = {"count": 0}

        def _mismatched_read(tx_id: int, rx_id: int, did: int) -> bytes:
            raw = orig_read(tx_id, rx_id, did)
            if did == 0xDE1A:
                calls["count"] += 1
                # On the pre-write live DID length check, return a 10-byte live DID to simulate partial YAML
                if calls["count"] >= 2:
                    return raw + b"\x00\x00\x00\x00\x00"
            return raw

        monkeypatch.setattr(session.uds, "read_data_by_identifier", _mismatched_read)
        res = client.post(
            "/api/v1/modules/BCM/asbuilt/write",
            json={"blocks": {"726-27-01": "0100000100"}, "reset_module": False},
        )
        assert res.status_code == 400
        assert "does not match live ECU DID length" in res.json()["detail"]


def test_elm327_manual_multiframe_honors_block_size() -> None:
    """Verify _send_multiframe_manual pauses for a second Flow Control frame when BS > 0."""
    adapter = Elm327StnAdapter(port="socket://127.0.0.1:9999")
    adapter._connected = True
    adapter._is_stn = False

    sent_cmds: list[str] = []

    def _fake_send_at(cmd: str, wait: float = 0.05, max_total_wait: float | None = None) -> str:
        sent_cmds.append(cmd)
        if cmd.startswith("AT"):
            return "OK"
        # First Frame (10 18 ...) -> return FC with BS=2, STmin=0
        if cmd.startswith("10"):
            return "72E 30 02 00 00 00 00 00 00"
        # 2nd Consecutive Frame (22 ...) -> end of BS=2 block, return next FC with BS=0
        if cmd.startswith("22"):
            return "72E 30 00 00 00 00 00 00 00"
        # Final Consecutive Frame (23 ...) -> return positive 0x6E response
        if cmd.startswith("23"):
            return "72E 03 6E DE 1A 00 00 00 00"
        return ""

    adapter._send_at = _fake_send_at  # type: ignore[method-assign]
    # 24-byte payload -> FF (6B) + CF1 (7B) + CF2 (7B) + CF3 (4B) = 4 frames
    payload = b"\x2E\xDE\x1A" + bytes(range(21))
    raw_resp = adapter._send_multiframe_manual(0x726, 0x72E, payload)
    assert "6E DE 1A" in raw_resp
    # Must have re-enabled ATR1 before sending CF2 (end of BS=2 block) and kept ATR1 for CF3
    assert "ATR0" in sent_cmds
    assert "ATR1" in sent_cmds


def test_socketcan_raises_timeout_when_flow_control_missing(monkeypatch) -> None:
    from openscan.adapters import socketcan as sc_mod

    class _DummyMsg:
        def __init__(self, arbitration_id: int, data: bytes, is_extended_id: bool = False) -> None:
            self.arbitration_id = arbitration_id
            self.data = data
            self.is_extended_id = is_extended_id

    class _DummyBus:
        def __init__(self) -> None:
            self.sent: list[_DummyMsg] = []

        def send(self, msg: _DummyMsg) -> None:
            self.sent.append(msg)

        def recv(self, timeout: float = 0.05):
            return None

    monkeypatch.setattr(sc_mod, "can", SimpleNamespace(Message=_DummyMsg))
    adapter = SocketCanAdapter(channel="vcan0")
    adapter._connected = True
    adapter._bus = _DummyBus()

    with pytest.raises(TimeoutError, match="Flow Control"):
        adapter.send_isotp(0x726, 0x72E, b"\x2E\xDE\x1A" + b"\x01\x02\x03\x04\x05", timeout=0.1)
    # Only the First Frame should have been transmitted — never the Consecutive Frame!
    assert len(adapter._bus.sent) == 1


def test_yaml_vin_prefixes_drive_matching() -> None:
    db = VehicleDatabase()
    assert db.match_profile_by_vin("MNARXXMAWR0000001").id == "ford_everest_2022_2026"
    assert db.match_profile_by_vin("1FTFW1E50LFA99999").id == "ford_f150_2015_2020"
    assert db.match_profile_by_vin("WF05XXGCC5FA00001").id == "ford_focus_2012_2018"
    assert db.match_profile_by_vin("1FA6P8CF5H5000001").id == "ford_mustang_2015_2023"


def test_simulator_web_ui_escapes_html() -> None:
    assert "function escapeHtml(" in SIM_UI_HTML
    assert "${escapeHtml(f.filename)}" in SIM_UI_HTML
    assert "${escapeHtml(f.vin ||" in SIM_UI_HTML


def test_same_origin_lan_mutating_request_allowed_and_cross_origin_lan_blocked(tmp_path: Path) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        # Same-origin LAN request (e.g. phone/tablet accessing http://192.168.1.50:8000) is allowed
        lan_ok = client.post(
            "/api/v1/connection/safety",
            json={"write_enabled": True},
            headers={
                "Host": "192.168.1.50:8000",
                "Origin": "http://192.168.1.50:8000",
            },
        )
        assert lan_ok.status_code == 400  # Passed middleware; rejected only because not connected

        # Cross-origin request targeting the LAN host must still be blocked with 403
        lan_blocked = client.post(
            "/api/v1/connection/safety",
            json={"write_enabled": True},
            headers={
                "Host": "192.168.1.50:8000",
                "Origin": "https://evil.example",
            },
        )
        assert lan_blocked.status_code == 403


def test_status_reflects_live_bus_switch_lock_free(tmp_path: Path, standalone_sim_url: str) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        assert client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": standalone_sim_url},
        ).status_code == 200
        session = app.state.session
        assert session.adapter is not None
        assert session.status().current_bus == "HS-CAN"

        # Simulate a mid-operation bus switch while session._lock is held
        with session._lock:
            session.adapter.set_bus("MS-CAN")
            buses: list[str | None] = []
            t = threading.Thread(target=lambda: buses.append(session.status().current_bus))
            t.start()
            t.join(timeout=1.0)
            assert not t.is_alive(), "status() blocked while session._lock was held!"
            assert buses == ["MS-CAN"]


def test_elm327_fc_wait_enters_and_aborts_atma_cleanly() -> None:
    """Verify Flow Control Wait (0x31) reads the follow-up CTS via ATMA and aborts back to '>'."""
    adapter = Elm327StnAdapter(port="socket://127.0.0.1:9999")
    adapter._connected = True
    adapter._is_stn = False

    class _FakeSerial:
        def __init__(self) -> None:
            self.timeout = 2.0
            self.writes: list[bytes] = []
            self.read_until_calls: list[bytes] = []
            self._lines = [
                b"72E 30 04 0A 00 00 00 00 00\r",
                b"STOPPED\r>",
            ]

        def write(self, data: bytes) -> int:
            self.writes.append(data)
            return len(data)

        def flush(self) -> None:
            pass

        def read_until(self, expected: bytes = b"\n") -> bytes:
            self.read_until_calls.append(expected)
            if self._lines:
                return self._lines.pop(0)
            return b""

    fake_serial = _FakeSerial()
    adapter._serial = fake_serial

    def _forbid_send_at(cmd: str, *args, **kwargs) -> str:
        raise AssertionError(f"_send_at should not be called for ATMA, got: {cmd!r}")

    adapter._send_at = _forbid_send_at  # type: ignore[method-assign]

    block_size, st_min = adapter._await_flow_control_cts("72E 31 00 00 00 00 00 00 00", 0x72E)
    assert block_size == 4
    assert st_min == pytest.approx(0.010)
    assert fake_serial.writes == [b"ATMA\r", b" \r"]
    assert fake_serial.read_until_calls == [b"\r", b">"]
    assert fake_serial.timeout == 2.0


def test_elm327_send_at_raises_on_missing_prompt_and_connect_closes_port(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class _BrokenSerial:
        def __init__(self, reply: bytes) -> None:
            self.reply = reply
            self.closed = False
            self.timeout = 0.2

        def reset_input_buffer(self) -> None:
            pass

        def write(self, _b: bytes) -> int:
            return len(_b)

        def flush(self) -> None:
            pass

        def read_until(self, _t: bytes = b">") -> bytes:
            out = self.reply
            self.reply = b""
            return out

        def close(self) -> None:
            self.closed = True

    adapter = Elm327StnAdapter(port="socket://127.0.0.1:9999", timeout=0.1)
    adapter._serial = _BrokenSerial(b"partial without prompt")
    with pytest.raises(TimeoutError, match="prompt"):
        adapter._send_at("ATZ", max_total_wait=0.05)

    fake = _BrokenSerial(b"")
    monkeypatch.setattr("openscan.adapters.elm327.serial.serial_for_url", lambda *a, **k: fake)
    adapter2 = Elm327StnAdapter(port="socket://127.0.0.1:9999", timeout=0.1)
    with pytest.raises(TimeoutError):
        adapter2.connect()
    assert fake.closed and not adapter2.connected


def test_asbuilt_write_rolls_back_full_dids_on_mid_write_failure(
    tmp_path: Path, standalone_sim_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        assert client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": standalone_sim_url},
        ).status_code == 200
        assert client.post("/api/v1/vehicle/scan").status_code == 200
        assert client.post("/api/v1/connection/safety", json={"write_enabled": True}).status_code == 200

        bcm_before = client.get("/api/v1/modules/BCM/asbuilt").json()
        blocks_before = {b["block"]: b["data_hex"] for b in bcm_before["blocks"]}
        # Pick two blocks with distinct DIDs so the 2nd DID triggers rollback of the 1st DID
        seen_dids: set[str] = set()
        picked: list[str] = []
        for b in bcm_before["blocks"]:
            if b["did"] not in seen_dids:
                seen_dids.add(b["did"])
                picked.append(b["block"])
            if len(picked) == 2:
                break
        first_label, second_label = picked
        # Flip first byte on both blocks (two distinct DIDs)
        mod_first = f"{(int(blocks_before[first_label][:2], 16) ^ 0x01):02X}" + blocks_before[first_label][2:]
        mod_second = f"{(int(blocks_before[second_label][:2], 16) ^ 0x01):02X}" + blocks_before[second_label][2:]

        session = app.state.session
        assert session.uds is not None
        orig_write = session.uds.write_data_by_identifier
        write_calls = {"count": 0}

        def _fail_second_write(tx_id: int, rx_id: int, did: int, data: bytes) -> None:
            write_calls["count"] += 1
            if write_calls["count"] == 2:
                raise RuntimeError("Simulated CAN bus drop on 2nd DID")
            return orig_write(tx_id, rx_id, did, data)

        monkeypatch.setattr(session.uds, "write_data_by_identifier", _fail_second_write)
        res = client.post(
            "/api/v1/modules/BCM/asbuilt/write",
            json={"blocks": {first_label: mod_first, second_label: mod_second}, "reset_module": False},
        )
        assert res.status_code == 400
        assert "restored pre-write DID data" in res.json()["detail"]

        # Verify first block was rolled back to its exact original bytes on the ECU!
        bcm_after = client.get("/api/v1/modules/BCM/asbuilt").json()
        blocks_after = {b["block"]: b["data_hex"] for b in bcm_after["blocks"]}
        assert blocks_after[first_label] == blocks_before[first_label]
        assert blocks_after[second_label] == blocks_before[second_label]


def test_event_hub_shutdown_wakes_all_websocket_queues(tmp_path: Path) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    session = app.state.session
    _, bus_q = session.subscribe_bus_monitor()
    _, prog_q = session.subscribe_progress()

    session.shutdown()
    assert bus_q.get_nowait() is None
    assert prog_q.get_nowait() is None


def test_master_backup_zip_rejects_manifest_path_traversal(tmp_path: Path) -> None:
    import json
    from openscan.asbuilt.backup import BackupManager

    mgr = BackupManager(root_dir=tmp_path / "backups")
    secret = tmp_path / "secret.txt"
    secret.write_text("TOP_SECRET", encoding="utf-8")

    master_dir = tmp_path / "backups" / "VIN123" / "master_20261211"
    master_dir.mkdir(parents=True, exist_ok=True)
    (master_dir / "manifest.json").write_text(
        json.dumps({"zip_filename": "../../../secret.txt"}),
        encoding="utf-8",
    )

    with pytest.raises(ValueError, match="outside its directory"):
        mgr.get_master_backup_zip("VIN123/master_20261211")


def test_isotp_reassembler_resyncs_on_orphan_cf_and_seq_mismatch() -> None:
    from openscan.protocols.isotp import IsoTpReassembler, segment_isotp

    reassembler = IsoTpReassembler()
    # 1. Orphan CF before any FF should reset cleanly, not raise
    assert reassembler.feed(bytes([0x21, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE, 0xFF, 0x00])) == (None, False)

    # 2. Mid-stream sequence mismatch should discard partial transfer and recover on fresh FF
    payload = b"\x62\xDE\x00" + bytes(range(12))
    frames = segment_isotp(payload)
    assert reassembler.feed(frames[0]) == (None, True)
    bad_cf = bytes([0x25]) + frames[1][1:]  # expected seq 1, got 5
    assert reassembler.feed(bad_cf) == (None, False)

    # 3. Subsequent clean transfer succeeds completely
    completed = None
    for f in frames:
        completed, _ = reassembler.feed(f)
    assert completed == payload


def test_socketcan_receive_isotp_skips_malformed_frames(monkeypatch: pytest.MonkeyPatch) -> None:
    from openscan.adapters import socketcan as sc_mod

    class _DummyMsg:
        def __init__(self, arbitration_id: int, data: bytes, is_extended_id: bool = False) -> None:
            self.arbitration_id = arbitration_id
            self.data = data
            self.is_extended_id = is_extended_id

    class _DummyBus:
        def __init__(self) -> None:
            self._rx = [
                _DummyMsg(0x72E, b""),  # malformed empty frame -> ValueError in feed()
                _DummyMsg(0x72E, bytes([0x40, 0x01, 0x02])),  # unknown PCI 0x4 -> ValueError
                _DummyMsg(0x72E, bytes([0x04, 0x62, 0xDE, 0x00, 0xAA])),  # valid SF response
            ]

        def recv(self, timeout: float = 0.05):
            return self._rx.pop(0) if self._rx else None

        def send(self, msg: _DummyMsg) -> None:
            pass

    monkeypatch.setattr(sc_mod, "can", SimpleNamespace(Message=_DummyMsg))
    adapter = SocketCanAdapter(channel="vcan0")
    adapter._connected = True
    adapter._bus = _DummyBus()

    resp = adapter.receive_isotp(0x726, 0x72E, timeout=0.5)
    assert resp == bytes([0x62, 0xDE, 0x00, 0xAA])



