"""Bounded situation observation independent of strategic decision cadence."""

from __future__ import annotations

from dataclasses import dataclass
import math
import time
from typing import TYPE_CHECKING

from .server import DcsMissionEndedError
from .clock import DcsTime
from .conflict_diagnostics import record_diagnostic
from .strategic import normalize_coalition

if TYPE_CHECKING:
    from .sdk import MooseBridgeClient


@dataclass(frozen=True, slots=True)
class ConflictObservation:
    """Clock and coalition-scoped reasons to reconsider a planning pause."""

    mission_generation: int
    mission_time: float | None
    changes: tuple[tuple[str, str], ...] = ()


class ConflictSituationMonitor:
    """Observe events and periodically sample selected strategic state.

    Call at the coordinator poll interval. Snapshot intervals use mission time
    with a wall-clock fallback; the caller bounds sampling under acceleration.
    Contacts are attributed through their own INTEL, never the target's side.
    """

    def __init__(self, client: MooseBridgeClient, *, snapshot_interval_s: float = 15.0) -> None:
        if not math.isfinite(snapshot_interval_s) or snapshot_interval_s <= 0:
            raise ValueError("snapshot_interval_s must be finite and positive")
        self.client = client
        self.snapshot_interval_s = snapshot_interval_s
        self._generation = client.state.mission_generation
        self._cursor: str | None = None
        self._started = False
        self._last_sample_wall: float | None = None
        self._last_sample_mission: float | None = None
        self._signatures: dict[str, tuple] = {}
        self._force_sample = False
        self._observed_mission_time: float | None = None
        self.poll_count = 0
        self.snapshot_batches = 0

    async def __call__(self) -> ConflictObservation:
        """Observe and sample sequentially for standalone callers."""

        observation = await self.poll()
        sampled = await self.sample()
        changes = dict(sampled.changes) if sampled else {}
        changes.update(observation.changes)
        return ConflictObservation(observation.mission_generation, observation.mission_time, tuple(sorted(changes.items())))

    async def poll(self) -> ConflictObservation:
        """Read events and time without requesting world snapshots."""

        self.poll_count += 1
        if self.client.state.mission_generation != self._generation:
            raise DcsMissionEndedError("DCS mission changed during situation observation")
        changes: dict[str, str] = {}
        if not self._started:
            self._cursor = await self.client.server.event_cursor()
            self._started = True
            # A restarted observer has no baseline for changes during downtime.
            changes.update(blue="observation_started", red="observation_started")
            self._signatures = {side: self._signature(side) for side in ("blue", "red")}
        events = await self.client.server.query_events(after_id=self._cursor)
        self._cursor = events.get("latest_event_id") or self._cursor
        if not events.get("history_complete", False):
            changes.update(blue="event_history_gap", red="event_history_gap")
            self._force_sample = True
        for event in events.get("events", ()):
            name = event.get("event")
            payload = event.get("payload") or {}
            affected = []
            if name == "mission.ended":
                raise DcsMissionEndedError("DCS mission ended during situation observation")
            if name in {
                "opszone.owner_changed", "opszone.coalition_changed",
                "territory.coalition_changed", "airbase.coalition_changed",
                # Confirmed destruction is shared strategic feedback in the SDK.
                "object.destroyed",
            }:
                changes.update(blue=name, red=name)
                affected = ["blue", "red"]
            elif name in {"intel.new_contact", "intel.lost_contact"}:
                intel = self.client.state.intel_objects.get(payload.get("intel_id"))
                coalition = normalize_coalition(intel.coalition) if intel else None
                if coalition in {"blue", "red"}:
                    changes[coalition] = name
                    affected = [coalition]
            if affected:
                record_diagnostic(
                    "situation.event", bridge_event_id=event.get("id"),
                    event=name, affected_coalitions=affected, payload=payload,
                )

        observe_mission = getattr(self.client.server, "observe_mission", None)
        if callable(observe_mission):
            status = await observe_mission()
            if status.get("mission_ended") or status.get("mission_generation") != self._generation:
                raise DcsMissionEndedError("DCS mission changed during situation observation")
            clock = DcsTime.from_message(status.get("clock") or {})
        else:
            clock = await self.client.get_time()
        self._observed_mission_time = clock.mission_time
        if self.client.state.mission_generation != self._generation:
            raise DcsMissionEndedError("DCS mission changed during situation observation")
        return ConflictObservation(self._generation, clock.mission_time, tuple(sorted(changes.items())))

    async def sample(self) -> ConflictObservation:
        """Sample due state and compare signatures at a protected planning boundary."""

        if self.client.state.mission_generation != self._generation:
            raise DcsMissionEndedError("DCS mission changed before situation sampling")
        changes: dict[str, str] = {}
        now = time.monotonic()
        clock = self.client.state.clock
        mission_time = self._observed_mission_time
        if mission_time is None:
            mission_time = clock.mission_time if clock else None
        sample_due = (
            self._last_sample_wall is None
            or now - self._last_sample_wall >= self.snapshot_interval_s
            or (
                mission_time is not None and self._last_sample_mission is not None
                and mission_time - self._last_sample_mission >= self.snapshot_interval_s
            )
            or self._force_sample
        )
        if sample_due:
            # A new event-history gap during this batch must request another sample.
            self._force_sample = False
            sample_started = time.monotonic()
            for kind in ("opszones", "territories", "legions", "cohorts", "intels", "intel_contacts"):
                await self.client.snapshot_kind(kind)
                if self.client.state.mission_generation != self._generation:
                    raise DcsMissionEndedError("DCS mission changed during situation sampling")
            self._last_sample_wall = time.monotonic()
            self._last_sample_mission = mission_time
            self.snapshot_batches += 1
            record_diagnostic(
                "situation.sampled", snapshot_batches=self.snapshot_batches,
                poll_count=self.poll_count,
                duration_wall_s=round(time.monotonic() - sample_started, 3),
            )

        for coalition in ("blue", "red"):
            signature = self._signature(coalition)
            if coalition in self._signatures and signature != self._signatures[coalition]:
                changes.setdefault(coalition, "situation_changed")
                record_diagnostic(
                    "situation.changed", coalition=coalition,
                    changes=_signature_changes(self._signatures[coalition], signature),
                )
            self._signatures[coalition] = signature
        if self.client.state.mission_generation != self._generation:
            raise DcsMissionEndedError("DCS mission changed during situation observation")
        return ConflictObservation(self._generation, mission_time, tuple(sorted(changes.items())))

    def _signature(self, coalition: str) -> tuple:
        state = self.client.state
        legions = {
            item.object_id for item in state.legion_objects.values()
            if normalize_coalition(item.coalition_name or item.coalition) == coalition
        }
        intels = {
            item.object_id for item in state.intel_objects.values()
            if normalize_coalition(item.coalition) == coalition
        }
        # Ownership is strategic control data. Detailed zone threats only wake
        # the owning side; enemy-force observation comes through its own INTEL.
        zones = tuple(sorted(
            (item.object_id, item.owner_current_name,
             (item.is_contested, item.threat_red, item.threat_blue)
             if normalize_coalition(item.owner_current_name) == coalition else ())
            for item in state.opszone_objects.values()
        ))
        territories = tuple(sorted(
            (item.object_id, item.coalition) for item in state.territory_objects.values()
        ))
        forces = tuple(sorted(
            (item.object_id, item.available_asset_count)
            for item in state.cohort_objects.values() if item.legion_id in legions
        ))
        contacts = tuple(sorted(
            (item.object_id, item.threat_level, _cell(item.x), _cell(item.z))
            for item in state.intel_contact_objects.values() if item.intel_id in intels
        ))
        return zones, territories, forces, contacts, self.client.relationship.state.value


def _cell(value: float | None) -> int | None:
    """Ignore small position jitter while noticing contact movement."""

    return math.floor(value / 1000.0) if value is not None else None


def _signature_changes(previous: tuple, current: tuple) -> dict:
    """Retain only changed object values, with the same observation boundaries."""

    changes = {}
    for index, kind in enumerate(("zones", "territories", "forces", "contacts")):
        before = {item[0]: item[1:] for item in previous[index]}
        after = {item[0]: item[1:] for item in current[index]}
        items = [
            {"object_id": key, "before": before.get(key), "after": after.get(key)}
            for key in sorted(before.keys() | after.keys()) if before.get(key) != after.get(key)
        ]
        if items:
            changes[kind] = items
    if previous[4] != current[4]:
        changes["relationship"] = {"before": previous[4], "after": current[4]}
    return changes
