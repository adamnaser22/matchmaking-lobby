"""Core matchmaking logic, kept free of web/framework code so it is easy to test.

Players join a per-region queue with a skill rating. On every tick the
matchmaker sorts each region's queue by skill and pairs neighbours whose skill
gap fits inside both players' search window. The window starts narrow and
widens the longer a player waits, up to a cap. Players who wait longer than
the timeout are removed from the queue as "timed_out".
"""

from __future__ import annotations

import time
import uuid
from collections.abc import Callable
from dataclasses import dataclass, field

REGIONS = ("eu", "na", "asia")

SEARCHING = "searching"
MATCHED = "matched"
CANCELLED = "cancelled"
TIMED_OUT = "timed_out"


class MatchmakingError(Exception):
    """Base class for expected, client-caused errors."""


class TicketNotFoundError(MatchmakingError):
    def __init__(self, ticket_id: str):
        super().__init__(f"ticket '{ticket_id}' does not exist")
        self.ticket_id = ticket_id


class AlreadyQueuedError(MatchmakingError):
    def __init__(self, player_id: str, ticket_id: str):
        super().__init__(f"player '{player_id}' is already queued with ticket '{ticket_id}'")
        self.player_id = player_id
        self.ticket_id = ticket_id


class InvalidStateError(MatchmakingError):
    def __init__(self, ticket_id: str, status: str):
        super().__init__(f"ticket '{ticket_id}' is already {status}")
        self.ticket_id = ticket_id
        self.status = status


@dataclass
class Ticket:
    id: str
    player_id: str
    skill: int
    region: str
    created_at: float
    status: str = SEARCHING
    finished_at: float | None = None
    match_id: str | None = None
    opponent: Ticket | None = field(default=None, repr=False)

    def waited(self, now: float) -> float:
        end = self.finished_at if self.finished_at is not None else now
        return end - self.created_at


@dataclass(frozen=True)
class Match:
    match_id: str
    region: str
    player_a: Ticket
    player_b: Ticket
    skill_gap: int


@dataclass
class TickResult:
    matches: list[Match] = field(default_factory=list)
    timed_out: list[Ticket] = field(default_factory=list)


class Matchmaker:
    def __init__(
        self,
        base_window: int = 100,
        widen_per_second: float = 25.0,
        max_window: int = 600,
        timeout_seconds: float = 30.0,
        retention_seconds: float = 600.0,
        clock: Callable[[], float] = time.monotonic,
    ):
        self.base_window = base_window
        self.widen_per_second = widen_per_second
        self.max_window = max_window
        self.timeout_seconds = timeout_seconds
        self.retention_seconds = retention_seconds
        self.clock = clock
        self.last_tick: float = clock()
        self._tickets: dict[str, Ticket] = {}
        self._active_by_player: dict[str, str] = {}

    # ----- queue operations -------------------------------------------------
    def enqueue(self, player_id: str, skill: int, region: str) -> Ticket:
        if region not in REGIONS:
            raise ValueError(f"unknown region '{region}'")
        existing = self._active_by_player.get(player_id)
        if existing is not None:
            raise AlreadyQueuedError(player_id, existing)
        ticket = Ticket(
            id=uuid.uuid4().hex[:12],
            player_id=player_id,
            skill=skill,
            region=region,
            created_at=self.clock(),
        )
        self._tickets[ticket.id] = ticket
        self._active_by_player[player_id] = ticket.id
        return ticket

    def get(self, ticket_id: str) -> Ticket:
        try:
            return self._tickets[ticket_id]
        except KeyError:
            raise TicketNotFoundError(ticket_id) from None

    def cancel(self, ticket_id: str) -> Ticket:
        ticket = self.get(ticket_id)
        if ticket.status != SEARCHING:
            raise InvalidStateError(ticket_id, ticket.status)
        self._finish(ticket, CANCELLED, self.clock())
        return ticket

    def queue_sizes(self) -> dict[str, int]:
        sizes = dict.fromkeys(REGIONS, 0)
        for ticket in self._tickets.values():
            if ticket.status == SEARCHING:
                sizes[ticket.region] += 1
        return sizes

    def reset(self) -> None:
        self._tickets.clear()
        self._active_by_player.clear()
        self.last_tick = self.clock()

    # ----- matching ---------------------------------------------------------
    def window_for(self, ticket: Ticket, now: float) -> float:
        widened = self.base_window + self.widen_per_second * (now - ticket.created_at)
        return min(self.max_window, widened)

    def tick(self, now: float | None = None) -> TickResult:
        now = self.clock() if now is None else now
        result = TickResult()

        for ticket in self._searching():
            if now - ticket.created_at >= self.timeout_seconds:
                self._finish(ticket, TIMED_OUT, now)
                result.timed_out.append(ticket)

        for region in REGIONS:
            pool = sorted(
                (t for t in self._searching() if t.region == region),
                key=lambda t: t.skill,
            )
            i = 0
            while i < len(pool) - 1:
                a, b = pool[i], pool[i + 1]
                gap = b.skill - a.skill
                if gap <= min(self.window_for(a, now), self.window_for(b, now)):
                    result.matches.append(self._pair(a, b, gap, now))
                    i += 2
                else:
                    i += 1

        self._prune(now)
        self.last_tick = now
        return result

    # ----- internals --------------------------------------------------------
    def _searching(self) -> list[Ticket]:
        return [t for t in self._tickets.values() if t.status == SEARCHING]

    def _pair(self, a: Ticket, b: Ticket, gap: int, now: float) -> Match:
        match_id = "m-" + uuid.uuid4().hex[:10]
        for ticket, other in ((a, b), (b, a)):
            ticket.match_id = match_id
            ticket.opponent = other
            self._finish(ticket, MATCHED, now)
        return Match(match_id=match_id, region=a.region, player_a=a, player_b=b, skill_gap=gap)

    def _finish(self, ticket: Ticket, status: str, now: float) -> None:
        ticket.status = status
        ticket.finished_at = now
        if self._active_by_player.get(ticket.player_id) == ticket.id:
            del self._active_by_player[ticket.player_id]

    def _prune(self, now: float) -> None:
        stale = [
            tid
            for tid, t in self._tickets.items()
            if t.finished_at is not None and now - t.finished_at > self.retention_seconds
        ]
        for tid in stale:
            del self._tickets[tid]
