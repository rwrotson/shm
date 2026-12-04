"""When a scene's next command may go out without overflowing the Zigbee broadcast table."""

import math
from collections import deque
from dataclasses import dataclass


class BroadcastWindow:
    """Broadcasts sent recently; each holds an entry of the coordinator's table for `lifetime` s.

    The coordinator refuses (BUSY) a broadcast while `limit` of its own are still in the table, so
    the window is shared by every scene that broadcasts (Zigbee groups).
    """

    def __init__(self, limit: int, lifetime: float) -> None:
        self.limit = limit
        self.lifetime = lifetime
        self._sent: deque[float] = deque()

    def _expire(self, now: float) -> None:
        while self._sent and self._sent[0] + self.lifetime <= now:
            self._sent.popleft()

    def free(self, now: float) -> int:
        """Return how many broadcasts may go out now."""
        self._expire(now)
        return self.limit - len(self._sent)

    def next_expiry(self, now: float) -> float | None:
        """Return when the oldest entry frees, or None when the window is empty."""
        self._expire(now)
        return self._sent[0] + self.lifetime if self._sent else None

    def add(self, count: int, now: float) -> None:
        """Record `count` broadcasts sent now."""
        self._sent.extend([now] * count)


@dataclass(frozen=True)
class Plan:
    """When to send: `delay` seconds from now; `final` when it spends the reserved entry."""

    delay: float
    final: bool = False


# The entry kept for the last value of a drag, so a released fader is answered at once.
RESERVE = 1


def plan_send(  # noqa: PLR0913 - the inputs of one decision
    window: BroadcastWindow,
    now: float,
    *,
    cost: int,
    last_sent: float,
    interval: float,
    quiet_at: float,
) -> Plan:
    """Plan a change that costs `cost` broadcasts.

    Commands keep at least `interval` apart. While a fader moves, the free entries (less the
    reserve) are spread evenly until the oldest one frees, so a long drag keeps updating at an
    even pace instead of spending the table at once and then stalling. Once the scene has been
    quiet (`quiet_at`, the time of its last change plus the adapter's quiet time) the fader has
    most likely been released: its change goes out with any free entry, even the reserve.
    """
    earliest = max(now, last_sent + interval)
    if cost == 0:
        return Plan(earliest - now)
    # A change larger than the spare window could never be paced: it waits for an empty window
    # at most. Adapters keep their batches within it (see `ZigbeeGroupAdapter`).
    cost = min(cost, window.limit - RESERVE)
    free = window.free(now)
    spare = free - RESERVE
    oldest = window.next_expiry(now)
    if spare < cost:
        # Plan again once an entry frees.
        paced = max(earliest, oldest if oldest is not None else now)
    elif oldest is None or math.isinf(last_sent):
        paced = earliest
    else:
        # The time t at which t - last_sent equals the share of (oldest - t) one change may use.
        paced = max(earliest, (last_sent * spare + oldest * cost) / (spare + cost))
    # A quiet scene (the fader released) does not wait for the pace: its last change goes out
    # with any free entry, the reserve included.
    if free >= cost:
        quiet = max(earliest, quiet_at)
        if quiet < paced:
            return Plan(quiet - now, final=True)
    return Plan(paced - now)
