"""Unit tests for ISO-TP segmentation/reassembly and UDS client over VirtualFordAdapter."""

import pytest

from openforscan.adapters.virtual_ford import VirtualFordAdapter
from openforscan.database.loader import VehicleDatabase
from openforscan.protocols.isotp import IsoTpReassembler, segment_isotp
from openforscan.protocols.uds import (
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
