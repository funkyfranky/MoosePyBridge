from __future__ import annotations

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest

from moosebridge.clock import DcsTime
from moosebridge.legions import Cohort, Legion
from moosebridge.models import Intel, IntelContact, OpsZone
from moosebridge.server import DcsMissionEndedError
from moosebridge.state import MooseBridgeState
from moosebridge.strategic_observation import ConflictSituationMonitor


class _ObservedClient:
    def __init__(self):
        self.state = MooseBridgeState()
        self.state.clock = DcsTime(mission_time=100)
        self.relationship = SimpleNamespace(state=SimpleNamespace(value="war"))
        self.server = self
        self.events = []
        self.history_complete = True
        self.snapshots = []
        self.clock_reads = 0
        self.on_snapshot = None
        self.state.intel_objects = {
            f"INTEL:{side}": Intel.from_payload({"object_id": f"INTEL:{side}", "coalition": side})
            for side in ("blue", "red")
        }
        self.state.opszone_objects = {"OPSZONE:A": OpsZone.from_payload({
            "object_id": "OPSZONE:A", "owner_current_name": "blue", "threat_red": 0,
        })}
        self.state.legion_objects = {"LEGION:blue": Legion.from_payload({
            "object_id": "LEGION:blue", "coalition_name": "blue",
        })}
        self.state.cohort_objects = {"COHORT:A": Cohort.from_payload({
            "object_id": "COHORT:A", "legion_id": "LEGION:blue", "available_asset_count": 0,
        })}

    async def event_cursor(self):
        return "baseline"

    async def query_events(self, **kwargs):
        events, self.events = self.events, []
        return {"events": events, "history_complete": self.history_complete, "latest_event_id": "cursor"}

    async def get_time(self):
        self.clock_reads += 1
        return self.state.clock

    async def snapshot_kind(self, kind):
        self.snapshots.append(kind)
        if self.on_snapshot:
            self.on_snapshot(kind)


def test_snapshot_sampling_uses_mission_time_and_wall_fallback(monkeypatch):
    wall = [0.0]
    monkeypatch.setattr("moosebridge.strategic_observation.time", SimpleNamespace(monotonic=lambda: wall[0]))

    async def scenario():
        client = _ObservedClient()
        monitor = ConflictSituationMonitor(client)
        assert dict((await monitor()).changes) == {"blue": "observation_started", "red": "observation_started"}
        assert len(client.snapshots) == 6
        for second in (2, 4, 6, 8, 10, 12, 14):
            wall[0] = second
            assert not (await monitor()).changes
        assert len(client.snapshots) == 6  # Paused mission, no redundant samples.
        wall[0] = 15
        await monitor()
        assert len(client.snapshots) == 12  # Wall fallback still observes a paused mission.
        wall[0] = 17
        client.state.clock = DcsTime(mission_time=1000)
        await monitor()
        assert len(client.snapshots) == 18  # Acceleration uses the observed DCS clock.
        assert "all" not in client.snapshots
        assert client.clock_reads == 10

    asyncio.run(scenario())


@pytest.mark.parametrize("event", ["intel.new_contact", "intel.lost_contact"])
def test_intel_event_only_wakes_the_observing_coalition(event):
    async def scenario():
        client = _ObservedClient()
        monitor = ConflictSituationMonitor(client)
        await monitor()
        client.events = [{"event": event, "payload": {"intel_id": "INTEL:red"}}]
        assert (await monitor()).changes == (("red", event),)
        assert not (await monitor()).changes
        assert len(client.snapshots) == 6

    asyncio.run(scenario())


def test_sample_detects_threat_force_availability_and_private_contact_movement():
    async def scenario():
        client = _ObservedClient()
        monitor = ConflictSituationMonitor(client)
        await monitor()

        def attack(kind):
            if kind == "opszones":
                zone = client.state.opszone_objects["OPSZONE:A"]
                client.state.opszone_objects[zone.object_id] = replace(zone, is_contested=True, threat_red=16)

        client.on_snapshot = attack
        client.state.clock = DcsTime(mission_time=116)
        assert (await monitor()).changes == (("blue", "situation_changed"),)
        client.on_snapshot = None
        cohort = client.state.cohort_objects["COHORT:A"]
        client.state.cohort_objects[cohort.object_id] = replace(cohort, available_asset_count=2)
        assert (await monitor()).changes == (("blue", "situation_changed"),)
        client.state.intel_contact_objects = {"contact": IntelContact.from_payload({
            "object_id": "contact", "intel_id": "INTEL:red", "x": 100, "z": 100,
        })}
        assert (await monitor()).changes == (("red", "situation_changed"),)
        contact = client.state.intel_contact_objects["contact"]
        client.state.intel_contact_objects["contact"] = replace(contact, x=110)
        assert not (await monitor()).changes
        client.state.intel_contact_objects["contact"] = replace(contact, x=2100)
        assert (await monitor()).changes == (("red", "situation_changed"),)

    asyncio.run(scenario())


def test_history_gap_resamples_and_ownership_event_wakes_both_sides():
    async def scenario():
        client = _ObservedClient()
        monitor = ConflictSituationMonitor(client)
        await monitor()
        client.events = [{"event": "opszone.owner_changed", "payload": {}}]
        assert dict((await monitor()).changes) == {side: "opszone.owner_changed" for side in ("blue", "red")}
        client.history_complete = False
        assert dict((await monitor()).changes) == {side: "event_history_gap" for side in ("blue", "red")}
        assert len(client.snapshots) == 12

    asyncio.run(scenario())


@pytest.mark.parametrize("stage", ["event", "snapshot"])
def test_mission_end_aborts_observation_without_sampling_next_generation(stage):
    async def scenario():
        client = _ObservedClient()
        monitor = ConflictSituationMonitor(client)
        if stage == "event":
            client.events = [{"event": "mission.ended", "payload": {}}]
        else:
            client.on_snapshot = lambda kind: setattr(client.state, "mission_generation", 1)
        with pytest.raises(DcsMissionEndedError):
            await monitor()
        assert len(client.snapshots) == (0 if stage == "event" else 1)

    asyncio.run(scenario())


def test_event_poll_continues_during_slow_snapshot_batch():
    async def scenario():
        client = _ObservedClient()
        monitor = ConflictSituationMonitor(client)
        await monitor.poll()
        started, release = asyncio.Event(), asyncio.Event()

        async def snapshot(kind):
            started.set()
            await release.wait()

        client.snapshot_kind = snapshot
        sample_task = asyncio.create_task(monitor.sample())
        try:
            await asyncio.wait_for(started.wait(), 1)
            client.events = [{"event": "intel.new_contact", "payload": {"intel_id": "INTEL:red"}}]
            observation = await asyncio.wait_for(monitor.poll(), 1)
            assert observation.changes == (("red", "intel.new_contact"),)
            client.events = [{"event": "mission.ended", "payload": {}}]
            with pytest.raises(DcsMissionEndedError):
                await asyncio.wait_for(monitor.poll(), 1)
        finally:
            sample_task.cancel()
            await asyncio.gather(sample_task, return_exceptions=True)

    asyncio.run(scenario())


def test_control_observation_uses_daemon_clock_without_dcs_commands():
    async def scenario():
        client = _ObservedClient()
        monitor = ConflictSituationMonitor(client)

        async def status():
            return {"mission_generation": 0, "mission_ended": False, "clock": {"mission_time": 200}}

        client.observe_mission = status
        observation = await monitor.poll()
        assert observation.mission_time == 200
        assert client.clock_reads == 0
        assert client.snapshots == []
        assert client.state.clock.mission_time == 100

    asyncio.run(scenario())
