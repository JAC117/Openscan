"""Automatic and manual As-Built backup manager."""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
import re

from .formats import ParsedAsBuiltFile, parse_abt, serialize_abt

SAFE_TOKEN_RE = re.compile(r"[^A-Za-z0-9_-]+")


@dataclass(frozen=True)
class BackupMetadata:
    """Metadata describing a stored .abt backup file."""

    backup_id: str
    vin: str
    module_acronym: str
    timestamp: str
    filename: str
    path: str
    reason: str
    block_count: int


class BackupManager:
    """Manages timestamped .abt backups on disk."""

    def __init__(self, root_dir: Path | None = None) -> None:
        self.root_dir = root_dir or (Path.home() / ".openforscan" / "backups")

    @staticmethod
    def _sanitize(token: str) -> str:
        return SAFE_TOKEN_RE.sub("_", token.strip()) or "UNKNOWN"

    def save_backup(
        self,
        *,
        vin: str,
        module_acronym: str,
        blocks: dict[str, bytes],
        reason: str = "pre-write-auto",
    ) -> BackupMetadata:
        """Persist a timestamped .abt backup before writing to an ECU."""
        safe_vin = self._sanitize(vin)
        safe_mod = self._sanitize(module_acronym)
        safe_reason = self._sanitize(reason)
        now = datetime.now(timezone.utc)
        ts_slug = now.strftime("%Y%m%dT%H%M%SZ")
        ts_iso = now.isoformat()

        vin_dir = self.root_dir / safe_vin
        vin_dir.mkdir(parents=True, exist_ok=True)

        filename = f"{safe_mod}_{ts_slug}_{safe_reason}.abt"
        file_path = vin_dir / filename
        # Ensure uniqueness if multiple backups happen within the same second
        counter = 1
        while file_path.exists():
            filename = f"{safe_mod}_{ts_slug}_{safe_reason}_{counter}.abt"
            file_path = vin_dir / filename
            counter += 1

        content = serialize_abt(blocks, vin=vin, module_acronym=module_acronym)
        file_path.write_text(content, encoding="utf-8")

        backup_id = f"{safe_vin}/{filename}"
        return BackupMetadata(
            backup_id=backup_id,
            vin=vin,
            module_acronym=module_acronym,
            timestamp=ts_iso,
            filename=filename,
            path=str(file_path),
            reason=reason,
            block_count=len(blocks),
        )

    def list_backups(
        self, *, vin: str | None = None, module_acronym: str | None = None
    ) -> list[BackupMetadata]:
        """List stored backups sorted newest-first."""
        if not self.root_dir.exists():
            return []

        results: list[BackupMetadata] = []
        search_dirs = (
            [self.root_dir / self._sanitize(vin)]
            if vin
            else [p for p in self.root_dir.iterdir() if p.is_dir()]
        )

        for vin_dir in search_dirs:
            if not vin_dir.exists():
                continue
            for file_path in vin_dir.glob("*.abt"):
                parts = file_path.stem.split("_", 2)
                mod = parts[0] if len(parts) >= 1 else "UNKNOWN"
                ts_slug = parts[1] if len(parts) >= 2 else ""
                reason = parts[2] if len(parts) >= 3 else "manual"
                if module_acronym and mod.upper() != module_acronym.upper():
                    continue
                try:
                    parsed = parse_abt(file_path.read_text(encoding="utf-8"))
                    block_count = len(parsed.blocks)
                    file_vin = parsed.vin or vin_dir.name
                except Exception:
                    block_count = 0
                    file_vin = vin_dir.name
                mtime_iso = datetime.fromtimestamp(
                    file_path.stat().st_mtime, tz=timezone.utc
                ).isoformat()
                results.append(
                    BackupMetadata(
                        backup_id=f"{vin_dir.name}/{file_path.name}",
                        vin=file_vin,
                        module_acronym=mod,
                        timestamp=ts_slug or mtime_iso,
                        filename=file_path.name,
                        path=str(file_path),
                        reason=reason,
                        block_count=block_count,
                    )
                )

        results.sort(key=lambda b: b.filename, reverse=True)
        return results

    def load_backup(self, backup_id: str) -> ParsedAsBuiltFile:
        """Load and parse a stored backup by its backup_id ('VIN/filename.abt')."""
        resolved = (self.root_dir / backup_id).resolve()
        root_resolved = self.root_dir.resolve()
        if not str(resolved).startswith(str(root_resolved)):
            raise ValueError("Invalid backup path")
        if not resolved.exists():
            raise FileNotFoundError(f"Backup not found: {backup_id}")
        return parse_abt(resolved.read_text(encoding="utf-8"))
