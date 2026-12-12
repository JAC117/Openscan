"""Abstract transport adapter interface and CAN/UDS frame event model."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Callable

from ..protocols.uds import describe_uds_payload


@dataclass(frozen=True)
class BusFrameEvent:
    """Single CAN/UDS frame emitted for the live Bus Monitor."""

    timestamp: str
    direction: str  # "TX" or "RX"
    bus: str  # "HS-CAN", "HS2-CAN", or "MS-CAN"
    can_id: str  # e.g. "0x726"
    data_hex: str  # space-separated hex bytes
    uds_summary: str


FrameListener = Callable[[BusFrameEvent], None]


class TransportAdapter(ABC):
    """Base interface for all Openscan hardware and virtual CAN adapters."""

    adapter_type: str = "base"

    def __init__(self) -> None:
        self._listeners: list[FrameListener] = []
        self._current_bus: str = "HS-CAN"
        self._connected: bool = False

    @property
    def connected(self) -> bool:
        return self._connected

    @property
    def current_bus(self) -> str:
        return self._current_bus

    def add_listener(self, listener: FrameListener) -> None:
        if listener not in self._listeners:
            self._listeners.append(listener)

    def remove_listener(self, listener: FrameListener) -> None:
        if listener in self._listeners:
            self._listeners.remove(listener)

    def _emit_frame(
        self,
        *,
        direction: str,
        can_id: int,
        raw_frame: bytes,
        uds_payload: bytes | None = None,
    ) -> None:
        summary = (
            describe_uds_payload(uds_payload)
            if uds_payload is not None
            else f"ISO-TP Frame ({len(raw_frame)}B)"
        )
        event = BusFrameEvent(
            timestamp=datetime.now(timezone.utc).strftime("%H:%M:%S.%f")[:-3],
            direction=direction,
            bus=self._current_bus,
            can_id=f"0x{can_id:03X}",
            data_hex=" ".join(f"{b:02X}" for b in raw_frame),
            uds_summary=summary,
        )
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                # Never let a monitor subscriber break CAN communication
                pass

    @abstractmethod
    def connect(self) -> None:
        """Open the adapter connection."""

    @abstractmethod
    def disconnect(self) -> None:
        """Close the adapter connection."""

    @abstractmethod
    def set_bus(self, bus: str) -> None:
        """Switch active CAN bus ('HS-CAN' 500kbps or 'MS-CAN' 125kbps)."""

    @abstractmethod
    def send_isotp(self, tx_id: int, rx_id: int, payload: bytes, timeout: float = 2.0) -> bytes:
        """Send a UDS payload over ISO-TP and return the reassembled UDS response."""

    def receive_isotp(self, tx_id: int, rx_id: int, timeout: float = 5.0) -> bytes:
        """Wait for a subsequent ISO-TP UDS response frame (e.g. after NRC 0x78 ResponsePending)."""
        raise TimeoutError(
            f"Timed out waiting for deferred UDS response from 0x{rx_id:03X} (tx 0x{tx_id:03X})"
        )

    def read_voltage(self) -> float | None:
        """Read vehicle battery voltage in volts if supported by the adapter (e.g. ELM327 ATRV)."""
        return None

    @abstractmethod
    def info(self) -> dict[str, str]:
        """Return adapter metadata (name, firmware, capabilities)."""
