"""ISO 14229-1 Unified Diagnostic Services (UDS) client and NRC decoder."""

from __future__ import annotations

from typing import TYPE_CHECKING, Callable

if TYPE_CHECKING:
    from ..adapters.base import TransportAdapter

# Standard UDS Service IDs (SID)
SID_DIAGNOSTIC_SESSION_CONTROL = 0x10
SID_ECU_RESET = 0x11
SID_CLEAR_DIAGNOSTIC_INFORMATION = 0x14
SID_READ_DTC_INFORMATION = 0x19
SID_READ_DATA_BY_IDENTIFIER = 0x22
SID_SECURITY_ACCESS = 0x27
SID_WRITE_DATA_BY_IDENTIFIER = 0x2E
SID_ROUTINE_CONTROL = 0x31
SID_TESTER_PRESENT = 0x3E
SID_NEGATIVE_RESPONSE = 0x7F

# Common Ford / ISO 14229 Data Identifiers (DIDs)
DID_VIN = 0xF190
DID_PART_NUMBER = 0xF113
DID_STRATEGY = 0xF188
DID_ACTIVE_SESSION = 0xD100
DID_SW_DOWNLOAD_SPEC = 0xF162

# Diagnostic Session Types
SESSION_DEFAULT = 0x01
SESSION_PROGRAMMING = 0x02
SESSION_EXTENDED = 0x03

# ECU Reset Types
RESET_HARD = 0x01
RESET_KEY_OFF_ON = 0x02
RESET_SOFT = 0x03

UDS_SERVICE_NAMES: dict[int, str] = {
    0x01: "OBD-II Mode 01",
    0x10: "DiagnosticSessionControl",
    0x11: "ECUReset",
    0x14: "ClearDiagnosticInformation",
    0x19: "ReadDTCInformation",
    0x22: "ReadDataByIdentifier",
    0x27: "SecurityAccess",
    0x2E: "WriteDataByIdentifier",
    0x31: "RoutineControl",
    0x3E: "TesterPresent",
    0x7F: "NegativeResponse",
}

UDS_NRC_DESCRIPTIONS: dict[int, str] = {
    0x10: "General Reject",
    0x11: "Service Not Supported",
    0x12: "Sub-Function Not Supported",
    0x13: "Incorrect Message Length Or Invalid Format",
    0x14: "Response Too Long",
    0x22: "Conditions Not Correct",
    0x24: "Request Sequence Error",
    0x31: "Request Out Of Range",
    0x33: "Security Access Denied",
    0x35: "Invalid Key",
    0x36: "Exceeded Number Of Attempts",
    0x72: "General Programming Failure",
    0x78: "Request Correctly Received - Response Pending",
    0x7E: "Sub-Function Not Supported In Active Session",
    0x7F: "Service Not Supported In Active Session",
}


def describe_uds_payload(payload: bytes) -> str:
    """Return a concise human-readable label for a raw UDS request/response payload."""
    if not payload:
        return "Empty"
    sid = payload[0]
    if sid == SID_NEGATIVE_RESPONSE and len(payload) >= 3:
        orig_sid = payload[1]
        nrc = payload[2]
        orig_name = UDS_SERVICE_NAMES.get(orig_sid, f"0x{orig_sid:02X}")
        nrc_desc = UDS_NRC_DESCRIPTIONS.get(nrc, f"NRC 0x{nrc:02X}")
        return f"NRC({orig_name}): {nrc_desc} [0x{nrc:02X}]"

    # Positive response SIDs are request SID + 0x40
    is_resp = sid >= 0x40 and (sid - 0x40) in UDS_SERVICE_NAMES
    base_sid = sid - 0x40 if is_resp else sid
    name = UDS_SERVICE_NAMES.get(base_sid, f"SID 0x{sid:02X}")
    suffix = " OK" if is_resp else ""

    if base_sid == 0x01 and len(payload) >= 2:
        return f"{name}{suffix} PID 0x{payload[1]:02X}"
    if base_sid in (SID_READ_DATA_BY_IDENTIFIER, SID_WRITE_DATA_BY_IDENTIFIER) and len(payload) >= 3:
        did = (payload[1] << 8) | payload[2]
        return f"{name}{suffix} DID 0x{did:04X}"
    if base_sid == SID_DIAGNOSTIC_SESSION_CONTROL and len(payload) >= 2:
        return f"{name}{suffix} (0x{payload[1]:02X})"
    if base_sid == SID_ECU_RESET and len(payload) >= 2:
        return f"{name}{suffix} (0x{payload[1]:02X})"
    if base_sid == SID_READ_DTC_INFORMATION and len(payload) >= 2:
        return f"{name}{suffix} (Sub 0x{payload[1]:02X})"
    if base_sid == SID_SECURITY_ACCESS and len(payload) >= 2:
        return f"{name}{suffix} (Level 0x{payload[1]:02X})"
    if base_sid == SID_ROUTINE_CONTROL and len(payload) >= 4:
        rid = (payload[2] << 8) | payload[3]
        return f"{name}{suffix} RID 0x{rid:04X}"
    return f"{name}{suffix}"


class UdsNegativeResponseError(RuntimeError):
    """Raised when an ECU responds with UDS Negative Response (0x7F)."""

    def __init__(self, service_id: int, nrc: int) -> None:
        self.service_id = service_id
        self.nrc = nrc
        svc = UDS_SERVICE_NAMES.get(service_id, f"0x{service_id:02X}")
        desc = UDS_NRC_DESCRIPTIONS.get(nrc, "Unknown NRC")
        super().__init__(f"UDS Negative Response to {svc} (0x{service_id:02X}): {desc} (0x{nrc:02X})")


class UdsClient:
    """High-level ISO 14229-1 UDS client over any TransportAdapter."""

    def __init__(self, adapter: TransportAdapter) -> None:
        self.adapter = adapter

    def _request(
        self,
        tx_id: int,
        rx_id: int,
        payload: bytes,
        *,
        max_pending: int = 10,
        pending_timeout: float = 5.0,
        timeout: float = 5.0,
    ) -> bytes:
        response = self.adapter.send_isotp(tx_id, rx_id, payload, timeout=timeout)
        pending_count = 0
        while (
            response
            and response[0] == SID_NEGATIVE_RESPONSE
            and len(response) >= 3
            and response[2] == 0x78
        ):
            pending_count += 1
            if pending_count > max_pending:
                raise TimeoutError(
                    f"Exceeded {max_pending} UDS ResponsePending (0x78) waits from module 0x{tx_id:03X}"
                )
            response = self.adapter.receive_isotp(tx_id, rx_id, timeout=pending_timeout)

        if not response:
            raise TimeoutError(f"No UDS response from module 0x{tx_id:03X}")
        if response[0] == SID_NEGATIVE_RESPONSE and len(response) >= 3:
            raise UdsNegativeResponseError(response[1], response[2])
        expected_pos = (payload[0] + 0x40) & 0xFF
        if response[0] != expected_pos:
            raise RuntimeError(
                f"Unexpected UDS response SID 0x{response[0]:02X} (expected 0x{expected_pos:02X})"
            )
        return response

    def diagnostic_session_control(
        self, tx_id: int, rx_id: int, session: int = SESSION_EXTENDED
    ) -> bytes:
        return self._request(tx_id, rx_id, bytes([SID_DIAGNOSTIC_SESSION_CONTROL, session]))

    def ecu_reset(self, tx_id: int, rx_id: int, reset_type: int = RESET_HARD) -> bytes:
        return self._request(tx_id, rx_id, bytes([SID_ECU_RESET, reset_type]))

    def ecu_reset_with_fallback(
        self,
        tx_id: int,
        rx_id: int,
        preferred_order: tuple[int, ...] = (RESET_HARD, RESET_KEY_OFF_ON, RESET_SOFT),
    ) -> int:
        """Reset ECU trying preferred reset sub-functions in order on NRC 0x12/0x22/0x7E."""
        last_err: Exception | None = None
        for reset_type in preferred_order:
            try:
                self.ecu_reset(tx_id, rx_id, reset_type)
                return reset_type
            except UdsNegativeResponseError as exc:
                if exc.nrc in (0x12, 0x22, 0x7E):
                    last_err = exc
                    continue
                raise
        if last_err is not None:
            raise last_err
        raise RuntimeError("No ECU reset sub-functions configured")

    def security_access(
        self,
        tx_id: int,
        rx_id: int,
        *,
        level: int = 0x03,
        key_fn: Callable[[bytes], bytes] | None = None,
    ) -> bytes:
        """UDS 0x27 SecurityAccess: request seed (odd level) and optionally send key (level + 1)."""
        if level <= 0 or level % 2 == 0:
            raise ValueError(f"SecurityAccess seed level must be an odd positive byte, got 0x{level:02X}")
        seed_resp = self._request(tx_id, rx_id, bytes([SID_SECURITY_ACCESS, level & 0xFF]))
        if len(seed_resp) < 2 or seed_resp[1] != (level & 0xFF):
            raise RuntimeError(f"Unexpected SecurityAccess seed response for level 0x{level:02X}")
        seed = seed_resp[2:]
        # ISO 14229-1: an all-zero seed indicates the security level is already unlocked
        if not seed or all(b == 0 for b in seed):
            return seed
        if key_fn is None:
            return seed
        key = key_fn(seed)
        key_level = (level + 1) & 0xFF
        key_resp = self._request(
            tx_id, rx_id, bytes([SID_SECURITY_ACCESS, key_level]) + key
        )
        if len(key_resp) < 2 or key_resp[1] != key_level:
            raise RuntimeError(f"Unexpected SecurityAccess key response for level 0x{key_level:02X}")
        return seed

    def read_data_by_identifier(
        self, tx_id: int, rx_id: int, did: int, timeout: float = 5.0
    ) -> bytes:
        req = bytes([SID_READ_DATA_BY_IDENTIFIER, (did >> 8) & 0xFF, did & 0xFF])
        resp = self._request(tx_id, rx_id, req, timeout=timeout)
        if len(resp) < 3 or ((resp[1] << 8) | resp[2]) != did:
            raise RuntimeError(f"UDS ReadDataByIdentifier DID mismatch for 0x{did:04X}")
        return resp[3:]

    def read_obd_mode01(self, tx_id: int, rx_id: int, pid: int) -> bytes:
        """Standard OBD-II Mode 01 (SAE J1979 Show Current Data): 01 <PID> -> 41 <PID> <data...>."""
        req = bytes([0x01, pid & 0xFF])
        resp = self._request(tx_id, rx_id, req)
        if len(resp) < 2 or resp[1] != (pid & 0xFF):
            raise RuntimeError(f"OBD-II Mode 01 PID mismatch for 0x{pid:02X}")
        return resp[2:]

    def write_data_by_identifier(
        self, tx_id: int, rx_id: int, did: int, data: bytes
    ) -> None:
        req = bytes([SID_WRITE_DATA_BY_IDENTIFIER, (did >> 8) & 0xFF, did & 0xFF]) + data
        resp = self._request(tx_id, rx_id, req)
        if len(resp) < 3 or ((resp[1] << 8) | resp[2]) != did:
            raise RuntimeError(f"UDS WriteDataByIdentifier DID mismatch for 0x{did:04X}")

    def read_dtc_by_status_mask(
        self, tx_id: int, rx_id: int, status_mask: int = 0x8F
    ) -> bytes:
        """UDS 0x19 0x02 reportDTCByStatusMask. Returns raw DTC+status records after availability mask."""
        req = bytes([SID_READ_DTC_INFORMATION, 0x02, status_mask & 0xFF])
        resp = self._request(tx_id, rx_id, req)
        if len(resp) < 3 or resp[1] != 0x02:
            raise RuntimeError("Unexpected UDS ReadDTCInformation response format")
        return resp[3:]

    def read_dtc_snapshot(
        self, tx_id: int, rx_id: int, dtc_bytes: bytes, record_number: int = 0x10
    ) -> bytes:
        """UDS 0x19 0x04 reportDTCSnapshotRecordByDTCNumber. Returns raw snapshot bytes after DTC+status."""
        if len(dtc_bytes) != 3:
            raise ValueError(f"DTC must be 3 bytes, got {len(dtc_bytes)}")
        req = bytes([SID_READ_DTC_INFORMATION, 0x04]) + dtc_bytes + bytes([record_number & 0xFF])
        resp = self._request(tx_id, rx_id, req)
        if len(resp) < 6 or resp[1] != 0x04:
            raise RuntimeError("Unexpected UDS ReadDTCSnapshotRecord response format")
        return resp[6:]

    def clear_diagnostic_information(
        self, tx_id: int, rx_id: int, group_of_dtc: int = 0xFFFFFF
    ) -> None:
        """UDS 0x14 ClearDiagnosticInformation (default 0xFFFFFF clears all DTCs)."""
        req = bytes(
            [
                SID_CLEAR_DIAGNOSTIC_INFORMATION,
                (group_of_dtc >> 16) & 0xFF,
                (group_of_dtc >> 8) & 0xFF,
                group_of_dtc & 0xFF,
            ]
        )
        self._request(tx_id, rx_id, req)

    def routine_control(
        self,
        tx_id: int,
        rx_id: int,
        routine_id: int,
        sub_function: int = 0x01,
        option_record: bytes = b"",
    ) -> bytes:
        """UDS 0x31 RoutineControl (0x01=Start, 0x02=Stop, 0x03=RequestResults)."""
        req = (
            bytes(
                [
                    SID_ROUTINE_CONTROL,
                    sub_function & 0xFF,
                    (routine_id >> 8) & 0xFF,
                    routine_id & 0xFF,
                ]
            )
            + option_record
        )
        resp = self._request(tx_id, rx_id, req)
        if len(resp) < 4:
            raise RuntimeError("Unexpected UDS RoutineControl response length")
        return resp[4:]

    def tester_present(self, tx_id: int, rx_id: int) -> bytes:
        return self._request(tx_id, rx_id, bytes([SID_TESTER_PRESENT, 0x00]))
