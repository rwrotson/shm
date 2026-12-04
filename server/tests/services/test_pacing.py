import math
from itertools import pairwise

from shm.services.pacing import RESERVE, BroadcastWindow, Plan, plan_send


def plan(
    window: BroadcastWindow,
    now: float,
    cost: int,
    last: float,
    quiet_at: float = math.inf,
) -> Plan:
    return plan_send(
        window,
        now,
        cost=cost,
        last_sent=last,
        interval=0.4,
        quiet_at=quiet_at,
    )


def test_window_frees_entries_after_their_lifetime() -> None:
    window = BroadcastWindow(9, 10)
    assert window.free(0) == 9
    assert window.next_expiry(0) is None
    window.add(3, 1)
    window.add(1, 2)
    assert window.free(5) == 5
    assert window.next_expiry(5) == 11
    assert window.free(11) == 8
    assert window.free(12) == 9


def test_first_change_goes_out_at_once() -> None:
    window = BroadcastWindow(8, 11)
    assert plan(window, 100, 1, -math.inf) == Plan(0)
    window.add(3, 100)
    # A new burst long after the last command is not paced either.
    assert plan(window, 105, 1, 50).delay == 0


def test_changes_keep_the_interval_apart() -> None:
    window = BroadcastWindow(8, 11)
    assert math.isclose(plan(window, 10.1, 0, 10).delay, 0.3)
    assert plan(window, 10.5, 0, 10).delay == 0


def test_free_entries_are_spread_until_the_oldest_frees() -> None:
    window = BroadcastWindow(8, 11)
    window.add(1, 0)
    # 7 free, 6 beside the reserve: one change may use a seventh of the 11 s.
    assert math.isclose(plan(window, 0, 1, 0).delay, 11 / 7)
    times = [0.0]
    now = 0.0
    while len(times) < 8:
        step = plan(window, now, 1, times[-1])
        now += step.delay
        if window.free(now) - RESERVE < 1:
            break
        window.add(1, now)
        times.append(now)
    gaps = [b - a for a, b in pairwise(times)]
    # Even gaps, never a burst followed by a stall.
    assert max(gaps) - min(gaps) < 0.01
    assert len(times) == 8


def test_reserve_waits_for_quiet_and_full_window_waits_for_expiry() -> None:
    window = BroadcastWindow(4, 10)
    window.add(3, 0)
    # Only the reserve is left: it goes once the scene is quiet.
    assert plan(window, 1, 1, 0, quiet_at=1.5) == Plan(0.5, final=True)
    assert plan(window, 2, 1, 0, quiet_at=1.5) == Plan(0, final=True)
    # Quiet only after the oldest entry frees: plan again then, as a normal change.
    assert plan(window, 2, 1, 0, quiet_at=20) == Plan(8)
    window.add(1, 2)
    assert plan(window, 3, 1, 2, quiet_at=0) == Plan(7)


def test_quiet_scene_skips_the_pace() -> None:
    window = BroadcastWindow(8, 11)
    window.add(1, 0)
    # Paced, the next change would wait 11/7 s; once quiet it goes at once.
    quiet = plan(window, 0.5, 1, 0, quiet_at=0.6)
    assert quiet.final
    assert math.isclose(quiet.delay, 0.1)
    assert math.isclose(plan(window, 0.5, 1, 0, quiet_at=5).delay, 11 / 7 - 0.5)


def test_a_cost_beyond_the_spare_window_waits_for_an_empty_window_only() -> None:
    window = BroadcastWindow(8, 10)
    # An empty window takes it at once.
    assert plan(window, 0, 12, -math.inf) == Plan(0)
    window.add(1, 1)
    # It waits for the last entry to free, not longer.
    assert plan(window, 2, 12, -math.inf) == Plan(9)
    assert plan(window, 11, 12, -math.inf) == Plan(0)
