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
