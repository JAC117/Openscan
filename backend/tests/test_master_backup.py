"""Tests for automatic systematic full-vehicle Master Backup (.abt + .zip)."""

import io
from pathlib import Path
import zipfile

from fastapi.testclient import TestClient

from openscan.api.app import create_app
from openscan.asbuilt.formats import parse_abt


def test_automatic_master_backup_scans_saves_and_downloads_zip(
    tmp_path: Path, standalone_sim_url: str
) -> None:
    app = create_app(backup_dir=tmp_path / "backups")

    with TestClient(app) as client:
        # Connect without manually scanning first — master backup should auto-scan!
        conn = client.post(
            "/api/v1/connection/connect",
            json={
                "adapter_type": "elm327",
                "profile_id": "ford_f150_2015_2020",
                "port": standalone_sim_url,
            },
        )
        assert conn.status_code == 200

        # Run systematic full-vehicle Master Backup with zero user input
        res = client.post("/api/v1/backups/master/run")
        assert res.status_code == 200
        data = res.json()
        assert data["vin"] == "1FTEW1EG8JFA12345"
        assert data["module_count"] == 6
        assert data["total_blocks"] > 0
        assert all(m["status"] == "saved" for m in data["modules"])

        # Verify listed in Master Backup history
        history = client.get("/api/v1/backups/master").json()
        assert len(history) == 1
        assert history[0]["master_id"] == data["master_id"]

        # Download ZIP archive and verify every .abt file inside parses with 100% valid checksums
        dl = client.get(f"/api/v1/backups/master/{data['master_id']}/download")
        assert dl.status_code == 200
        assert dl.headers["content-type"] == "application/zip"

        with zipfile.ZipFile(io.BytesIO(dl.content)) as zf:
            names = set(zf.namelist())
            assert "manifest.json" in names
            abt_files = [n for n in names if n.endswith(".abt")]
            assert len(abt_files) == 6
            for abt_name in abt_files:
                parsed = parse_abt(zf.read(abt_name).decode("utf-8"), filename=abt_name)
                assert len(parsed.blocks) >= 1
                assert all(b.checksum_valid for b in parsed.blocks)


def test_master_backup_skips_absent_optional_modules(tmp_path: Path) -> None:
    """If an optional module in the profile is absent on the vehicle, Master Backup should back up discovered modules cleanly."""
    from simulator.elm327_tcp_server import Elm327TcpSimulatorServer

    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    # Remove PDM (0x741 on MS-CAN) to simulate a vehicle without a separate PDM
    server.virtual._ecus_by_bus["MS-CAN"].pop(0x741, None)
    server.start()
    try:
        app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(app) as client:
            client.post(
                "/api/v1/connection/connect",
                json={
                    "adapter_type": "elm327",
                    "profile_id": "ford_f150_2015_2020",
                    "port": server.url,
                },
            )
            res = client.post("/api/v1/backups/master/run")
            assert res.status_code == 200
            data = res.json()
            assert data["module_count"] == 5
            assert all(m["status"] == "saved" for m in data["modules"])
            assert "PDM" not in {m["acronym"] for m in data["modules"]}
    finally:
        server.stop()


def test_master_backup_partial_and_full_restore_with_safety_gate(
    tmp_path: Path, standalone_sim_url: str
) -> None:
    """Verify preview, Read-Only 403 gate, Partial Restore (selected modules), and Full Restore (from .zip)."""
    import base64

    app = create_app(backup_dir=tmp_path / "backups")
    with TestClient(app) as client:
        assert client.post(
            "/api/v1/connection/connect",
            json={
                "adapter_type": "elm327",
                "profile_id": "ford_f150_2015_2020",
                "port": standalone_sim_url,
            },
        ).status_code == 200

        # 1. Capture baseline Master Backup and download its .zip bytes
        mb = client.post("/api/v1/backups/master/run")
        assert mb.status_code == 200
        master_id = mb.json()["master_id"]
        zip_bytes = client.get(f"/api/v1/backups/master/{master_id}/download").content
        zip_b64 = base64.b64encode(zip_bytes).decode("ascii")

        # Record original BCM and IPC block values
        bcm_orig = {
            b["block"]: b["data_hex"]
            for b in client.get("/api/v1/modules/BCM/asbuilt").json()["blocks"]
        }
        ipc_orig = {
            b["block"]: b["data_hex"]
            for b in client.get("/api/v1/modules/IPC/asbuilt").json()["blocks"]
        }
        bcm_lbl = sorted(bcm_orig.keys())[0]
        ipc_lbl = sorted(ipc_orig.keys())[0]
        bcm_mod = f"{(int(bcm_orig[bcm_lbl][:2], 16) ^ 0x01):02X}" + bcm_orig[bcm_lbl][2:]
        ipc_mod = f"{(int(ipc_orig[ipc_lbl][:2], 16) ^ 0x01):02X}" + ipc_orig[ipc_lbl][2:]

        # 2. Unlock Write Mode and modify BOTH BCM and IPC on the live vehicle
        assert client.post("/api/v1/connection/safety", json={"write_enabled": True}).status_code == 200
        assert client.post(
            "/api/v1/modules/BCM/asbuilt/write",
            json={"blocks": {bcm_lbl: bcm_mod}, "reset_module": False},
        ).status_code == 200
        assert client.post(
            "/api/v1/modules/IPC/asbuilt/write",
            json={"blocks": {ipc_lbl: ipc_mod}, "reset_module": False},
        ).status_code == 200

        # 3. Preview Restore from saved master_id — both BCM and IPC should show 1 changed block
        preview = client.post(
            "/api/v1/backups/master/restore/preview",
            json={"master_id": master_id},
        )
        assert preview.status_code == 200
        pdata = preview.json()
        assert pdata["vin_mismatch"] is False
        assert pdata["ready_modules"] == 2
        assert pdata["total_changed_blocks"] == 2
        by_mod = {m["acronym"]: m for m in pdata["modules"]}
        assert by_mod["BCM"]["status"] == "ready" and by_mod["BCM"]["changed_block_count"] == 1
        assert by_mod["IPC"]["status"] == "ready" and by_mod["IPC"]["changed_block_count"] == 1

        # 4. Read-Only Mode must block restore with HTTP 403
        assert client.post("/api/v1/connection/safety", json={"write_enabled": False}).status_code == 200
        blocked = client.post(
            "/api/v1/backups/master/restore/execute",
            json={"master_id": master_id, "mode": "partial", "modules": ["BCM"], "reset_modules": False},
        )
        assert blocked.status_code == 403

        # 5. Re-unlock Write Mode & run PARTIAL restore of BCM only (IPC must stay modified!)
        assert client.post("/api/v1/connection/safety", json={"write_enabled": True}).status_code == 200
        # Partial mode with empty module list must be rejected (400)
        assert client.post(
            "/api/v1/backups/master/restore/execute",
            json={"master_id": master_id, "mode": "partial", "modules": [], "reset_modules": False},
        ).status_code == 400

        partial_res = client.post(
            "/api/v1/backups/master/restore/execute",
            json={"master_id": master_id, "mode": "partial", "modules": ["BCM"], "reset_modules": False},
        )
        assert partial_res.status_code == 200
        pr = partial_res.json()
        assert pr["mode"] == "partial"
        assert pr["restored_count"] == 1
        assert pr["failed_count"] == 0
        assert pr["modules"][0]["acronym"] == "BCM"
        assert pr["modules"][0]["verified"] is True

        # Verify BCM is back to original while IPC is still modified
        bcm_now = {
            b["block"]: b["data_hex"]
            for b in client.get("/api/v1/modules/BCM/asbuilt").json()["blocks"]
        }
        ipc_now = {
            b["block"]: b["data_hex"]
            for b in client.get("/api/v1/modules/IPC/asbuilt").json()["blocks"]
        }
        assert bcm_now[bcm_lbl] == bcm_orig[bcm_lbl]
        assert ipc_now[ipc_lbl] == ipc_mod

        # 6. Now run FULL restore from uploaded zip_base64 — IPC should restore, BCM skipped as unchanged!
        full_res = client.post(
            "/api/v1/backups/master/restore/execute",
            json={
                "zip_base64": zip_b64,
                "zip_filename": "Uploaded_Master_Backup.zip",
                "mode": "full",
                "reset_modules": False,
            },
        )
        assert full_res.status_code == 200
        fr = full_res.json()
        assert fr["mode"] == "full"
        assert fr["restored_count"] == 1
        assert fr["failed_count"] == 0
        assert fr["skipped_count"] >= 5

        ipc_after = {
            b["block"]: b["data_hex"]
            for b in client.get("/api/v1/modules/IPC/asbuilt").json()["blocks"]
        }
        assert ipc_after[ipc_lbl] == ipc_orig[ipc_lbl]

        # 7. Session Change Log should have recorded all 4 writes (2 edits + 2 restores)
        cl = client.get("/api/v1/changelog").json()
        assert cl["entry_count"] == 4


