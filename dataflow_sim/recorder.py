"""Per-component recording of structure crossings and their cycles."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any


@dataclass(frozen=True)
class Record:
    """One recorded value at a cycle, tagged with its source component.

    ``item`` is the recorded content. ``name`` identifies the component that
    produced the record; ``item_name`` exposes the content's own name when it
    has one.
    """

    cycle: int
    item: Any
    name: str = ""

    @property
    def item_name(self) -> str | None:
        """Return the recorded structure's own name, without its component."""
        value = getattr(self.item, "name", None)
        return value if isinstance(value, str) and value else None


class Recorder:
    """Record input/output structures and per-cycle numeric timelines.

    Records default to this Recorder's ``name``; callers may override it per
    record. Every component passes its own name explicitly.
    """

    def __init__(self, name: str = "") -> None:
        self.name = name
        self._inputs: list[Record] = []
        self._outputs: list[Record] = []
        self._outstanding: list[Record] = []
        self._credits: list[Record] = []
        self._clock: Callable[[], int] | None = None

    def record_input(
        self, cycle: int, item: Any, *, name: str | None = None
    ) -> None:
        """Record a structure entering the component."""
        self._inputs.append(
            Record(
                cycle=int(cycle),
                item=item,
                name=self.name if name is None else name,
            )
        )

    def record_output(
        self, cycle: int, item: Any, *, name: str | None = None
    ) -> None:
        """Record a structure leaving the component."""
        self._outputs.append(
            Record(
                cycle=int(cycle),
                item=item,
                name=self.name if name is None else name,
            )
        )

    def record_outstanding(
        self, cycle: int, value: int, *, name: str | None = None
    ) -> None:
        """Submit the outstanding value for one cycle.

        The timeline holds exactly one record per cycle. Submitting a cycle
        again replaces its value and name. Submitting a later cycle fills any
        intervening cycles with the previous record's value and name; before
        the first record, missing cycles have value 0.
        """
        _record_timeline_sample(
            self._outstanding,
            cycle=cycle,
            value=value,
            name=self.name if name is None else name,
            label="outstanding",
        )

    def record_credit(
        self, cycle: int, value: int, *, name: str | None = None
    ) -> None:
        """Submit the available Credit count for one cycle.

        The credit timeline has exactly one record per cycle. Submitting a
        cycle again replaces its value and name. Submitting a later cycle
        fills intervening cycles with the previous record's value and name;
        missing cycles before the first record have value 0. The value must
        be a non-negative integer.
        """
        _record_timeline_sample(
            self._credits,
            cycle=cycle,
            value=value,
            name=self.name if name is None else name,
            label="credit",
        )

    def bind_clock(self, clock: Callable[[], int]) -> None:
        """Bind a read-only cycle source used to extend numeric timelines."""
        if not callable(clock):
            raise TypeError("clock must be callable")
        self._clock = clock

    def _sync_timeline(self, timeline: list[Record]) -> None:
        """Fill unchanged cycles on read; no sampler keeps env.run alive."""
        if self._clock is None or not timeline:
            return
        cycle = self._clock()
        if not _is_non_negative_int(cycle):
            raise ValueError(
                "bound clock must return a non-negative integer"
            )
        while len(timeline) <= cycle:
            last = timeline[-1]
            timeline.append(
                Record(len(timeline), last.item, last.name)
            )

    def _sync_outstanding(self) -> None:
        self._sync_timeline(self._outstanding)

    def _sync_credits(self) -> None:
        self._sync_timeline(self._credits)

    @property
    def inputs(self) -> tuple[Record, ...]:
        """Return immutable input records in occurrence order."""
        return tuple(self._inputs)

    @property
    def outputs(self) -> tuple[Record, ...]:
        """Return immutable output records in occurrence order."""
        return tuple(self._outputs)

    @property
    def input_cycles(self) -> tuple[int, ...]:
        """Return the cycle of each recorded input."""
        return tuple(record.cycle for record in self._inputs)

    @property
    def output_cycles(self) -> tuple[int, ...]:
        """Return the cycle of each recorded output."""
        return tuple(record.cycle for record in self._outputs)

    @property
    def input_names(self) -> tuple[str, ...]:
        """Return the name attached to each recorded input."""
        return tuple(record.name for record in self._inputs)

    @property
    def output_names(self) -> tuple[str, ...]:
        """Return the name attached to each recorded output."""
        return tuple(record.name for record in self._outputs)

    @property
    def outstanding(self) -> tuple[Record, ...]:
        """Return one outstanding record per cycle from cycle 0."""
        self._sync_outstanding()
        return tuple(self._outstanding)

    @property
    def outstanding_records(self) -> tuple[Record, ...]:
        """Return outstanding samples using the same Record shape as I/O."""
        return self.outstanding

    @property
    def outstanding_history(self) -> tuple[int, ...]:
        """Return the outstanding value for each cycle from cycle 0."""
        return tuple(record.item for record in self.outstanding)

    @property
    def outstanding_cycles(self) -> tuple[int, ...]:
        """Return the cycle of each outstanding sample."""
        return tuple(record.cycle for record in self.outstanding)

    @property
    def outstanding_names(self) -> tuple[str, ...]:
        """Return the name attached to each outstanding sample."""
        return tuple(record.name for record in self.outstanding)

    @property
    def credits(self) -> tuple[Record, ...]:
        """Return one Credit-balance record per cycle from cycle 0."""
        self._sync_credits()
        return tuple(self._credits)

    @property
    def credit_records(self) -> tuple[Record, ...]:
        """Return Credit-balance samples using the same Record shape as I/O."""
        return self.credits

    @property
    def credit_history(self) -> tuple[int, ...]:
        """Return the available Credit count for each cycle from cycle 0."""
        return tuple(record.item for record in self.credits)

    @property
    def credit_cycles(self) -> tuple[int, ...]:
        """Return the cycle of each Credit-balance sample."""
        return tuple(record.cycle for record in self.credits)

    @property
    def credit_names(self) -> tuple[str, ...]:
        """Return the name attached to each Credit-balance sample."""
        return tuple(record.name for record in self.credits)

    def clear(self) -> None:
        """Drop all records so the Recorder can be reused."""
        self._inputs.clear()
        self._outputs.clear()
        self._outstanding.clear()
        self._credits.clear()


def _record_timeline_sample(
    timeline: list[Record],
    *,
    cycle: int,
    value: int,
    name: str,
    label: str,
) -> None:
    """Validate and append or overwrite one non-negative integer sample."""
    if not _is_non_negative_int(cycle):
        raise ValueError(f"{label} cycle must be a non-negative integer")
    if not _is_non_negative_int(value):
        raise ValueError(f"{label} value must be a non-negative integer")
    if cycle < len(timeline):
        timeline[cycle] = Record(cycle, value, name)
        return

    if timeline:
        last = timeline[-1]
        fill_value = last.item
        fill_name = last.name
    else:
        fill_value = 0
        fill_name = name
    while len(timeline) < cycle:
        timeline.append(Record(len(timeline), fill_value, fill_name))
    timeline.append(Record(cycle, value, name))


def _is_non_negative_int(value: object) -> bool:
    return (
        isinstance(value, int)
        and not isinstance(value, bool)
        and value >= 0
    )


# The brief spells this name as "Recoder"; both spellings are supported.
Recoder = Recorder

__all__ = ("Recoder", "Record", "Recorder")
