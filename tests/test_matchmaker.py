import pytest

from app.matchmaker import (
    CANCELLED,
    MATCHED,
    SEARCHING,
    TIMED_OUT,
    AlreadyQueuedError,
    InvalidStateError,
    Matchmaker,
    TicketNotFoundError,
)


class FakeClock:
    def __init__(self):
        self.now = 1000.0

    def __call__(self):
        return self.now


@pytest.fixture
def clock():
    return FakeClock()


@pytest.fixture
def mm(clock):
    return Matchmaker(base_window=100, widen_per_second=25, max_window=600, timeout_seconds=30, clock=clock)


def test_close_players_are_matched_immediately(mm):
    a = mm.enqueue("alice", 1500, "eu")
    b = mm.enqueue("bob", 1540, "eu")

    result = mm.tick()

    assert len(result.matches) == 1
    assert result.matches[0].skill_gap == 40
    assert a.status == b.status == MATCHED
    assert a.opponent is b and b.opponent is a
    assert a.match_id == b.match_id


def test_search_window_widens_with_wait_time(mm, clock):
    a = mm.enqueue("alice", 1500, "eu")
    mm.enqueue("bob", 1800, "eu")  # gap 300, starting window is only 100

    assert mm.tick().matches == []

    clock.now += 8  # window = 100 + 25 * 8 = 300
    result = mm.tick()

    assert len(result.matches) == 1
    assert a.status == MATCHED


def test_outlier_times_out(mm, clock):
    outlier = mm.enqueue("smurf", 2990, "asia")
    mm.enqueue("casual", 1200, "asia")  # gap is above the 600 cap

    clock.now += 30
    result = mm.tick()

    assert result.matches == []
    assert {t.player_id for t in result.timed_out} == {"smurf", "casual"}
    assert outlier.status == TIMED_OUT


def test_regions_are_never_mixed(mm):
    mm.enqueue("eu_player", 1500, "eu")
    mm.enqueue("na_player", 1500, "na")

    assert mm.tick().matches == []
    assert mm.queue_sizes() == {"eu": 1, "na": 1, "asia": 0}


def test_closest_neighbours_are_paired(mm):
    mm.enqueue("p1", 1000, "eu")
    mm.enqueue("p2", 1010, "eu")
    mm.enqueue("p3", 1090, "eu")
    mm.enqueue("p4", 1095, "eu")

    pairs = {frozenset((m.player_a.player_id, m.player_b.player_id)) for m in mm.tick().matches}

    assert pairs == {frozenset({"p1", "p2"}), frozenset({"p3", "p4"})}


def test_player_cannot_queue_twice(mm):
    mm.enqueue("alice", 1500, "eu")
    with pytest.raises(AlreadyQueuedError):
        mm.enqueue("alice", 1500, "eu")


def test_cancel_frees_the_player_and_cannot_repeat(mm):
    ticket = mm.enqueue("alice", 1500, "eu")

    mm.cancel(ticket.id)
    assert ticket.status == CANCELLED
    with pytest.raises(InvalidStateError):
        mm.cancel(ticket.id)

    again = mm.enqueue("alice", 1500, "eu")
    assert again.status == SEARCHING


def test_unknown_ticket_and_region(mm):
    with pytest.raises(TicketNotFoundError):
        mm.get("does-not-exist")
    with pytest.raises(ValueError):
        mm.enqueue("alice", 1500, "mars")


def test_finished_tickets_are_pruned(mm, clock):
    ticket = mm.enqueue("alice", 1500, "eu")
    mm.cancel(ticket.id)

    clock.now += mm.retention_seconds + 1
    mm.tick()

    with pytest.raises(TicketNotFoundError):
        mm.get(ticket.id)
