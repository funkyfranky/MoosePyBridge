from __future__ import annotations

import asyncio
import json
import logging
from pathlib import Path
from types import SimpleNamespace

import pytest

from moosebridge.clock import DcsTime
from moosebridge.conflict_diagnostics import (
    ConflictDiagnosticLog, discover_dcs_logs, record_diagnostic, summarize_conflict_log,
)


def test_diagnostics_without_file_sink_do_not_spam_console(caplog):
    with caplog.at_level(logging.INFO):
        record_diagnostic("observation.polled", index=1)
    assert caplog.records == []


def test_jsonl_flush_context_exception_and_handler_cleanup(tmp_path):
    path = tmp_path / "conflict.jsonl"
    root_handlers = tuple(logging.getLogger().handlers)
    with ConflictDiagnosticLog(path) as sink:
        sink.state = SimpleNamespace(audit_session_id="server-a", mission_generation=2, clock=DcsTime(mission_time=15))
        record_diagnostic("execution.event", event="mission.submitted", auftrag_id="AUFTRAG:2")
        record = json.loads(path.read_text(encoding="utf-8").splitlines()[0])
        assert record["run_id"] == sink.run_id
        assert record["mission_generation"] == 2
        assert record["mission_time"] == 15
        assert record["audit_session_id"] == "server-a"
        assert record["data"]["event"] == "mission.submitted"
        assert record["timestamp_utc"].endswith("+00:00")
        try:
            raise RuntimeError("transport unavailable")
        except RuntimeError:
            logging.getLogger("moosebridge.test").exception("Command failed")
    records = [json.loads(line) for line in path.read_text(encoding="utf-8").splitlines()]
    assert len(records) == 2  # No propagation duplicates.
    assert records[-1]["level"] == "ERROR"
    assert "transport unavailable" in records[-1]["traceback"]
    assert tuple(logging.getLogger().handlers) == root_handlers


def test_rotation_is_bounded_and_reports_missing_run_start(tmp_path, monkeypatch):
    monkeypatch.setattr("moosebridge.conflict_diagnostics.discover_dcs_logs", lambda: ())
    path = tmp_path / "conflict.jsonl"
    with ConflictDiagnosticLog(path, max_bytes=1600, backups=2):
        record_diagnostic("run.started")
        for index in range(60):
            record_diagnostic("observation.polled", index=index, padding="x" * 100)
        record_diagnostic("run.completed", exit_code=0)
    assert len(list(tmp_path.glob("conflict.jsonl*"))) == 3
    assert all(item.stat().st_size < 1600 for item in tmp_path.glob("conflict.jsonl*"))
    report = summarize_conflict_log(path)
    assert report["run_start_retained"] is False
    assert report["terminal_event"] == "run.completed"
    assert report["latest_observation"]["index"] == 59
    assert report["skipped_records"] == 0


def test_latest_run_isolated_and_truncated_tail_repaired(tmp_path, monkeypatch):
    monkeypatch.setattr("moosebridge.conflict_diagnostics.discover_dcs_logs", lambda: ())
    path = tmp_path / "conflict.jsonl"
    with ConflictDiagnosticLog(path) as first:
        record_diagnostic("run.started")
        record_diagnostic("cycle.completed", coalition="red", status="blocked")
    with path.open("ab") as stream:
        stream.write(b'{"partial":')
    with ConflictDiagnosticLog(path) as second:
        record_diagnostic("run.started")
        record_diagnostic("cycle.completed", coalition="blue", status="completed")
        record_diagnostic("run.counters", observation_polls=12)
        record_diagnostic("run.interrupted", reason="operator stop")
    report = summarize_conflict_log(path)
    assert report["run_id"] == second.run_id
    assert report["run_start_retained"] is True
    assert report["cycle_status_counts"] == {"blue:completed": 1}
    assert report["skipped_records"] == 1
    assert report["final_counters"] == {"observation_polls": 12}
    assert report["terminal_event"] == "run.interrupted"
    old = summarize_conflict_log(path, run_id=first.run_id)
    assert old["cycle_status_counts"] == {"red:blocked": 1}
    assert old["terminal_event"] is None


def test_dcs_discovery_and_bounded_supplemental_excerpt(tmp_path, monkeypatch):
    saved = tmp_path / "Saved Games"
    dcs = saved / "DCS.testing" / "Logs" / "dcs.log"
    dcs.parent.mkdir(parents=True)
    dcs.write_text("INFO old unrelated data\n" * 40000 + "ERROR test diagnostic\n", encoding="utf-8")
    assert discover_dcs_logs(saved) == (dcs,)
    monkeypatch.setattr("moosebridge.conflict_diagnostics.discover_dcs_logs", lambda: (dcs,))
    path = tmp_path / "conflict.jsonl"
    with ConflictDiagnosticLog(path):
        record_diagnostic("run.started")
    report = summarize_conflict_log(path)
    assert report["dcs"]["scope"] == "recent_tail_not_time_correlated"
    assert report["dcs"]["relevant_tail_lines"] == ["ERROR test diagnostic"]
    assert report["dcs_log_candidates"] == [str(dcs)]
    missing = summarize_conflict_log(path, dcs_log=tmp_path / "missing.log")
    assert "read_error" in missing["dcs"]


@pytest.mark.parametrize("cancelled", [False, True])
def test_runner_logs_failure_or_operator_interruption(tmp_path, monkeypatch, cancelled):
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[1] / "examples" / "sdk"))
    import run_mission_conflict as runner
    monkeypatch.setattr(runner, "discover_dcs_logs", lambda: ())
    monkeypatch.setattr("moosebridge.conflict_diagnostics.discover_dcs_logs", lambda: ())
    error = asyncio.CancelledError if cancelled else RuntimeError

    async def fail(profile, diagnostics):
        raise error("test interruption")

    monkeypatch.setattr(runner, "_run", fail)
    path = tmp_path / "conflict.jsonl"
    with pytest.raises(error):
        asyncio.run(runner.run(diagnostic_path=path))
    report = summarize_conflict_log(path)
    assert report["terminal_event"] == ("run.interrupted" if cancelled else "run.failed")
    if not cancelled:
        assert report["recent_problems"][-1]["data"]["error"] == "test interruption"
        assert "RuntimeError" in report["recent_problems"][-1]["data"]["traceback"]
