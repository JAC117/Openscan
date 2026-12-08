"""Tests for standalone simulator live vehicle switching and .abt / .zip file uploads."""

import base64
import io
import zipfile

from fastapi.testclient import TestClient

from openscan.adapters.elm327 import Elm327StnAdapter
from openscan.asbuilt.formats import serialize_abt
from openscan.protocols.uds import DID_VIN, UdsClient
from simulator.elm327_tcp_server import Elm327TcpSimulatorServer
from simulator.web_ui import create_simulator_app


def test_simulator_live_vehicle_switch_and_file_upload() -> None:
    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    server.start()
    try:
        sim_app = create_simulator_app(server)
        with TestClient(sim_app) as client:
            # 1. Verify initial F-150 status
            status = client.get("/api/sim/status").json()
            assert status["profile_id"] == "ford_f150_2015_2020"
            assert status["vin"] == "1FTEW1EG8JFA12345"

            # 2. Switch vehicle live to Ford Mustang S550
            sw = client.post(
                "/api/sim/vehicle",
                json={"profile_id": "ford_mustang_2015_2023"},
            )
            assert sw.status_code == 200
            assert sw.json()["vin"] == "1FA6P8CF5K5198765"

            # Confirm live TCP ELM327 endpoint immediately reports Mustang VIN
            adapter = Elm327StnAdapter(port=server.url)
            adapter.connect()
            try:
                uds = UdsClient(adapter)
                live_vin = uds.read_data_by_identifier(0x726, 0x72E, DID_VIN).decode("ascii")
                assert live_vin == "1FA6P8CF5K5198765"
            finally:
                adapter.disconnect()

            # 3. Upload a ZIP containing a modified BCM .abt with custom VIN & Bambi Mode enabled
            abt_text = serialize_abt(
                {"726-27-01": bytes.fromhex("0100000000")},
                vin="1FA6P8CF5K5999999",
                module_acronym="BCM",
            )
            zip_buf = io.BytesIO()
            with zipfile.ZipFile(zip_buf, "w") as zf:
                zf.writestr("1FA6P8CF5K5999999_BCM.abt", abt_text)

            up = client.post(
                "/api/sim/upload",
                json={
                    "filename": "Master_Backup.zip",
                    "content_base64": base64.b64encode(zip_buf.getvalue()).decode("ascii"),
                },
            )
            assert up.status_code == 200
            up_data = up.json()
            assert up_data["loaded_count"] == 1
            assert up_data["applied_blocks"] == 1
            assert up_data["status"]["vin"] == "1FA6P8CF5K5999999"

            # Verify live ECU over TCP reflects uploaded VIN and As-Built DID 0xDE1A
            adapter2 = Elm327StnAdapter(port=server.url)
            adapter2.connect()
            try:
                uds2 = UdsClient(adapter2)
                assert uds2.read_data_by_identifier(0x726, 0x72E, DID_VIN).decode("ascii") == "1FA6P8CF5K5999999"
                assert uds2.read_data_by_identifier(0x726, 0x72E, 0xDE1A) == bytes.fromhex("0100000000")
            finally:
                adapter2.disconnect()
    finally:
        server.stop()


def test_uploaded_custom_modules_visible_in_openscan_app(tmp_path) -> None:
    """Uploading real car .abt dumps (e.g. GWM 0x716, AWD 0x703) makes them discoverable & readable in Openscan."""
    from openscan.api.app import create_app

    server = Elm327TcpSimulatorServer(profile_id="ford_f150_2015_2020", host="127.0.0.1", port=0)
    server.start()
    try:
        # Upload a real-world AWD .abt (3-digit block 703-162-01) and GWM .abt into simulator
        awd_abt = ";Block 1\r\n703Q2G1000000000050\r\n703Q3G1310000000073\r\n"
        res = server.load_uploaded_file("MNARXXMAWRSR38573_AWD_20260604_160705.abt", awd_abt.encode("utf-8"))
        assert res["applied_blocks"] == 2

        main_app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(main_app) as client:
            client.post("/api/v1/connection/connect", json={"adapter_type": "elm327", "port": server.url})
            scan = client.post("/api/v1/vehicle/scan").json()
            assert scan["vin"] == "MNARXXMAWRSR38573"
            acronyms = {m["acronym"] for m in scan["modules"]}
            assert "AWD" in acronyms

            awd = client.get("/api/v1/modules/AWD/asbuilt").json()
            labels = [b["block"] for b in awd["blocks"]]
            assert labels == ["703-162-01", "703-163-01"]
            assert awd["blocks"][1]["data_hex"] == "3100000000"
    finally:
        server.stop()


def test_blank_vehicle_profile_only_exposes_uploaded_modules(tmp_path) -> None:
    """Blank vehicle starts with 0 modules so uploading a single .abt exposes only that module."""
    from openscan.api.app import create_app

    server = Elm327TcpSimulatorServer(profile_id="blank_vehicle", host="127.0.0.1", port=0)
    server.start()
    try:
        assert server.status()["modules"] == []
        awd_abt = ";Block 1\r\n703Q2G1000000000050\r\n"
        server.load_uploaded_file("MNARXXMAWRSR38573_AWD_20260604_160705.abt", awd_abt.encode("utf-8"))
        assert len(server.status()["modules"]) == 1

        main_app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(main_app) as client:
            client.post("/api/v1/connection/connect", json={"adapter_type": "elm327", "port": server.url})
            scan = client.post("/api/v1/vehicle/scan").json()
            assert scan["vin"] == "MNARXXMAWRSR38573"
            assert [m["acronym"] for m in scan["modules"]] == ["AWD"]
    finally:
        server.stop()


def test_everest_multiline_did_and_nrc31_tolerance(tmp_path) -> None:
    """Verify multi-line Ford DIDs (e.g. 0xDE09 -> 726-10-01 + 726-10-02) read/write cleanly and missing DIDs (NRC 0x31) do not crash module load."""
    from openscan.api.app import create_app

    server = Elm327TcpSimulatorServer(profile_id="ford_everest_2022_2026", host="127.0.0.1", port=0)
    # Remove one DID (0xDE48 -> 726-73-01) to simulate a trim returning NRC 0x31
    bcm_ecu = server.virtual._ecus_by_bus["HS-CAN"][0x726]
    bcm_ecu.dids.pop(0xDE48, None)
    server.start()
    try:
        main_app = create_app(backup_dir=tmp_path / "backups")
        with TestClient(main_app) as client:
            client.post("/api/v1/connection/connect", json={"adapter_type": "elm327", "port": server.url})
            scan = client.post("/api/v1/vehicle/scan").json()
            assert scan["profile_id"] == "ford_everest_2022_2026"

            # Must succeed despite 0xDE48 returning NRC 0x31!
            bcm = client.get("/api/v1/modules/BCM/asbuilt")
            assert bcm.status_code == 200
            bcm_data = bcm.json()
            blocks_by_lbl = {b["block"]: b for b in bcm_data["blocks"]}
            assert "726-10-01" in blocks_by_lbl
            assert "726-10-02" in blocks_by_lbl
            assert blocks_by_lbl["726-10-01"]["data_hex"] == "0201000023"
            assert blocks_by_lbl["726-10-02"]["data_hex"] == "2301007800"
            assert "726-73-01" not in blocks_by_lbl

            # Editing line 726-10-02 must reassemble the full 10-byte DID 0xDE09 and verify cleanly!
            client.post("/api/v1/connection/safety", json={"write_enabled": True})
            wr = client.post(
                "/api/v1/modules/BCM/asbuilt/write",
                json={"blocks": {"726-10-02": "2601007800"}, "reset_module": False},
            )
            assert wr.status_code == 200
            assert wr.json()["verified"] is True
            assert bcm_ecu.dids[0xDE09] == bytes.fromhex("02010000232601007800")
    finally:
        server.stop()



