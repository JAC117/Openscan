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
