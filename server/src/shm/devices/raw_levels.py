from collections.abc import Iterable, Mapping
from typing import Any


class RawLevels:
    """The last raw brightness level sent to each topic, until a regular command supersedes it."""

    def __init__(self) -> None:
        self._levels: dict[str, int] = {}

    def __bool__(self) -> bool:
        return bool(self._levels)

    def clear(self) -> None:
        """Forget every pending level."""
        self._levels.clear()

    def track(self, commands: list[tuple[str, dict[str, Any]]]) -> None:
        """Remember the last raw level until a regular brightness or OFF supersedes it."""
        for topic, payload in commands:
            if "command" in payload:
                self._levels[topic] = payload["command"]["payload"]["level"]
            elif "brightness" in payload or payload.get("state") == "OFF":
                self._levels.pop(topic, None)

    def retarget(self, groups: Mapping[str, Iterable[str]], lit_topics: list[str]) -> None:
        """Carry a pending group level to its still-lit members when control becomes individual.

        `groups` maps each group topic to its members' topics.
        """
        if not self._levels:
            return
        lit = set(lit_topics)
        for group_topic, members in groups.items():
            if group_topic in lit:
                continue
            group_level = self._levels.pop(group_topic, None)
            if group_level is not None:
                for topic in members:
                    if topic in lit:
                        self._levels.setdefault(topic, group_level)
        for topic in self._levels.keys() - lit:
            del self._levels[topic]

    def corrections(self, desired: Mapping[str, int]) -> list[tuple[str, dict[str, Any]]]:
        """Return brightness commands for the topics whose raw level matches their desired level."""
        return [
            (topic, {"brightness": level, "transition": 0})
            for topic, level in self._levels.items()
            if desired.get(topic) == level
        ]
