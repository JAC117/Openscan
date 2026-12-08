"""Linux SocketCAN (can0 / vcan0) transport adapter using optional python-can."""

from __future__ import annotations

from pathlib import Path
import time
from typing import Any

from ..protocols.isotp import FlowControlFrame, IsoTpReassembler, segment_isotp
from .base import TransportAdapter

try:
    import can  # type: ignore[import-not-found]
except ImportError:  # pragma: no cover - optional dependency
    can = None


def list_socketcan_interfaces() -> list[str]:
    """List Linux SocketCAN network interfaces (e.g. can0, vcan0) from /sys/class/net."""
    net_dir = Path("/sys/class/net")
    if not net_dir.exists():
        return []
    interfaces: list[str] = []
    for iface in sorted(net_dir.iterdir()):
        type_file = iface / "type"
        try:
            # ARPHRD_CAN == 280
            if type_file.exists() and type_file.read_text().strip() == "280":
                interfaces.append(iface.name)
        except OSError:
            continue
    return interfaces


class SocketCanAdapter(TransportAdapter):
    """Linux SocketCAN adapter pairing raw CAN frames with Openscan ISO-TP."""

    adapter_type = "socketcan"

    def __init__(self, channel: str = "can0") -> None:
        super().__init__()
        self.channel = channel
        self._bus: Any = None

    def connect(self) -> None:
        if can is None:
            raise RuntimeError(
                "python-can is not installed. Install with: pip install 'openscan[socketcan]'"
            )
        self._bus = can.interface.Bus(channel=self.channel, interface="socketcan")
        self._connected = True
        self._current_bus = "HS-CAN"

    def disconnect(self) -> None:
        if self._bus is not None:
            try:
                self._bus.shutdown()
            finally:
                self._bus = None
        self._connected = False

    def set_bus(self, bus: str) -> None:
        if bus not in ("HS-CAN", "HS2-CAN", "MS-CAN"):
            raise ValueError(f"Unsupported CAN bus: {bus}")
        self._current_bus = bus

    def send_isotp(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
        if not self._connected or self._bus is None or can is None:
            raise RuntimeError("SocketCanAdapter is not connected")

        tx_frames = segment_isotp(payload)
        for idx, frame in enumerate(tx_frames):
            msg = can.Message(arbitration_id=tx_id, data=frame, is_extended_id=False)
            self._bus.send(msg)
            self._emit_frame(
                direction="TX",
                can_id=tx_id,
                raw_frame=frame,
                uds_payload=payload if idx == 0 else None,
            )
            if idx == 0 and len(tx_frames) > 1:
                # Wait for Flow Control from ECU before sending Consecutive Frames
                fc_deadline = time.monotonic() + timeout
                while time.monotonic() < fc_deadline:
                    rx_msg = self._bus.recv(timeout=max(0.05, fc_deadline - time.monotonic()))
                    if rx_msg and rx_msg.arbitration_id == rx_id:
                        fc_bytes = bytes(rx_msg.data)
                        self._emit_frame(direction="RX", can_id=rx_id, raw_frame=fc_bytes)
                        if (fc_bytes[0] >> 4) == 0x3:
                            break

        return self.receive_isotp(tx_id, rx_id, timeout=timeout)

    def receive_isotp(self, tx_id: int, rx_id: int, timeout: float = 5.0) -> bytes:
        if not self._connected or self._bus is None or can is None:
            raise RuntimeError("SocketCanAdapter is not connected")

        reassembler = IsoTpReassembler()
        deadline = time.monotonic() + timeout
        pending_count = 0
        while time.monotonic() < deadline:
            rx_msg = self._bus.recv(timeout=max(0.05, deadline - time.monotonic()))
            if rx_msg is None or rx_msg.arbitration_id != rx_id:
                continue
            raw = bytes(rx_msg.data)
            completed, needs_fc = reassembler.feed(raw)
            self._emit_frame(
                direction="RX",
                can_id=rx_id,
                raw_frame=raw,
                uds_payload=completed,
            )
            if needs_fc:
                fc = FlowControlFrame().to_bytes()
                self._bus.send(can.Message(arbitration_id=tx_id, data=fc, is_extended_id=False))
                self._emit_frame(direction="TX", can_id=tx_id, raw_frame=fc)
            if completed is not None:
                if len(completed) >= 3 and completed[0] == 0x7F and completed[2] == 0x78:
                    pending_count += 1
                    if pending_count > 10:
                        return completed
                    deadline = time.monotonic() + max(timeout, 5.0)
                    continue
                return completed

        raise TimeoutError(f"SocketCAN timeout waiting for response from 0x{rx_id:03X}")

    def info(self) -> dict[str, str]:
        return {
            "type": self.adapter_type,
            "name": f"Linux SocketCAN ({self.channel})",
            "firmware": "Kernel SocketCAN",
            "channel": self.channel,
        }
