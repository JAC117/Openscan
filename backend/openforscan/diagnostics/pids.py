"""Community Ford Mode 22 UDS Live Data PID loader and linear scaling decoder."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from typing import Any

import yaml

from ..database.loader import default_database_dir


@dataclass(frozen=True)
class PidDefinition:
    id: str
    name: str
    module: str
    did: int
    unit: str
    scale: float
    offset: float
    signed: bool
    min_value: float
    max_value: float
    color: str
    description: str

    def decode_bytes(self, raw: bytes) -> float:
        """Decode big-endian integer bytes using linear scale & offset."""
        if not raw:
            raise ValueError(f"Empty payload for PID {self.id}")
        raw_int = int.from_bytes(raw, byteorder="big", signed=self.signed)
        return round(raw_int * self.scale + self.offset, 2)


class PidCatalog:
    """Loads community Mode 22 PID definitions from database/pids/*.yaml."""

    def __init__(self, database_dir: Path | None = None) -> None:
        db_dir = database_dir or default_database_dir()
        pids_dir = db_dir / "pids"
        self._pids: dict[str, PidDefinition] = {}
        for yaml_file in sorted(pids_dir.glob("*.yaml")):
            raw: dict[str, Any] = yaml.safe_load(yaml_file.read_text(encoding="utf-8"))
            for item in raw.get("pids", []):
                pid = PidDefinition(
                    id=item["id"],
                    name=item["name"],
                    module=item["module"].upper(),
                    did=int(item["did"]),
                    unit=item["unit"],
                    scale=float(item["scale"]),
                    offset=float(item["offset"]),
                    signed=bool(item.get("signed", False)),
                    min_value=float(item["min_value"]),
                    max_value=float(item["max_value"]),
                    color=item.get("color", "#38bdf8"),
                    description=item.get("description", ""),
                )
                self._pids[pid.id] = pid

    def list_pids(self, available_modules: set[str] | None = None) -> list[PidDefinition]:
        if available_modules is None:
            return list(self._pids.values())
        return [p for p in self._pids.values() if p.module in available_modules]

    def get_pid(self, pid_id: str) -> PidDefinition:
        if pid_id not in self._pids:
            raise KeyError(f"Unknown PID: {pid_id}")
        return self._pids[pid_id]
