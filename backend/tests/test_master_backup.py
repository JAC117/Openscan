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
