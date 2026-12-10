"""Phase 2 tests: ISO 14229 DTCs (0x19/0x14), Mode 22 Live Data PIDs, and Service Procedures (0x31/0x11)."""

from pathlib import Path

from fastapi.testclient import TestClient

from openscan.api.app import create_app
from openscan.diagnostics.dtc import decode_dtc_bytes, encode_dtc_code


def test_iso14229_dtc_encode_decode_roundtrip() -> None:
    for code, ftb in (("B10F1", "14"), ("U0140", "00"), ("P0420", "00"), ("C0031", "2F")):
        raw = encode_dtc_code(code, ftb)
        assert len(raw) == 3
        dec_code, dec_ftb = decode_dtc_bytes(raw)
        assert (dec_code, dec_ftb) == (code, ftb)


def test_phase2_dtc_livedata_and_procedures_api(
    tmp_path: Path, standalone_sim_url: str
) -> None:
    app = create_app(backup_dir=tmp_path / "backups")

    with TestClient(app) as client:
        client.post(
            "/api/v1/connection/connect",
            json={
                "adapter_type": "elm327",
                "profile_id": "ford_f150_2015_2020",
                "port": standalone_sim_url,
            },
        )
        client.post("/api/v1/vehicle/scan")

        # 1. Scan all modules for DTCs across HS-CAN and MS-CAN
        dtc_scan = client.post("/api/v1/dtcs/scan")
        assert dtc_scan.status_code == 200
        dtc_data = dtc_scan.json()
        assert dtc_data["total_count"] == 5
        codes = {d["full_code"] for d in dtc_data["dtcs"]}
        assert {"B10F1-14", "B1D00-15", "U0140-00", "B11E5-13", "B1A01-13"} == codes

        # 2a. Clearing DTCs is blocked in Read-Only Mode
        assert client.post("/api/v1/dtcs/clear?module=BCM").status_code == 403
        assert client.post("/api/v1/connection/safety", json={"write_enabled": True}).status_code == 200

        # 2. Clear BCM DTCs only and verify MS-CAN/IPC DTCs remain
        clear_bcm = client.post("/api/v1/dtcs/clear?module=BCM")
        assert clear_bcm.status_code == 200
        assert clear_bcm.json()["cleared_modules"] == ["BCM"]
        assert clear_bcm.json()["remaining_dtcs"] == []

        rescan_all = client.post("/api/v1/dtcs/scan").json()
        assert rescan_all["total_count"] == 3

        # 3. Clear ALL remaining DTCs
        clear_all = client.post("/api/v1/dtcs/clear")
        assert clear_all.status_code == 200
        assert clear_all.json()["remaining_dtcs"] == []

        assert client.post("/api/v1/connection/safety", json={"write_enabled": False}).status_code == 200

        # 4. Mode 22 Live Data PIDs
        pids_resp = client.get("/api/v1/live-data/pids")
        assert pids_resp.status_code == 200
        pids = pids_resp.json()
        assert len(pids) >= 8

        sample = client.post(
            "/api/v1/live-data/sample",
            json={"pid_ids": ["bcm_battery_voltage", "ipc_engine_rpm", "ipc_coolant_temp"]},
        )
        assert sample.status_code == 200
        pts = {p["pid_id"]: p for p in sample.json()["points"]}
        assert 13.0 <= pts["bcm_battery_voltage"]["value"] <= 15.0
        assert 400.0 <= pts["ipc_engine_rpm"]["value"] <= 3000.0
        assert 70.0 <= pts["ipc_coolant_temp"]["value"] <= 110.0

        # 5. Service Procedures & Safety Interlock
        procs = client.get("/api/v1/procedures").json()
        assert any(p["id"] == "bcm_bms_reset" for p in procs)

        # Read-Only mode should allow KOEO self-test...
        koeo = client.post("/api/v1/procedures/bcm_koeo_self_test/run")
        assert koeo.status_code == 200
        assert koeo.json()["status"] == "passed"

        # ...but block BMS Reset until Write Mode is unlocked (HTTP 403)
        bms_blocked = client.post("/api/v1/procedures/bcm_bms_reset/run")
        assert bms_blocked.status_code == 403

        client.post("/api/v1/connection/safety", json={"write_enabled": True})
        bms_ok = client.post("/api/v1/procedures/bcm_bms_reset/run")
        assert bms_ok.status_code == 200
        assert bms_ok.json()["status"] == "passed"


def test_live_data_mode01_fallback_and_partial_error_resilience(tmp_path: Path) -> None:
    """Live Data must fall back to OBD-II Mode 01 on PCM when Mode 22 0xF4xx returns NRC 0x31,
    and must NOT fail the entire batch when one selected PID is unsupported."""
    from openscan.database.loader import ModuleDefinition
    from simulator.elm327_tcp_server import Elm327TcpSimulatorServer
    from simulator.virtual_ford import _SimulatedEcu

    class _Mode01OnlyPcmEcu(_SimulatedEcu):
        def handle_uds(self, payload: bytes) -> bytes:
            # Reject Mode 22 0xF4xx with NRC 0x31 to prove automatic Mode 01 fallback works!
            if len(payload) == 3 and payload[0] == 0x22 and payload[1] == 0xF4:
                return bytes([0x7F, 0x22, 0x31])
            return super().handle_uds(payload)

    server = Elm327TcpSimulatorServer(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)
    pcm_def = ModuleDefinition(
        acronym="PCM",
        name="Powertrain Control Module",
        bus="HS-CAN",
        tx_id=0x7E0,
        rx_id=0x7E8,
        part_number="N1WT-12A650-AA",
        strategy="N1WT-14C204-AA",
        asbuilt_blocks=[],
        parameters=[],
    )
    pcm_ecu = _Mode01OnlyPcmEcu(definition=pcm_def, vin=server.active_vin)
    # Seed OBD-II Mode 01 values: RPM=1200 (0x12C0), Coolant=88C (0x80), VBAT=14.25V (0x37AA)
    pcm_ecu.dids[0xF40C] = bytes.fromhex("12C0")
    pcm_ecu.dids[0xF405] = bytes.fromhex("80")
    pcm_ecu.dids[0xF442] = bytes.fromhex("37AA")
    server.virtual._ecus_by_bus["HS-CAN"][0x7E0] = pcm_ecu

    # Make BCM reject 0x4028 (simulating an ECU that doesn't support a specific Mode 22 DID)
    bcm_ecu = server.virtual._ecus_by_bus["HS-CAN"][0x726]
    orig_bcm_dyn = bcm_ecu._dynamic_live_did
    bcm_ecu._dynamic_live_did = lambda did: None if did == 0x4028 else orig_bcm_dyn(did)  # type: ignore[method-assign]

    server.start()
    try:
        app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(app) as client:
            assert client.post(
                "/api/v1/connection/connect",
                json={"adapter_type": "elm327", "port": server.url},
            ).status_code == 200
            assert client.post("/api/v1/vehicle/scan").status_code == 200

            # Request PCM Mode 01-only PIDs mixed with an unsupported BCM PID
            res = client.post(
                "/api/v1/live-data/sample",
                json={
                    "pid_ids": [
                        "pcm_engine_rpm",
                        "pcm_coolant_temp",
                        "pcm_battery_voltage",
                        "bcm_battery_voltage",
                    ]
                },
            )
            assert res.status_code == 200
            body = res.json()
            pts = {p["pid_id"]: p for p in body["points"]}
            assert pts["pcm_engine_rpm"]["value"] == 1200.0
            assert pts["pcm_coolant_temp"]["value"] == 88.0
            assert pts["pcm_battery_voltage"]["value"] == 14.25
            assert "bcm_battery_voltage" not in pts
            assert "bcm_battery_voltage" in body["errors"]
            assert "0x31" in body["errors"]["bcm_battery_voltage"]
    finally:
        server.stop()


def test_live_data_pid_scan_reports_and_clears_progress(tmp_path: Path, standalone_sim_url: str) -> None:
    app = create_app(backup_dir=tmp_path / "backups")
    session = app.state.session
    recorded: list[dict] = []
    orig_update = session.events.update_progress

    def _capture_progress(**kwargs):
        recorded.append(dict(kwargs))
        return orig_update(**kwargs)

    session.events.update_progress = _capture_progress  # type: ignore[method-assign]

    with TestClient(app) as client:
        assert client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": standalone_sim_url},
        ).status_code == 200
        assert client.post("/api/v1/vehicle/scan").status_code == 200

        # 1. Normal background poll (report_progress=False) must NOT trigger progress modal
        recorded.clear()
        res_bg = client.post(
            "/api/v1/live-data/sample",
            json={"pid_ids": ["bcm_battery_voltage"]},
        )
        assert res_bg.status_code == 200
        assert recorded == []

        # 2. Initial probe with report_progress=True emits pid_scan progress and clears on exit
        res_init = client.post(
            "/api/v1/live-data/sample",
            json={"pid_ids": ["bcm_battery_voltage", "ipc_engine_rpm"], "report_progress": True},
        )
        assert res_init.status_code == 200
        assert any(ev.get("operation") == "pid_scan" and ev.get("active", True) for ev in recorded)
        assert recorded[-1].get("active") is False

        # 3. Full PID scan endpoint probes all catalog PIDs with pid_scan progress and clears on exit
        recorded.clear()
        res_scan = client.post("/api/v1/live-data/scan")
        assert res_scan.status_code == 200
        scan_body = res_scan.json()
        assert len(scan_body["points"]) >= 4
        assert any(
            ev.get("operation") == "pid_scan" and ev.get("title") == "Scanning Supported Live Data PIDs"
            for ev in recorded
        )
        assert recorded[-1].get("active") is False
        assert client.get("/api/v1/progress").json()["active"] is False


