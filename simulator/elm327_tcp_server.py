"""Standalone TCP ELM327 / STN2120 Emulator wrapping VirtualFordAdapter.

Connect Openscan (or any ELM327/STN client) via Wi-Fi / TCP URL:
    socket://127.0.0.1:35000
"""

from __future__ import annotations

import socket
import threading

from openscan.database.loader import VehicleDatabase
from openscan.protocols.isotp import segment_isotp
from simulator.virtual_ford import VirtualFordAdapter


class Elm327TcpSimulatorServer:
    """TCP server emulating an STN2120 / OBDLink EX adapter connected to a virtual Ford vehicle."""

    def __init__(
        self,
        *,
        profile_id: str = "ford_f150_2015_2020",
        host: str = "127.0.0.1",
        port: int = 35000,
    ) -> None:
        self.db = VehicleDatabase()
        self.profile = self.db.get_profile(profile_id)
        self.virtual = VirtualFordAdapter(self.profile)
        self.virtual.connect()
        self.host = host
        self.requested_port = port
        self._sock: socket.socket | None = None
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None
        self.actual_port: int = port

    @property
    def url(self) -> str:
        return f"socket://{self.host}:{self.actual_port}"

    def start(self) -> None:
        self._sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
        self._sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        self._sock.bind((self.host, self.requested_port))
        self.actual_port = self._sock.getsockname()[1]
        self._sock.listen(5)
        self._sock.settimeout(0.5)
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._accept_loop, daemon=True)
        self._thread.start()

    def stop(self) -> None:
        self._stop_event.set()
        if self._sock is not None:
            try:
                self._sock.close()
            finally:
                self._sock = None
        if self._thread is not None:
            self._thread.join(timeout=2.0)
            self._thread = None
        self.virtual.disconnect()

    def _accept_loop(self) -> None:
        assert self._sock is not None
        while not self._stop_event.is_set():
            try:
                conn, _addr = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            threading.Thread(target=self._handle_client, args=(conn,), daemon=True).start()

    def _handle_client(self, conn: socket.socket) -> None:
        tx_id = 0x7DF
        rx_id = 0x7E8
        buf = b""
        with conn:
            conn.settimeout(1.0)
            while not self._stop_event.is_set():
                try:
                    chunk = conn.recv(1024)
                    if not chunk:
                        break
                    buf += chunk
                except socket.timeout:
                    continue
                except OSError:
                    break

                while b"\r" in buf or b"\n" in buf:
                    sep = b"\r" if b"\r" in buf else b"\n"
                    raw_cmd, buf = buf.split(sep, 1)
                    cmd = raw_cmd.decode("ascii", errors="ignore").strip().upper()
                    if not cmd:
                        continue
                    resp, tx_id, rx_id = self._process_command(cmd, tx_id, rx_id)
                    conn.sendall((resp + "\r>").encode("ascii"))

    def _process_command(self, cmd: str, tx_id: int, rx_id: int) -> tuple[str, int, int]:
        if cmd == "ATZ":
            self.virtual.set_bus("HS-CAN")
            return "ELM327 v2.3", 0x7DF, 0x7E8
        if cmd == "STI":
            return f"STN2120 v5.6.5 (Openscan Standalone Sim: {self.profile.id})", tx_id, rx_id
        if cmd == "STP33" or cmd == "ATSP6":
            self.virtual.set_bus("HS-CAN")
            return "OK", tx_id, rx_id
        if cmd == "STP53" or cmd == "ATSPB":
            self.virtual.set_bus("MS-CAN")
            return "OK", tx_id, rx_id
        if cmd.startswith("ATSH") and len(cmd) >= 7:
            new_tx = int(cmd[4:7], 16)
            return "OK", new_tx, new_tx + 0x08
        if cmd.startswith("ATCRA") and len(cmd) >= 8:
            new_rx = int(cmd[5:8], 16)
            return "OK", tx_id, new_rx
        if cmd.startswith("AT") or cmd.startswith("ST"):
            return "OK", tx_id, rx_id

        # Treat as hex UDS payload
        try:
            payload = bytes.fromhex(cmd.replace(" ", ""))
        except ValueError:
            return "?", tx_id, rx_id

        try:
            uds_resp = self.virtual.send_isotp(tx_id, rx_id, payload)
        except TimeoutError:
            return "NO DATA", tx_id, rx_id

        # Format as ELM327 ATH1 ISO-TP frames (e.g. "72E0662DE1A0101000100")
        frames = segment_isotp(uds_resp)
        lines = [f"{rx_id:03X}{frame.hex().upper()}" for frame in frames]
        return "\r".join(lines), tx_id, rx_id
