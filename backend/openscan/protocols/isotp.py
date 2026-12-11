"""Pure-Python ISO 15765-2 (ISO-TP) CAN frame segmentation and reassembly."""

from __future__ import annotations

from dataclasses import dataclass

PCI_SINGLE_FRAME = 0x0
PCI_FIRST_FRAME = 0x1
PCI_CONSECUTIVE_FRAME = 0x2
PCI_FLOW_CONTROL = 0x3

FC_CLEAR_TO_SEND = 0x0


@dataclass(frozen=True)
class FlowControlFrame:
    flow_status: int = FC_CLEAR_TO_SEND
    block_size: int = 0
    st_min: int = 0

    def to_bytes(self, pad_byte: int = 0x00) -> bytes:
        header = bytes(
            [
                (PCI_FLOW_CONTROL << 4) | (self.flow_status & 0x0F),
                self.block_size & 0xFF,
                self.st_min & 0xFF,
            ]
        )
        return header.ljust(8, bytes([pad_byte]))


def segment_isotp(payload: bytes, *, pad_byte: int = 0x00) -> list[bytes]:
    """Segment a UDS payload into 8-byte ISO-TP CAN frames."""
    length = len(payload)
    if length == 0 or length > 4095:
        raise ValueError(f"ISO-TP payload length must be 1..4095 bytes, got {length}")

    if length <= 7:
        sf = bytes([(PCI_SINGLE_FRAME << 4) | length]) + payload
        return [sf.ljust(8, bytes([pad_byte]))]

    frames: list[bytes] = []
    # First Frame: 12-bit length + first 6 bytes
    ff_pci = bytes([(PCI_FIRST_FRAME << 4) | ((length >> 8) & 0x0F), length & 0xFF])
    frames.append(ff_pci + payload[:6])

    offset = 6
    seq = 1
    while offset < length:
        chunk = payload[offset : offset + 7]
        cf = bytes([(PCI_CONSECUTIVE_FRAME << 4) | (seq & 0x0F)]) + chunk
        frames.append(cf.ljust(8, bytes([pad_byte])))
        offset += 7
        seq = (seq + 1) & 0x0F

    return frames


class IsoTpReassembler:
    """Stateful ISO-TP receiver that reassembles Single or Multi-Frame CAN payloads."""

    def __init__(self) -> None:
        self._expected_len: int | None = None
        self._buffer = bytearray()
        self._next_seq: int = 1

    def reset(self) -> None:
        self._expected_len = None
        self._buffer.clear()
        self._next_seq = 1

    def feed(self, frame_data: bytes) -> tuple[bytes | None, bool]:
        """Feed one CAN frame.

        Returns:
            (completed_payload_or_None, needs_flow_control)
        """
        if not frame_data:
            raise ValueError("Empty CAN frame")

        pci_type = (frame_data[0] >> 4) & 0x0F

        if pci_type == PCI_SINGLE_FRAME:
            length = frame_data[0] & 0x0F
            if length == 0 or length > len(frame_data) - 1:
                raise ValueError(f"Invalid ISO-TP Single Frame length: {length}")
            self.reset()
            return bytes(frame_data[1 : 1 + length]), False

        if pci_type == PCI_FIRST_FRAME:
            if len(frame_data) < 8:
                raise ValueError("ISO-TP First Frame must be 8 bytes")
            total_len = ((frame_data[0] & 0x0F) << 8) | frame_data[1]
            if total_len < 8:
                raise ValueError(f"Invalid ISO-TP First Frame length: {total_len}")
            self._expected_len = total_len
            self._buffer = bytearray(frame_data[2:8])
            self._next_seq = 1
            return None, True

        if pci_type == PCI_CONSECUTIVE_FRAME:
            if self._expected_len is None:
                # ISO 15765-2 receiver resync: discard orphan CF, await a new First Frame
                self.reset()
                return None, False
            seq = frame_data[0] & 0x0F
            if seq != self._next_seq:
                # Sequence mismatch: resync per ISO 15765-2 — drop partial message, await fresh FF
                self.reset()
                return None, False
            self._next_seq = (self._next_seq + 1) & 0x0F
            remaining = self._expected_len - len(self._buffer)
            take = min(remaining, len(frame_data) - 1)
            self._buffer.extend(frame_data[1 : 1 + take])
            if len(self._buffer) >= self._expected_len:
                completed = bytes(self._buffer[: self._expected_len])
                self.reset()
                return completed, False
            return None, False

        if pci_type == PCI_FLOW_CONTROL:
            return None, False

        raise ValueError(f"Unknown ISO-TP PCI type: {pci_type:#x}")
