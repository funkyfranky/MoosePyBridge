"""Rotating conflict diagnostics and bounded, read-only run summaries."""

from __future__ import annotations

from collections import Counter, deque
from datetime import datetime, timezone
import json
import logging
from logging.handlers import RotatingFileHandler
from pathlib import Path
import time
import uuid
from typing import Any


LOGGER = logging.getLogger("moosebridge.conflict")
LOGGER.addHandler(logging.NullHandler())
LOGGER.propagate = False


def record_diagnostic(diagnostic_event: str, **data: Any) -> None:
    """Emit structured diagnostics without changing mission execution policy."""

    LOGGER.log(
        logging.ERROR if diagnostic_event == "run.failed" else logging.INFO,
        diagnostic_event, extra={"conflict_event": diagnostic_event, "conflict_data": data},
    )


def discover_dcs_logs(saved_games: Path | None = None) -> tuple[Path, ...]:
    """Find standard DCS profile logs, newest first; do not assume a profile."""

    directory = saved_games or Path.home() / "Saved Games"
    found = []
    for path in directory.glob("DCS*/Logs/dcs.log"):
        try:
            found.append((path.stat().st_mtime, path))
        except OSError:
            continue
    return tuple(path for _, path in sorted(found, key=lambda item: item[0], reverse=True))


class _DiagnosticFormatter(logging.Formatter):
    def __init__(self, owner: ConflictDiagnosticLog):
        super().__init__()
        self.owner = owner

    def format(self, record: logging.LogRecord) -> str:
        state = self.owner.state
        clock = getattr(state, "clock", None)
        payload = {
            "schema_version": 1,
            "timestamp_utc": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
            "run_id": self.owner.run_id,
            "elapsed_wall_s": round(time.monotonic() - self.owner.started, 3),
            "audit_session_id": getattr(state, "audit_session_id", None),
            "mission_generation": getattr(state, "mission_generation", None),
            "mission_time": getattr(clock, "mission_time", None),
            "level": record.levelname,
            "logger": record.name,
            "event": getattr(record, "conflict_event", "python.log"),
            "message": record.getMessage(),
            "data": getattr(record, "conflict_data", {}),
        }
        if record.exc_info:
            payload["traceback"] = self.formatException(record.exc_info)
        return json.dumps(payload, ensure_ascii=False, default=str)


class ConflictDiagnosticLog:
    """Flush JSONL records immediately; retain at most five 8 MiB backups.

    One active conflict runner owns this process-wide diagnostic sink. Standard
    Python INFO, WARNING and ERROR logs are included while the sink is open.
    Handler write errors use Python logging's error reporting, not task failure.
    """

    def __init__(self, path: Path, *, max_bytes: int = 8 * 1024 * 1024, backups: int = 5):
        if max_bytes <= 0 or backups < 1:
            raise ValueError("diagnostic max_bytes and backups must be positive")
        self.path = Path(path).resolve()
        self.run_id = uuid.uuid4().hex
        self.started = time.monotonic()
        self.state = None
        self.path.parent.mkdir(parents=True, exist_ok=True)
        # A killed writer may leave a partial final record. Separate new output
        # so readers can skip the damaged line and still read the next run.
        if self.path.exists() and self.path.stat().st_size:
            with self.path.open("rb+") as stream:
                stream.seek(-1, 2)
                if stream.read(1) != b"\n":
                    stream.seek(0, 2)
                    stream.write(b"\n")
        self.handler = RotatingFileHandler(
            self.path, maxBytes=max_bytes, backupCount=backups, encoding="utf-8",
        )
        self.handler.setLevel(logging.INFO)
        self.handler.setFormatter(_DiagnosticFormatter(self))

    def __enter__(self):
        self._previous = LOGGER.level, LOGGER.propagate
        LOGGER.setLevel(logging.INFO)
        LOGGER.propagate = False
        LOGGER.addHandler(self.handler)
        logging.getLogger().addHandler(self.handler)
        return self

    def __exit__(self, *args):
        LOGGER.removeHandler(self.handler)
        logging.getLogger().removeHandler(self.handler)
        LOGGER.setLevel(self._previous[0])
        LOGGER.propagate = self._previous[1]
        self.handler.close()


def _log_files(path: Path) -> list[Path]:
    backups = []
    for candidate in path.parent.glob(path.name + ".*"):
        suffix = candidate.name[len(path.name) + 1:]
        if suffix.isdigit():
            backups.append((int(suffix), candidate))
    return [item for _, item in sorted(backups, reverse=True)] + ([path] if path.exists() else [])


def summarize_conflict_log(path: Path, *, run_id: str | None = None, dcs_log: Path | None = None) -> dict:
    """Summarize the latest retained run, tolerating truncated JSONL records.

    DCS excerpts are bounded supplemental evidence, not automatically attributed
    to a run: DCS timestamps, log rotation, and mission clocks differ.
    """

    files = _log_files(Path(path))
    if not files:
        raise FileNotFoundError(f"No conflict diagnostic log found at {path}")
    selected = run_id
    counts: Counter = Counter()
    statuses: Counter = Counter()
    cycles: deque = deque(maxlen=20)
    problems: deque = deque(maxlen=20)
    evidence: deque = deque(maxlen=10)
    first = last = observation = stopped = counters = None
    decisions = {}
    start_retained = False
    skipped = 0
    for source in files:
        with source.open(encoding="utf-8", errors="replace") as stream:
            for line in stream:
                try:
                    record = json.loads(line)
                except (ValueError, TypeError):
                    skipped += 1
                    continue
                if (
                    not isinstance(record, dict) or not record.get("run_id")
                    or not isinstance(record.get("event"), str)
                    or not isinstance(record.get("data"), dict)
                ):
                    skipped += 1
                    continue
                if run_id is None and record["run_id"] != selected:
                    selected = record["run_id"]
                    counts.clear()
                    statuses.clear()
                    cycles.clear()
                    problems.clear()
                    evidence.clear()
                    first = last = observation = stopped = counters = None
                    decisions.clear()
                    start_retained = False
                if record["run_id"] != selected:
                    continue
                first = first or record
                last = record
                event = record.get("event", "unknown")
                data = record.get("data") or {}
                counts[event] += 1
                if event == "run.started":
                    start_retained = True
                if event == "cycle.completed":
                    statuses[f"{data.get('coalition')}:{data.get('status')}"] += 1
                    cycles.append(data)
                if event == "observation.polled":
                    observation = data
                if event == "run.counters":
                    counters = data
                if event == "decision.evaluated":
                    decisions[data.get("coalition", "unknown")] = data
                if event in {"situation.event", "situation.changed"}:
                    evidence.append({"timestamp_utc": record.get("timestamp_utc"), **data})
                if event in {"run.completed", "run.interrupted", "run.failed"}:
                    stopped = event
                if record.get("level") in {"WARNING", "ERROR", "CRITICAL"} or event == "run.failed":
                    problems.append(record)
    if last is None:
        raise ValueError("No matching readable conflict run was retained")
    candidates = discover_dcs_logs()
    selected_dcs = dcs_log or (candidates[0] if candidates else None)
    return {
        "run_id": selected, "run_start_retained": start_retained,
        "terminal_event": stopped, "first_timestamp_utc": first.get("timestamp_utc"),
        "last_timestamp_utc": last.get("timestamp_utc"),
        "last_mission_generation": last.get("mission_generation"),
        "last_mission_time": last.get("mission_time"),
        "elapsed_wall_s": last.get("elapsed_wall_s"),
        "event_counts": dict(counts), "cycle_status_counts": dict(statuses),
        "latest_observation": observation, "recent_cycles": list(cycles),
        "latest_decisions": decisions, "final_counters": counters,
        "recent_situation_changes": list(evidence),
        "recent_problems": list(problems), "skipped_records": skipped,
        "files": [str(item) for item in files],
        "dcs_log_candidates": [str(item) for item in candidates],
        "dcs": _dcs_excerpt(selected_dcs) if selected_dcs else None,
    }


def _dcs_excerpt(path: Path) -> dict:
    result = {"path": str(path), "scope": "recent_tail_not_time_correlated"}
    try:
        with path.open("rb") as stream:
            size = stream.seek(0, 2)
            stream.seek(max(0, size - 512 * 1024))
            if stream.tell():
                stream.readline()
            lines = stream.read().decode("utf-8", errors="replace").splitlines()
        result["size_bytes"] = size
        result["relevant_tail_lines"] = [
            line for line in lines
            if any(token in line.lower() for token in ("error", "warning", "moosebridge", "moose bridge"))
        ][-50:]
    except OSError as exc:
        result["read_error"] = str(exc)
    return result
