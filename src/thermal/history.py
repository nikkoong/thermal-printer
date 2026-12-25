from __future__ import annotations

import json
import re
import secrets
from collections.abc import Iterable
from dataclasses import asdict, dataclass
from datetime import datetime
from pathlib import Path
from typing import Any

from PIL import Image

from .config import DATA_DIR


@dataclass
class JobRecord:
    id: str
    created_at: str
    title: str
    style: str
    width: int
    height: int
    bytes: int = 0
    duration_ms: int = 0
    transport: str = ""
    source: str | None = None
    dry_run: bool = False
    printed: bool = False
    preview_url: str = ""
    editable: bool = False  # The original request is stored, so it can be printed again.
    saved: bool = False  # Kept forever, and listed first.

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)


class HistoryStore:
    def __init__(self, directory: Path | None = None) -> None:
        self.directory = directory or (DATA_DIR / "history")

    def save(
        self,
        image: Image.Image,
        *,
        title: str,
        style: str,
        source: str | None,
        dry_run: bool,
        printed: bool,
        byte_count: int = 0,
        duration_ms: int = 0,
        transport: str = "",
        payload: dict[str, Any] | None = None,
    ) -> JobRecord:
        self.directory.mkdir(parents=True, exist_ok=True)
        now = datetime.now()
        job_id = now.strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(3)
        png_path = self.directory / f"{job_id}.png"
        image.save(png_path, format="PNG", optimize=True)
        record = JobRecord(
            id=job_id,
            created_at=now.isoformat(timespec="seconds"),
            title=title,
            style=style,
            width=image.width,
            height=image.height,
            bytes=byte_count,
            duration_ms=duration_ms,
            transport=transport,
            source=source,
            dry_run=dry_run,
            printed=printed,
            preview_url=f"/api/jobs/{job_id}/preview.png",
            editable=payload is not None,
        )
        if payload is not None:
            self._payload_path(job_id).write_text(json.dumps(payload))
        self._write(record)
        self.prune()
        return record

    def _payload_path(self, job_id: str) -> Path:
        # Not .json, which list() treats as a job record.
        return self.directory / f"{job_id}.request"

    def _write(self, record: JobRecord) -> None:
        path = self.directory / f"{record.id}.json"
        path.write_text(json.dumps(record.as_dict(), indent=2) + "\n")

    def payload(self, job_id: str) -> dict[str, Any] | None:
        if self.get(job_id) is None:
            return None
        try:
            return json.loads(self._payload_path(job_id).read_text())
        except (OSError, json.JSONDecodeError):
            return None

    def set_saved(self, job_id: str, saved: bool) -> JobRecord | None:
        found = self.get(job_id)
        if found is None:
            return None
        found[0].saved = saved
        self._write(found[0])
        return found[0]

    def delete(self, job_id: str) -> bool:
        if self.get(job_id) is None:
            return False
        self._remove(self.directory / f"{job_id}.json")
        return True

    def _remove(self, json_path: Path) -> None:
        for suffix in (".json", ".png", ".request"):
            json_path.with_suffix(suffix).unlink(missing_ok=True)

    def list(self, limit: int = 30) -> list[JobRecord]:
        if not self.directory.exists():
            return []
        """Every saved print, plus the most recent others."""
        records: list[JobRecord] = []
        recent = 0
        for path in self._newest_first():
            try:
                data = json.loads(path.read_text())
                record = JobRecord(**data)
            except (OSError, json.JSONDecodeError, TypeError):
                continue
            if not record.saved:
                recent += 1
                if recent > limit:
                    continue
            records.append(record)
        return records

    def _newest_first(self) -> Iterable[Path]:
        # Names start with the time, which stays put when a print is saved later.
        return sorted(self.directory.glob("*.json"), key=lambda path: path.name, reverse=True)

    def get(self, job_id: str) -> tuple[JobRecord, Path] | None:
        if not re.fullmatch(r"[A-Za-z0-9_.-]+", job_id):
            return None
        json_path = self.directory / f"{job_id}.json"
        png_path = self.directory / f"{job_id}.png"
        if not json_path.exists() or not png_path.exists():
            return None
        try:
            record = JobRecord(**json.loads(json_path.read_text()))
        except (OSError, json.JSONDecodeError, TypeError):
            return None
        return record, png_path

    def prune(self, keep: int = 200) -> None:
        if not self.directory.exists():
            return
        for old in list(self._newest_first())[keep:]:
            found = self.get(old.stem)
            if found is None or not found[0].saved:
                self._remove(old)
