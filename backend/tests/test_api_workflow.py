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

        # 2. Connect via real Elm327StnAdapter to standalone TCP simulator (defaults to Read-Only Mode)
        conn = client.post(
            "/api/v1/connection/connect",
            json={
                "adapter_type": "elm327",
                "profile_id": "ford_f150_2015_2020",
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

