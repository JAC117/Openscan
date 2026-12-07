"""Unit tests for ISO-TP segmentation/reassembly and UDS client over VirtualFordAdapter."""

import pytest

from simulator.virtual_ford import VirtualFordAdapter
from openscan.database.loader import VehicleDatabase
from openscan.protocols.isotp import IsoTpReassembler, segment_isotp
from openscan.protocols.uds import (
    DID_VIN,
    RESET_KEY_OFF_ON,
    SESSION_EXTENDED,
    UdsClient,
    UdsNegativeResponseError,
)


def test_isotp_single_and_multiframe_roundtrip() -> None:
    for payload in (b"\x22\xF1\x90", b"\x62\xF1\x90" + b"1FTEW1EG8JFA12345", bytes(range(60))):
        frames = segment_isotp(payload)
        reassembler = IsoTpReassembler()
        result = None
        for idx, frame in enumerate(frames):
            assert len(frame) == 8
            result, needs_fc = reassembler.feed(frame)
            if len(frames) > 1 and idx == 0:
                assert needs_fc is True
        assert result == payload


def test_uds_over_virtual_ford_adapter() -> None:
    db = VehicleDatabase()
    profile = db.get_profile("ford_f150_2015_2020")
    adapter = VirtualFordAdapter(profile)
    adapter.connect()
    uds = UdsClient(adapter)

    # Read VIN (multi-frame ISO-TP transfer: 20 bytes total!)
    vin = uds.read_data_by_identifier(0x726, 0x72E, DID_VIN)
    assert vin.decode("ascii") == profile.sample_vin

    # Attempting to write in Default Session should return NRC 0x7F
    with pytest.raises(UdsNegativeResponseError) as exc_info:
        uds.write_data_by_identifier(0x726, 0x72E, 0xDE1A, bytes.fromhex("0100000100"))
    assert exc_info.value.nrc == 0x7F

    # Enter Extended Session -> Write -> Readback -> Reset
    uds.diagnostic_session_control(0x726, 0x72E, SESSION_EXTENDED)
    uds.write_data_by_identifier(0x726, 0x72E, 0xDE1A, bytes.fromhex("0100000100"))
    assert uds.read_data_by_identifier(0x726, 0x72E, 0xDE1A) == bytes.fromhex("0100000100")

    uds.ecu_reset(0x726, 0x72E, RESET_KEY_OFF_ON)

    # MS-CAN module should NOT respond on HS-CAN, and MUST respond on MS-CAN
    with pytest.raises(TimeoutError):
        uds.read_data_by_identifier(0x740, 0x748, DID_VIN)
    adapter.set_bus("MS-CAN")
    assert uds.read_data_by_identifier(0x740, 0x748, DID_VIN).decode("ascii") == profile.sample_vin


def test_uds_nrc_0x78_response_pending_handling() -> None:
    """Verify UdsClient awaits deferred positive responses after NRC 0x78 ResponsePending."""
    from openscan.adapters.base import TransportAdapter

    class _PendingAdapter(TransportAdapter):
        adapter_type = "stub"

        def __init__(self, responses: list[bytes]) -> None:
            super().__init__()
            self._connected = True
            self._responses = list(responses)

        def connect(self) -> None:
            self._connected = True

        def disconnect(self) -> None:
            self._connected = False

        def set_bus(self, bus: str) -> None:
            self._current_bus = bus

        def send_isotp(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
            return self._responses.pop(0)

        def receive_isotp(self, tx_id: int, rx_id: int, timeout: float = 5.0) -> bytes:
            if not self._responses:
                raise TimeoutError("No deferred response")
            return self._responses.pop(0)

        def info(self) -> dict[str, str]:
            return {"name": "stub"}

    # Two NRC 0x78 frames followed by positive WriteDataByIdentifier response (0x6E 0xDE 0x1A)
    adapter = _PendingAdapter([b"\x7F\x2E\x78", b"\x7F\x2E\x78", b"\x6E\xDE\x1A"])
    uds = UdsClient(adapter)
    uds.write_data_by_identifier(0x726, 0x72E, 0xDE1A, bytes.fromhex("0100000100"))

    # Exceeding max_pending should raise TimeoutError
    infinite_pending = _PendingAdapter([b"\x7F\x2E\x78"] * 15)
    with pytest.raises(TimeoutError):
        UdsClient(infinite_pending).write_data_by_identifier(
            0x726, 0x72E, 0xDE1A, bytes.fromhex("0100000100")
        )


def test_generic_elm327_non_stn_multiframe_write_and_rx_decode() -> None:
    """Verify non-STN generic ELM327 uses ATCAF0 segmentation for >7-byte UDS 0x2E writes and decodes RX frames."""
    from openscan.adapters.base import BusFrameEvent
    from openscan.adapters.elm327 import Elm327StnAdapter
    from simulator.elm327_tcp_server import Elm327TcpSimulatorServer

    server = Elm327TcpSimulatorServer(
        profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0, emulate_stn=False
    )
    server.start()
    captured: list[BusFrameEvent] = []
    try:
        adapter = Elm327StnAdapter(port=server.url)
        adapter.add_listener(captured.append)
        adapter.connect()
        assert adapter.info()["auto_mscan"] == "false"

        uds = UdsClient(adapter)
        uds.diagnostic_session_control(0x726, 0x72E, SESSION_EXTENDED)
        # 8-byte UDS payload (2E DE 1A + 5 data bytes) must succeed via manual ATCAF0 segmentation
        uds.write_data_by_identifier(0x726, 0x72E, 0xDE1A, bytes.fromhex("0100000100"))
        assert uds.read_data_by_identifier(0x726, 0x72E, 0xDE1A) == bytes.fromhex("0100000100")

        # MS-CAN switch via ATPP2CSV81 + ATPP2CON + ATSPB
        adapter.set_bus("MS-CAN")
        assert uds.read_data_by_identifier(0x740, 0x748, DID_VIN).decode("ascii") == "1FTEW1EG8JFA12345"

        # Verify RX frames in Bus Monitor carry decoded UDS summaries
        rx_summaries = [e.uds_summary for e in captured if e.direction == "RX"]
        assert any("WriteDataByIdentifier OK DID 0xDE1A" in s for s in rx_summaries)
        assert any("ReadDataByIdentifier OK DID 0xDE1A" in s for s in rx_summaries)
        adapter.disconnect()
    finally:
        server.stop()

