"""Tests for FORScan-aligned UDS write, STN2120 transport, DID probing, and DTC snapshot upgrades."""

from __future__ import annotations

from dataclasses import replace
from pathlib import Path

import pytest

from openscan.adapters.base import TransportAdapter
from openscan.adapters.elm327 import Elm327StnAdapter
from openscan.api.asbuilt_service import MIN_WRITE_BATTERY_VOLTAGE
from openscan.api.session import DiagnosticSessionManager
from openscan.database.loader import AsBuiltBlockDefinition, ModuleDefinition
from openscan.protocols.uds import (
    DID_ACTIVE_SESSION,
    RESET_HARD,
    RESET_KEY_OFF_ON,
    RESET_SOFT,
    SESSION_DEFAULT,
    SESSION_EXTENDED,
    UdsClient,
)


class _RecordingAdapter(TransportAdapter):
    """In-memory TransportAdapter for verifying exact UDS wire sequences."""

    adapter_type = "mock_hw"

    def __init__(self, handler, *, voltage: float | None = 12.6) -> None:
        super().__init__()
        self._handler = handler
        self._voltage = voltage
        self.sent: list[tuple[int, int, bytes]] = []
        self._connected = True

    def connect(self) -> None:
        self._connected = True

    def disconnect(self) -> None:
        self._connected = False

    def set_bus(self, bus: str) -> None:
        self._current_bus = bus

    def read_voltage(self) -> float | None:
        return self._voltage

    def send_isotp(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
        self.sent.append((tx_id, rx_id, payload))
        return self._handler(tx_id, rx_id, payload)

    def info(self) -> dict[str, str]:
        return {"type": self.adapter_type, "name": "Mock Hardware", "firmware": "STN2120"}


def test_uds_security_access_seed_key_and_already_unlocked() -> None:
    def handler(tx_id: int, rx_id: int, payload: bytes) -> bytes:
        if payload == bytes([0x27, 0x03]):
            return bytes([0x67, 0x03, 0xAA, 0xBB, 0xCC])
        if payload == bytes([0x27, 0x04, 0x55, 0x44, 0x33]):
            return bytes([0x67, 0x04])
        if payload == bytes([0x27, 0x01]):
            return bytes([0x67, 0x01, 0x00, 0x00, 0x00])
        return bytes([0x7F, payload[0], 0x11])

    adapter = _RecordingAdapter(handler)
    uds = UdsClient(adapter)

    seed = uds.security_access(
        0x720, 0x728, level=0x03, key_fn=lambda s: bytes(b ^ 0xFF for b in s)
    )
    assert seed == bytes([0xAA, 0xBB, 0xCC])
    assert [p for _, _, p in adapter.sent] == [
        bytes([0x27, 0x03]),
        bytes([0x27, 0x04, 0x55, 0x44, 0x33]),
    ]

    # All-zero seed means already unlocked — key_fn must not be invoked
    called = False

    def should_not_run(_: bytes) -> bytes:
        nonlocal called
        called = True
        return b"\x00\x00\x00"

    zero_seed = uds.security_access(0x720, 0x728, level=0x01, key_fn=should_not_run)
    assert zero_seed == bytes([0x00, 0x00, 0x00])
    assert called is False


def test_uds_ecu_reset_with_fallback() -> None:
    def handler(tx_id: int, rx_id: int, payload: bytes) -> bytes:
        if payload == bytes([0x11, RESET_HARD]):
            return bytes([0x7F, 0x11, 0x12])  # SubFunctionNotSupported
        if payload == bytes([0x11, RESET_KEY_OFF_ON]):
            return bytes([0x7F, 0x11, 0x7E])  # SubFunctionNotSupportedInActiveSession
        if payload == bytes([0x11, RESET_SOFT]):
            return bytes([0x51, RESET_SOFT])
        return bytes([0x7F, payload[0], 0x11])

    adapter = _RecordingAdapter(handler)
    uds = UdsClient(adapter)

    used = uds.ecu_reset_with_fallback(0x720, 0x728)
    assert used == RESET_SOFT
    assert [p for _, _, p in adapter.sent] == [
        bytes([0x11, RESET_HARD]),
        bytes([0x11, RESET_KEY_OFF_ON]),
        bytes([0x11, RESET_SOFT]),
    ]


def test_uds_read_dtc_snapshot() -> None:
    def handler(tx_id: int, rx_id: int, payload: bytes) -> bytes:
        if payload == bytes([0x19, 0x04, 0x90, 0x01, 0x15, 0x10]):
            return bytes([0x59, 0x04, 0x90, 0x01, 0x15, 0x08, 0x10, 0x01, 0xDD, 0x01, 0x00, 0x12, 0x34])
        return bytes([0x7F, payload[0], 0x31])

    adapter = _RecordingAdapter(handler)
    uds = UdsClient(adapter)
    snap = uds.read_dtc_snapshot(0x726, 0x72E, bytes([0x90, 0x01, 0x15]), 0x10)
    assert snap == bytes([0x10, 0x01, 0xDD, 0x01, 0x00, 0x12, 0x34])


def test_probe_standard_ford_dids_gap_9_and_extended_session() -> None:
    session_state = {"session": SESSION_DEFAULT}

    # DID 0xDE00 readable in default; 0xDE01..0xDE08 missing (8-DID gap);
    # 0xDE09 readable only in Extended Session (0x03).
    def handler(tx_id: int, rx_id: int, payload: bytes) -> bytes:
        if payload == bytes([0x10, SESSION_EXTENDED]):
            session_state["session"] = SESSION_EXTENDED
            return bytes([0x50, SESSION_EXTENDED, 0x00, 0x32, 0x01, 0xF4])
        if payload == bytes([0x10, SESSION_DEFAULT]):
            session_state["session"] = SESSION_DEFAULT
            return bytes([0x50, SESSION_DEFAULT, 0x00, 0x32, 0x01, 0xF4])
        if payload[0] == 0x22:
            did = (payload[1] << 8) | payload[2]
            if did == 0xDE00:
                return bytes([0x62, 0xDE, 0x00, 0x11, 0x22, 0x33, 0x44, 0x55])
            if did == 0xDE09:
                if session_state["session"] == SESSION_EXTENDED:
                    return bytes([0x62, 0xDE, 0x09, 0xAA, 0xBB, 0xCC, 0xDD, 0xEE])
                return bytes([0x7F, 0x22, 0x7F])
            return bytes([0x7F, 0x22, 0x31])
        return bytes([0x7F, payload[0], 0x11])

    adapter = _RecordingAdapter(handler)
    uds = UdsClient(adapter)
    mgr = DiagnosticSessionManager()
    mod = ModuleDefinition(
        acronym="IPC",
        name="Instrument Panel Cluster",
        tx_id=0x720,
        rx_id=0x728,
        bus="HS-CAN",
        part_number="TEST",
        strategy="TEST",
        asbuilt_blocks=[],
        parameters=[],
    )

    found = mgr.asbuilt._probe_standard_ford_dids(uds, mod)
    assert 0xDE00 in found
    assert 0xDE09 in found
    assert found[0xDE09] == bytes([0xAA, 0xBB, 0xCC, 0xDD, 0xEE])
    # Must have cleanly returned to Default Session after probing
    assert session_state["session"] == SESSION_DEFAULT


def test_write_module_asbuilt_low_voltage_blocked_and_clean_session_exit(tmp_path: Path) -> None:
    session_state = {"session": SESSION_DEFAULT, "de00": bytes([0x10, 0x20, 0x30, 0x40, 0x50])}

    def handler(tx_id: int, rx_id: int, payload: bytes) -> bytes:
        sid = payload[0]
        if sid == 0x10:
            session_state["session"] = payload[1]
            return bytes([0x50, payload[1], 0x00, 0x32, 0x01, 0xF4])
        if sid == 0x22:
            did = (payload[1] << 8) | payload[2]
            if did == 0xDE00:
                return bytes([0x62, 0xDE, 0x00]) + session_state["de00"]
            if did == DID_ACTIVE_SESSION:
                return bytes([0x62, 0xD1, 0x00, session_state["session"]])
            return bytes([0x7F, 0x22, 0x31])
        if sid == 0x2E:
            if session_state["session"] != SESSION_EXTENDED:
                return bytes([0x7F, 0x2E, 0x7F])
            session_state["de00"] = payload[3:]
            return bytes([0x6E, payload[1], payload[2]])
        if sid == 0x11:
            return bytes([0x51, payload[1]])
        return bytes([0x7F, sid, 0x11])

    mgr = DiagnosticSessionManager(backup_dir=tmp_path)
    base_profile = mgr.db.get_profile("ford_everest_2022_2026")
    ipc = base_profile.get_module("IPC")
    assert ipc is not None
    slim_ipc = replace(
        ipc,
        asbuilt_blocks=[
            AsBuiltBlockDefinition(
                block="720-01-01",
                did=0xDE00,
                data_length=5,
                default_bytes=session_state["de00"],
                description="Test block",
            )
        ],
        parameters=[],
    )
    profile = replace(
        base_profile,
        modules=[slim_ipc if m.acronym == "IPC" else m for m in base_profile.modules],
    )

    # 1. Low battery voltage (< 11.8V) on real hardware must block write before touching ECU
    low_v_adapter = _RecordingAdapter(handler, voltage=MIN_WRITE_BATTERY_VOLTAGE - 0.4)
    mgr.adapter = low_v_adapter
    mgr.uds = UdsClient(low_v_adapter)
    mgr.active_profile = profile
    mgr.vin = "MNARXXMAWR0000001"
    mgr.write_enabled = True
    mgr._fully_probed_modules.add("IPC")

    with pytest.raises(RuntimeError, match="battery voltage too low"):
        mgr.write_module_asbuilt("IPC", {"720-01-01": "1120304050"}, reset_module=True)
    assert low_v_adapter.sent == []

    # 2. Healthy voltage (12.6V) must execute 10 03 -> 2E -> readback -> 22 D100 -> 10 01 -> 11 01
    ok_adapter = _RecordingAdapter(handler, voltage=12.6)
    mgr.adapter = ok_adapter
    mgr.uds = UdsClient(ok_adapter)

    res = mgr.write_module_asbuilt("IPC", {"720-01-01": "1120304050"}, reset_module=True)
    assert res.verified is True
    assert res.module_reset is True
    assert session_state["session"] == SESSION_DEFAULT

    payloads = [p for _, _, p in ok_adapter.sent]
    idx_ext = payloads.index(bytes([0x10, SESSION_EXTENDED]))
    idx_write = payloads.index(bytes([0x2E, 0xDE, 0x00, 0x11, 0x20, 0x30, 0x40, 0x50]))
    idx_d100 = payloads.index(bytes([0x22, 0xD1, 0x00]))
    idx_def = payloads.index(bytes([0x10, SESSION_DEFAULT]))
    idx_reset = payloads.index(bytes([0x11, RESET_HARD]))
    assert idx_ext < idx_write < idx_d100 < idx_def < idx_reset


def test_elm327_stn_transport_against_live_simulator(standalone_sim_url: str) -> None:
    """Verify Elm327StnAdapter STN2120 flow (STPTOT100, STCAFCP, STPX, ATAR, ATRV) over TCP simulator."""
    adapter = Elm327StnAdapter(port=standalone_sim_url, timeout=2.0)
    adapter.connect()
    try:
        assert adapter._is_stn is True
        assert adapter._use_stpx is True
        voltage = adapter.read_voltage()
        assert voltage is not None and 11.0 <= voltage <= 15.0

        uds = UdsClient(adapter)
        vin_bytes = uds.read_data_by_identifier(0x7E0, 0x7E8, 0xF190)
        assert len(vin_bytes) == 17

        # Switch to MS-CAN (issues ATAR + STP53 + STPBR 125000 + STCCFCP + STCAFCP)
        adapter.set_bus("MS-CAN")
        part_bytes = uds.read_data_by_identifier(0x740, 0x748, 0xF113)
        assert len(part_bytes) > 0
    finally:
        adapter.disconnect()


def test_diagnostics_scan_dtcs_fetches_snapshots(standalone_sim_url: str) -> None:
    """Verify scan_dtcs uses 0x8F mask and populates 0x19 0x04 freeze-frame snapshots."""
    mgr = DiagnosticSessionManager()
    mgr.connect(adapter_type="elm327", port=standalone_sim_url)
    try:
        res = mgr.scan_dtcs(module_acronym="BCM")
        assert "BCM" in res.scanned_modules
        assert res.total_count >= 1
        # At least one DTC should include snapshot record 10 (and NOT bogus 11) from the simulator
        assert any("10" in dtc.snapshots for dtc in res.dtcs)
        assert all("11" not in dtc.snapshots for dtc in res.dtcs)
    finally:
        mgr.disconnect()


def test_read_voltage_strict_parsing_and_unwired_clone_handling() -> None:
    """Reject non-voltage garbage lines and treat 0.0V unwired ELM327 clone readings as unavailable."""
    parse = Elm327StnAdapter._parse_voltage_response
    assert parse("12.64V") == 12.64
    assert parse("11.4V\r") == 11.4
    assert parse("ELM327 v1.5") is None
    assert parse("7F 22 31") is None
    assert parse("0.0V") is None
    assert parse("?") is None


def test_probe_standard_ford_dids_tries_extended_session_only_once_on_rejection() -> None:
    """If an ECU rejects 10 03 Extended Session, probing must not retry 10 03 on every miss."""
    ext_attempts = 0

    def handler(tx_id: int, rx_id: int, payload: bytes) -> bytes:
        nonlocal ext_attempts
        if payload == bytes([0x10, SESSION_EXTENDED]):
            ext_attempts += 1
            return bytes([0x7F, 0x10, 0x12])  # SubFunctionNotSupported
        if payload[0] == 0x22:
            return bytes([0x7F, 0x22, 0x31])
        return bytes([0x7F, payload[0], 0x11])

    adapter = _RecordingAdapter(handler)
    uds = UdsClient(adapter)
    mgr = DiagnosticSessionManager()
    mod = ModuleDefinition(
        acronym="TEST",
        name="Test Module",
        tx_id=0x730,
        rx_id=0x738,
        bus="HS-CAN",
        part_number="TEST",
        strategy="TEST",
        asbuilt_blocks=[],
        parameters=[],
    )

    found = mgr.asbuilt._probe_standard_ford_dids(uds, mod)
    assert found == {}
    assert ext_attempts == 1


def test_scan_dtcs_short_circuits_snapshots_when_module_unsupported_or_times_out() -> None:
    """Stop querying 0x19 0x04 for remaining DTCs on a module once NRC 0x12 or TimeoutError occurs."""
    snapshot_calls = 0

    def handler(tx_id: int, rx_id: int, payload: bytes) -> bytes:
        nonlocal snapshot_calls
        if payload[:2] == bytes([0x19, 0x02]):
            # Return 3 DTCs on this module
            return bytes(
                [
                    0x59, 0x02, 0xFF,
                    0x90, 0x01, 0x15, 0x08,
                    0x90, 0x02, 0x15, 0x08,
                    0x90, 0x03, 0x15, 0x08,
                ]
            )
        if payload[:2] == bytes([0x19, 0x04]):
            snapshot_calls += 1
            return bytes([0x7F, 0x19, 0x12])  # SubFunctionNotSupported
        return bytes([0x7F, payload[0], 0x11])

    adapter = _RecordingAdapter(handler)
    mgr = DiagnosticSessionManager()
    mgr.adapter = adapter
    mgr.uds = UdsClient(adapter)
    mgr.active_profile = mgr.db.get_profile("ford_everest_2022_2026")

    res = mgr.scan_dtcs(module_acronym="BCM")
    assert res.total_count == 3
    # Must stop after the very first NRC 0x12 instead of making 3 * 2 = 6 snapshot calls
    assert snapshot_calls == 1


def test_uds_ecu_reset_fallback_handles_nrc_0x22_conditions_not_correct() -> None:
    def handler(tx_id: int, rx_id: int, payload: bytes) -> bytes:
        if payload == bytes([0x11, RESET_HARD]):
            return bytes([0x7F, 0x11, 0x22])  # ConditionsNotCorrect
        if payload == bytes([0x11, RESET_KEY_OFF_ON]):
            return bytes([0x51, RESET_KEY_OFF_ON])
        return bytes([0x7F, payload[0], 0x11])

    adapter = _RecordingAdapter(handler)
    uds = UdsClient(adapter)
    assert uds.ecu_reset_with_fallback(0x726, 0x72E) == RESET_KEY_OFF_ON


def test_elm327_stpx_omits_r1_and_bypasses_writes_and_large_payloads() -> None:
    """STPX must omit r:1 on reads and fall back to raw hex TX for 0x2E writes and >60B payloads."""
    sent_at: list[str] = []

    adapter = Elm327StnAdapter(port="COM5", timeout=1.0)
    adapter._connected = True
    adapter._is_stn = True
    adapter._use_stpx = True
    adapter._active_pair = (0x726, 0x72E)

    def fake_send_at(cmd: str, wait: float = 0.05) -> str:
        sent_at.append(cmd)
        if cmd.startswith("STPXd:22F190"):
            return "72E0662F190414243"
        if cmd.startswith("2EDE00"):
            return "72E036EDE00"
        return "72E0462DE0001"

    adapter._send_at = fake_send_at  # type: ignore[method-assign]

    # Short read uses STPXd:<hex> WITHOUT ,r:1
    adapter.send_isotp(0x726, 0x72E, bytes.fromhex("22F190"))
    assert sent_at[-1] == "STPXd:22F190"

    # 0x2E write bypasses STPX and uses raw hex (STCSEGT1)
    adapter.send_isotp(0x726, 0x72E, bytes.fromhex("2EDE001122334455"))
    assert sent_at[-1] == "2EDE001122334455"

    # Large read (>60 bytes) bypasses STPX
    big_read = bytes([0x22]) + bytes([0xDE, 0x00]) * 31
    adapter.send_isotp(0x726, 0x72E, big_read)
    assert sent_at[-1] == big_read.hex().upper()


