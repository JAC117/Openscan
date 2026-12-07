"""Standalone TCP ELM327 / STN2120 Emulator wrapping VirtualFordAdapter.

Connect Openscan (or any ELM327/STN client) via Wi-Fi / TCP URL:
    socket://127.0.0.1:35000
"""

from __future__ import annotations

import socket
import threading

from openscan.database.loader import VehicleDatabase
from openscan.protocols.isotp import FlowControlFrame, IsoTpReassembler, segment_isotp
from simulator.virtual_ford import VirtualFordAdapter


class _ClientState:
    def __init__(self) -> None:
        self.tx_id: int = 0x7DF
        self.rx_id: int = 0x7E8
        self.caf_enabled: bool = True
        self.responses_enabled: bool = True
        self.stn_seg_tx: bool = False
        self.reassembler = IsoTpReassembler()


class Elm327TcpSimulatorServer:
    """TCP server emulating an STN2120 (or generic ELM327) adapter connected to a virtual Ford vehicle."""

    def __init__(
        self,
        *,
        profile_id: str = "ford_f150_2015_2020",
        host: str = "127.0.0.1",
        port: int = 35000,
        emulate_stn: bool = True,
    ) -> None:
        self.db = VehicleDatabase()
        self.profile = self.db.get_profile(profile_id)
        self.virtual = VirtualFordAdapter(self.profile)
        self.virtual.connect()
        self.host = host
        self.requested_port = port
        self.emulate_stn = emulate_stn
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
        state = _ClientState()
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
                    resp = self._process_command(cmd, state)
                    conn.sendall((resp + "\r>").encode("ascii"))

    def _process_command(self, cmd: str, state: _ClientState) -> str:
        if cmd == "ATZ":
            self.virtual.set_bus("HS-CAN")
            state.tx_id = 0x7DF
            state.rx_id = 0x7E8
            state.caf_enabled = True
            state.responses_enabled = True
            state.stn_seg_tx = False
            state.reassembler.reset()
            return "ELM327 v2.3"
        if cmd == "STI":
            if not self.emulate_stn:
                return "?"
            return f"STN2120 v5.6.5 (Openscan Standalone Sim: {self.profile.id})"
        if cmd == "STCSEGT1":
            if not self.emulate_stn:
                return "?"
            state.stn_seg_tx = True
            return "OK"
        if cmd == "STCSEGT0":
            if not self.emulate_stn:
                return "?"
            state.stn_seg_tx = False
            return "OK"
        if cmd in ("STP33", "ATSP6"):
            if cmd == "STP33" and not self.emulate_stn:
                return "?"
            self.virtual.set_bus("HS-CAN")
            return "OK"
        if cmd in ("STP53", "ATSPB"):
            if cmd == "STP53" and not self.emulate_stn:
                return "?"
            self.virtual.set_bus("MS-CAN")
            return "OK"
        if cmd == "ATCAF0":
            state.caf_enabled = False
            state.reassembler.reset()
            return "OK"
        if cmd == "ATCAF1":
            state.caf_enabled = True
            state.reassembler.reset()
            return "OK"
        if cmd == "ATR0":
            state.responses_enabled = False
            return "OK"
        if cmd == "ATR1":
            state.responses_enabled = True
            return "OK"
        if cmd.startswith("ATSH") and len(cmd) >= 7:
            state.tx_id = int(cmd[4:7], 16)
            state.rx_id = state.tx_id + 0x08
            state.reassembler.reset()
            return "OK"
        if cmd.startswith("ATCRA") and len(cmd) >= 8:
            state.rx_id = int(cmd[5:8], 16)
            return "OK"
        if cmd.startswith("AT"):
            return "OK"
        if cmd.startswith("ST"):
            return "OK" if self.emulate_stn else "?"

        # Treat as hex CAN / UDS payload
        try:
            payload = bytes.fromhex(cmd.replace(" ", ""))
        except ValueError:
            return "?"

        if not state.caf_enabled:
            # Raw 8-byte ISO-TP frame mode (ATCAF0)
            completed, needs_fc = state.reassembler.feed(payload)
            if needs_fc:
                fc = FlowControlFrame().to_bytes()
                return f"{state.rx_id:03X}{fc.hex().upper()}"
            if completed is None:
                return "" if not state.responses_enabled else "NO DATA"
            uds_req = completed
        else:
            # ATCAF1: generic ELM327 hardware rejects >7-byte TX unless STN STCSEGT1 is active
            if len(payload) > 7 and not (self.emulate_stn and state.stn_seg_tx):
                return "DATA ERROR"
            uds_req = payload

        try:
            uds_resp = self.virtual.send_isotp(state.tx_id, state.rx_id, uds_req)
        except TimeoutError:
            return "NO DATA"

        if not state.responses_enabled:
            return ""

        # Format as ELM327 ATH1 ISO-TP frames (e.g. "72E0662DE1A0101000100")
        frames = segment_isotp(uds_resp)
        lines = [f"{state.rx_id:03X}{frame.hex().upper()}" for frame in frames]
        return "\r".join(lines)
