"""Service procedures catalog (UDS 0x31 RoutineControl & 0x11 ECUReset)."""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class ServiceProcedure:
    id: str
    name: str
    module: str
    kind: str  # "routine" or "reset"
    routine_id: int | None
    reset_type: int | None
    risk: str  # "low", "medium", "caution"
    requires_write_mode: bool
    description: str


SERVICE_PROCEDURES: list[ServiceProcedure] = [
    ServiceProcedure(
        id="bcm_koeo_self_test",
        name="BCM On-Demand Self-Test (KOEO)",
        module="BCM",
        kind="routine",
        routine_id=0x0202,
        reset_type=None,
        risk="low",
        requires_write_mode=False,
        description="Runs an on-demand Key-On Engine-Off diagnostic self-test on the Body Control Module.",
    ),
    ServiceProcedure(
        id="bcm_bms_reset",
        name="Battery Monitoring System (BMS) Reset",
        module="BCM",
        kind="routine",
        routine_id=0x2005,
        reset_type=None,
        risk="medium",
        requires_write_mode=True,
        description="Resets the 12V battery age counter and charging profile after installing a new battery.",
    ),
    ServiceProcedure(
        id="bcm_soft_reset",
        name="BCM Module Reboot (Key Off/On Reset)",
        module="BCM",
        kind="reset",
        routine_id=None,
        reset_type=0x02,
        risk="low",
        requires_write_mode=False,
        description="Issues UDS 0x11 0x02 to reboot the Body Control Module cleanly.",
    ),
    ServiceProcedure(
        id="ipc_gauge_sweep",
        name="IPC Cluster Self-Test & Gauge Sweep",
        module="IPC",
        kind="routine",
        routine_id=0x0202,
        reset_type=None,
        risk="low",
        requires_write_mode=False,
        description="Commands the Instrument Panel Cluster to run a self-test and full indicator check.",
    ),
    ServiceProcedure(
        id="apim_master_reset",
        name="SYNC 3 APIM Soft Reboot",
        module="APIM",
        kind="reset",
        routine_id=None,
        reset_type=0x02,
        risk="low",
        requires_write_mode=False,
        description="Reboots the SYNC 3 APIM infotainment screen to apply theme or splash screen changes.",
    ),
    ServiceProcedure(
        id="ddm_window_init",
        name="Driver Door Module Self-Test (MS-CAN)",
        module="DDM",
        kind="routine",
        routine_id=0x0202,
        reset_type=None,
        risk="low",
        requires_write_mode=False,
        description="Runs a diagnostic self-test on the MS-CAN Driver Door Module.",
    ),
    ServiceProcedure(
        id="acm_audio_reset",
        name="Audio Control Module Reset (MS-CAN)",
        module="ACM",
        kind="reset",
        routine_id=None,
        reset_type=0x02,
        risk="low",
        requires_write_mode=False,
        description="Reboots the MS-CAN Audio Control Module to reload speaker EQ settings.",
    ),
]


def get_procedure(procedure_id: str) -> ServiceProcedure:
    for proc in SERVICE_PROCEDURES:
        if proc.id == procedure_id:
            return proc
    raise KeyError(f"Unknown service procedure: {procedure_id}")
