"""Sender: emit configured structures one per cycle when Credits suffice."""

from __future__ import annotations

from collections.abc import Callable, Generator, Sequence
from typing import Any

import simpy

from ._component import _Component
from .credit_pool import CreditPool
from .entities import Data, Packet, carried_credits
from .recorder import Recorder


def _normalize_items(
    items: Sequence[Packet | Data],
) -> tuple[Packet | Data, ...]:
    """Return an immutable stimulus sequence, rejecting text and scalars."""
    if isinstance(items, (str, bytes)):
        raise TypeError("items must be a sequence of Packet or Data")
    try:
        return tuple(items)
    except TypeError as error:
        raise TypeError(
            "items must be a sequence of Packet or Data"
        ) from error


class Sender(_Component):
    """Emit the configured input list in order, at most one item per cycle.

    Before emitting an item, Sender acquires the item's ``credits`` from the
    shared :class:`CreditPool`; an item with zero Credits is emitted without
    requesting any. The item may be a Packet or a Data. The input record is
    taken when the item becomes the head of the list (which may be earlier than
    its output while Sender waits for Credits or output-queue space).

    Topology builders may create a Sender with ``items=None`` and supply the
    stimulus later through :meth:`set_items` (``Dataflow`` does this). An
    unconfigured Sender cannot start.
    """

    def __init__(
        self,
        env: simpy.Environment,
        items: Sequence[Packet | Data] | None = None,
        credits: CreditPool | None = None,
        *,
        name: str,
        credit_cost: Callable[[Any], int] | None = None,
        recorder: Recorder | None = None,
        output_queue: simpy.Store | None = None,
    ) -> None:
        if credits is None:
            raise TypeError("Sender requires a CreditPool via credits")
        super().__init__(
            env,
            name=name,
            recorder=recorder,
            has_input=False,
            output_queue=output_queue,
        )
        self._items: tuple[Packet | Data, ...] = ()
        self._items_configured = False
        self._credits = credits
        self._credit_cost = (
            credit_cost if credit_cost is not None else carried_credits
        )
        if items is not None:
            self.set_items(items)

    @property
    def items(self) -> tuple[Packet | Data, ...]:
        """Return the configured input list (empty before configuration)."""
        return self._items

    def set_items(self, items: Sequence[Packet | Data]) -> None:
        """Configure or replace the stimulus before this Sender starts."""
        if self.started:
            raise RuntimeError("Sender has already been started")
        self._items = _normalize_items(items)
        self._items_configured = True

    def start(self) -> simpy.Process:
        """Start the single Sender process."""
        if not self._items_configured:
            raise RuntimeError("Sender has no input sequence configured")
        self._mark_started()
        return self.env.process(self._send_all())

    def _send_all(self) -> Generator[simpy.Event, None, None]:
        last_index = len(self._items) - 1
        for index, item in enumerate(self._items):
            self.recorder.record_input(
                int(self.env.now), item, name=self.name
            )
            cost = self._credit_cost(item)
            if isinstance(cost, bool) or not isinstance(cost, int) or cost < 0:
                raise ValueError(
                    "Sender credit cost must be a non-negative integer"
                )
            if cost:
                yield self._credits.acquire(cost)
            yield self.output_queue.put(item)
            self.recorder.record_output(
                int(self.env.now), item, name=self.name
            )
            if index < last_index:
                yield self.env.timeout(1)


__all__ = ("Sender",)
