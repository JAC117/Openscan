"""End-to-end FastAPI integration tests for Openscan As-Built workflow."""

from pathlib import Path

from fastapi.testclient import TestClient

from openscan.api.app import create_app


def test_full_asbuilt_workflow_with_safety_and_backup(
    tmp_path: Path, standalone_sim_url: str
) -> None:
    app = create_app(backup_dir=tmp_path / "backups")

    with TestClient(app) as client:
        # 1. List adapters (hardware-only: ELM327/STN Serial, SocketCAN, Wi-Fi/TCP)
        adapters = client.get("/api/v1/adapters").json()
        assert any(a["adapter_type"] == "elm327" for a in adapters)
        assert not any(a["adapter_type"] == "virtual" for a in adapters)

        # 2. Connect without specifying a vehicle profile — vehicle is auto-detected from live VIN!
        conn = client.post(
            "/api/v1/connection/connect",
            json={
                "adapter_type": "elm327",
                "port": standalone_sim_url,
            },
        )
        assert conn.status_code == 200
        assert conn.json()["connected"] is True
        assert conn.json()["write_enabled"] is False

        # 3. Scan HS-CAN & MS-CAN modules
        scan = client.post("/api/v1/vehicle/scan")
        assert scan.status_code == 200
        scan_data = scan.json()
        assert scan_data["vin"] == "1FTEW1EG8JFA12345"
        acronyms = {m["acronym"] for m in scan_data["modules"]}
        assert {"BCM", "APIM", "IPC", "DDM", "PDM", "ACM"}.issubset(acronyms)

        # 4. Read BCM As-Built
        bcm = client.get("/api/v1/modules/BCM/asbuilt").json()
        assert bcm["acronym"] == "BCM"
        bambi = next(p for p in bcm["parameters"] if p["id"] == "bcm_bambi_mode")
        assert bambi["current_value"] == 0x01  # Disabled (Factory)

        # 5. Preview enabling Bambi Mode (726-27-01: 0101000100 -> 0100000100)
        preview = client.post(
            "/api/v1/modules/BCM/asbuilt/preview",
            json={"blocks": {"726-27-01": "0100000100"}},
        )
        assert preview.status_code == 200
        prev_data = preview.json()
        assert prev_data["has_changes"] is True
        assert len(prev_data["affected_parameters"]) == 1
        assert prev_data["affected_parameters"][0]["id"] == "bcm_bambi_mode"

        # 6. Write MUST be blocked while in Read-Only Mode (HTTP 403)
        blocked = client.post(
            "/api/v1/modules/BCM/asbuilt/write",
            json={"blocks": {"726-27-01": "0100000100"}, "reset_module": True},
        )
        assert blocked.status_code == 403

        # 7. Unlock Write Mode and commit
        safety = client.post("/api/v1/connection/safety", json={"write_enabled": True})
        assert safety.status_code == 200
        assert safety.json()["write_enabled"] is True

        written = client.post(
            "/api/v1/modules/BCM/asbuilt/write",
            json={"blocks": {"726-27-01": "0100000100"}, "reset_module": True},
        )
        assert written.status_code == 200
        write_data = written.json()
        assert write_data["verified"] is True
        assert write_data["module_reset"] is True
        assert write_data["written_blocks"] == ["726-27-01"]
        backup_id = write_data["backup"]["backup_id"]

        # Verify updated parameter reflects Bambi Mode Enabled
        updated_bambi = next(
            p for p in write_data["updated_module"]["parameters"] if p["id"] == "bcm_bambi_mode"
        )
        assert updated_bambi["current_value"] == 0x00

        # 8. Export .abt & verify backup restore
        exported = client.get("/api/v1/modules/BCM/asbuilt/export").json()
        assert exported["filename"].endswith("_BCM.abt")
        assert "1FTEW1EG8JFA12345" in exported["content"]

        backups = client.get("/api/v1/backups?module=BCM").json()
        assert len(backups) == 1
        assert backups[0]["backup_id"] == backup_id

        restored_blocks = client.get(f"/api/v1/backups/{backup_id}").json()
        assert restored_blocks["726-27-01"] == "0101000100"

        # 9. Parse & compare backup against current live BCM
        compare = client.post(
            "/api/v1/asbuilt/parse",
            json={
                "filename": "restore.abt",
                "content": (tmp_path / "backups" / backup_id).read_text(encoding="utf-8"),
                "compare_module": "BCM",
            },
        )
        assert compare.status_code == 200
        assert len(compare.json()["diffs"]) == 1
        assert compare.json()["diffs"][0]["label"] == "726-27-01"


def test_concurrent_api_requests_thread_safe(
    tmp_path: Path, standalone_sim_url: str
) -> None:
    """Verify concurrent HS-CAN and MS-CAN requests serialize cleanly without corrupting ELM327 state."""
    from concurrent.futures import ThreadPoolExecutor

    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        conn = client.post(
            "/api/v1/connection/connect",
            json={
                "adapter_type": "elm327",
                "profile_id": "ford_f150_2015_2020",
                "port": standalone_sim_url,
            },
        )
        assert conn.status_code == 200
        assert client.post("/api/v1/vehicle/scan").status_code == 200

        def worker(i: int) -> int:
            if i % 3 == 0:
                r = client.post(
                    "/api/v1/live-data/sample",
                    json={"pid_ids": ["bcm_battery_voltage", "acm_amp_voltage"]},
                )
            elif i % 3 == 1:
                # MS-CAN module read
                r = client.get("/api/v1/modules/DDM/asbuilt")
            else:
                # HS-CAN module read
                r = client.get("/api/v1/modules/BCM/asbuilt")
            assert r.status_code == 200, r.text
            return r.status_code

        with ThreadPoolExecutor(max_workers=6) as pool:
            statuses = list(pool.map(worker, range(18)))
        assert all(s == 200 for s in statuses)


def test_auto_detect_com_port_ranking_and_connect(
    tmp_path: Path, standalone_sim_url: str, monkeypatch
) -> None:
    """Verify COM port ranking prioritizes OBD USB adapters, /adapters/auto-detect works, and port='auto' connects."""
    from types import SimpleNamespace
    from openscan.adapters import elm327 as elm327_mod
    from openscan.api import session as session_mod

    # 1. Verify OBD USB port ranking puts FTDI / OBDLink ahead of COM1 and Bluetooth
    fake_ports = [
        SimpleNamespace(device="COM1", description="Communications Port", hwid="ACPI\\PNP0501"),
        SimpleNamespace(device="COM4", description="Standard Serial over Bluetooth", hwid="BTHENUM\\DEV"),
        SimpleNamespace(device="COM5", description="OBDLink EX USB Serial Port", hwid="USB VID:PID=0403:6015"),
    ]
    monkeypatch.setattr(elm327_mod.list_ports, "comports", lambda: fake_ports)
    ranked = elm327_mod.list_serial_ports()
    assert [p["device"] for p in ranked] == ["COM5", "COM4", "COM1"]

    # 2. Verify /api/v1/adapters lists Auto-Detect COM Port first when serial ports exist
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        adapters = client.get("/api/v1/adapters").json()
        assert adapters[0]["id"] == "elm327:auto"
        assert adapters[0]["port"] == "auto"
        assert adapters[1]["id"] == "elm327:COM5"

        # 3. Mock detect_elm327_port to return the standalone TCP simulator URL so connect(port="auto") works end-to-end
        def _fake_detect(**kwargs):
            cb = kwargs.get("progress_cb")
            if cb:
                cb("Probing COM5 (OBDLink EX)...", 1, 1)
            return {
                "found": True,
                "port": standalone_sim_url,
                "baudrate": 115200,
                "firmware": "ELM327 v2.3 (STN2120 v5.6.5)",
                "is_stn": True,
                "description": "OBDLink EX USB Serial Port",
            }

        monkeypatch.setattr(session_mod, "detect_elm327_port", _fake_detect)

        detect_res = client.post("/api/v1/adapters/auto-detect")
        assert detect_res.status_code == 200
        ddata = detect_res.json()
        assert ddata["found"] is True
        assert ddata["is_stn"] is True
        assert ddata["baudrate"] == 115200

        # 4. Connect with port="auto" and verify connection succeeds
        conn = client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": "auto"},
        )
        assert conn.status_code == 200
        assert conn.json()["connected"] is True


def test_progress_endpoint_and_websocket(tmp_path: Path, standalone_sim_url: str) -> None:
    """Verify /api/v1/progress and /ws/progress report idle cleanly and update during module reads and master backup."""
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        # Initial state is idle
        prog = client.get("/api/v1/progress")
        assert prog.status_code == 200
        assert prog.json()["active"] is False

        # Connect WebSocket to /ws/progress and verify initial snapshot arrives
        with client.websocket_connect("/ws/progress") as ws:
            snap = ws.receive_json()
            assert snap["active"] is False
            assert snap["operation"] == "idle"

        # Connect, scan, read a module, and run master backup — progress must cleanly reset to idle afterwards
        assert client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": standalone_sim_url},
        ).status_code == 200
        assert client.post("/api/v1/vehicle/scan").status_code == 200
        assert client.get("/api/v1/modules/BCM/asbuilt").status_code == 200
        assert client.post("/api/v1/backups/master/run").status_code == 200

        final_prog = client.get("/api/v1/progress").json()
        assert final_prog["active"] is False


def test_session_changelog_records_saves_and_persists_until_reconnect(
    tmp_path: Path, standalone_sim_url: str
) -> None:
    """Verify As-Built writes, DTC clears, and service procedures are logged and saved as .txt/.json."""
    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        assert client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": standalone_sim_url},
        ).status_code == 200
        scan = client.post("/api/v1/vehicle/scan")
        assert scan.status_code == 200
        vin = scan.json()["vin"]
        assert client.post("/api/v1/connection/safety", json={"write_enabled": True}).status_code == 200

        # 1. Perform an As-Built write on BCM (Bambi Mode: 726-27-01)
        bcm = client.get("/api/v1/modules/BCM/asbuilt").json()
        orig_27 = next(b["data_hex"] for b in bcm["blocks"] if b["block"] == "726-27-01")
        new_27 = "0100000100" if orig_27 != "0100000100" else "0100000000"
        write_res = client.post(
            "/api/v1/modules/BCM/asbuilt/write",
            json={"blocks": {"726-27-01": new_27}, "reset_module": False},
        )
        assert write_res.status_code == 200

        # 2. Clear BCM DTCs
        assert client.post("/api/v1/dtcs/clear?module=BCM").status_code == 200

        # 3. Run a service procedure (BCM BMS Reset)
        assert client.post("/api/v1/procedures/bcm_bms_reset/run").status_code == 200

        # 4. Inspect live session change log
        cl = client.get("/api/v1/changelog")
        assert cl.status_code == 200
        data = cl.json()
        assert data["vin"] == vin
        assert data["entry_count"] == 3
        assert [e["kind"] for e in data["entries"]] == [
            "asbuilt_write",
            "dtc_clear",
            "service_procedure",
        ]
        write_entry = data["entries"][0]
        assert write_entry["module"] == "BCM"
        assert write_entry["block_changes"][0]["block"] == "726-27-01"
        assert write_entry["block_changes"][0]["new_hex"] == new_27
        assert len(write_entry["parameter_changes"]) >= 1

        # 5. Disconnect and verify the change log is still available to save
        assert client.post("/api/v1/connection/disconnect").status_code == 200
        assert client.get("/api/v1/changelog").json()["entry_count"] == 3

        # 6. Save .txt and .json change logs to disk
        save_txt = client.post(
            "/api/v1/changelog/save",
            json={"notes": "Enabled Bambi mode and reset BMS", "format": "txt"},
        )
        assert save_txt.status_code == 200
        txt_body = save_txt.json()
        assert txt_body["filename"].endswith(".txt")
        assert Path(txt_body["saved_path"]).is_file()
        assert "OPENSCAN SESSION CHANGE LOG" in txt_body["content"]
        assert "Enabled Bambi mode and reset BMS" in txt_body["content"]
        assert "726-27-01" in txt_body["content"]

        save_json = client.post(
            "/api/v1/changelog/save",
            json={"notes": "JSON archive", "format": "json"},
        )
        assert save_json.status_code == 200
        assert Path(save_json.json()["saved_path"]).is_file()

        # 7. Reconnecting starts a fresh empty session log
        assert client.post(
            "/api/v1/connection/connect",
            json={"adapter_type": "elm327", "port": standalone_sim_url},
        ).status_code == 200
        assert client.get("/api/v1/changelog").json()["entry_count"] == 0



