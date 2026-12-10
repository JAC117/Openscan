"""Standard Ford / Lincoln / Mazda 11-bit CAN module address registry (HS-CAN & MS-CAN)."""

from __future__ import annotations

# Mapping: tx_id -> (acronym, full_name, bus)
STANDARD_FORD_MODULES: dict[int, tuple[str, str, str]] = {
    # HS-CAN (500 kbps)
    0x7E0: ("PCM", "Powertrain Control Module", "HS-CAN"),
    0x7E1: ("TCM", "Transmission Control Module", "HS-CAN"),
    0x7E6: ("RDTCM", "Reductant Control Module", "HS-CAN"),
    0x726: ("BCM", "Body Control Module (BdyCM)", "HS-CAN"),
    0x6F0: ("BCMC", "Body Control Module C", "HS-CAN"),
    0x716: ("GWM", "Gateway Module A", "HS-CAN"),
    0x720: ("IPC", "Instrument Panel Cluster", "HS-CAN"),
    0x7D0: ("APIM", "Accessory Protocol Interface Module (SYNC)", "HS-CAN"),
    0x760: ("ABS", "Anti-Lock Brake System Module", "HS-CAN"),
    0x730: ("PSCM", "Power Steering Control Module", "HS-CAN"),
    0x737: ("RCM", "Restraints Control Module", "HS-CAN"),
    0x706: ("IPMA", "Image Processing Module A", "HS-CAN"),
    0x703: ("AWD", "All-Wheel Drive Module", "HS-CAN"),
    0x764: ("CCM", "Cruise Control Module", "HS-CAN"),
    0x792: ("ATCM", "All-Terrain Control Module", "HS-CAN"),
    0x724: ("SCCM", "Steering Column Control Module", "HS-CAN"),
    0x7C4: ("SODL", "Side Obstacle Detection Control Module Left", "HS-CAN"),
    0x7C6: ("SODR", "Side Obstacle Detection Control Module Right", "HS-CAN"),
    0x754: ("TCU", "Telematic Control Unit Module", "HS-CAN"),
    0x791: ("TRM", "Trailer Module", "HS-CAN"),
    0x725: ("WACM", "Wireless Accessory Charging Module", "HS-CAN"),
    0x734: ("HCM", "Headlamp Control Module", "HS-CAN"),
    0x761: ("TCCM", "Transfer Case Control Module", "HS-CAN"),
    0x721: ("VDM", "Vehicle Dynamics Control Module", "HS-CAN"),
    0x797: ("SASM", "Steering Angle Sensor Module", "HS-CAN"),
    0x7C5: ("SECM", "Steering Effort Control Module", "HS-CAN"),
    0x7C1: ("CMR", "Camera Module Rear (Driver Status Monitor)", "HS-CAN"),
    0x7E4: ("BECM", "Battery Energy Control Module", "HS-CAN"),
    0x746: ("DCDC", "Direct Current/Direct Current Converter Module", "HS-CAN"),
    0x6F1: ("DCACA", "Direct Current/Alternating Current Converter Module A", "HS-CAN"),
    0x7C7: ("ACCM", "Air Conditioning Control Module", "HS-CAN"),
    0x750: ("PACM", "Pedestrian Alert Control Module", "HS-CAN"),
    0x6F2: ("SODCMC", "Side Obstacle Detection Control Module C", "HS-CAN"),
    0x6F3: ("SODCMD", "Side Obstacle Detection Control Module D", "HS-CAN"),
    0x6F6: ("LCDMA", "Lighting Driver Control Module A", "HS-CAN"),
    # MS-CAN (125 kbps) / HS2-CAN (500 kbps on pins 3 & 11 for 2018+ / Next-Gen Ford)
    0x740: ("DDM", "Driver Door Module", "MS-CAN"),
    0x741: ("PDM", "Passenger Door Module", "MS-CAN"),
    0x744: ("DSM", "Driver Seat Module", "MS-CAN"),
    0x727: ("ACM", "Audio Control Module", "MS-CAN"),
    0x733: ("HVAC", "Heating Ventilation Air Conditioning", "MS-CAN"),
    0x785: ("RHVAC", "Rear Heating Ventilation Air Conditioning", "HS2-CAN"),
    0x7A7: ("FCIM", "Front Controls Interface Module", "MS-CAN"),
    0x775: ("RGTM", "Rear Gate Trunk Module", "MS-CAN"),
    0x751: ("RTM", "Radio Transceiver Module", "MS-CAN"),
    0x765: ("OCS", "Occupant Classification System Module", "HS2-CAN"),
    0x732: ("GSM", "Gear Shift Module", "HS2-CAN"),
    0x783: ("DSP", "Audio Digital Signal Processing Module", "HS2-CAN"),
    0x731: ("RFA", "Remote Function Actuator", "HS2-CAN"),
    0x712: ("SCMG", "Driver Multi-Contour Seat Module", "HS2-CAN"),
    0x713: ("SCMH", "Passenger Multi-Contour Seat Module", "HS2-CAN"),
    0x6D1: ("UCIM", "Upfitter Customization Interface Module", "HS2-CAN"),
    0x6E3: ("FHCM", "Front Hatch Control Module", "HS2-CAN"),
}

# Optional UDS DID used by the standalone simulator to advertise dynamic uploaded As-Built block tables
DID_ASBUILT_MANIFEST = 0xF1F0
