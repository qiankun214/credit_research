"""CreditReturn: release carried Credits without consuming time."""

from __future__ import annotations

from collections.abc import Callable, Generator
from typing import Any

import simpy

from ._component import _Component
from .credit_pool import CreditPool
from .entities import carried_credits
from .recorder import Recorder


class CreditReturn(_Component):
    """Release the amount carried by each received structure.

    Every structure carrying a non-negative integer ``credits`` value is
    accepted: ``Credit`` uses its ``amount``, ``Data`` its ``credits`` field,
    and ``Packet`` the recursive sum of its children. ``amount_getter`` may
    override the amount lookup. The received structure is recorded as input,
    its carried Credits are released immediately to the CreditPool (no
    timeout), and the structure is forwarded unchanged and recorded as output.
    With the default unlimited queues and available pool capacity, input and
    output happen in the same cycle.
    """

    def __init__(
        self,
        env: simpy.Environment,
        credits: CreditPool,
        *,
        name: str,
        amount_getter: Callable[[Any], int] | None = None,
        recorder: Recorder | None = None,
        input_queue: simpy.Store | None = None,
        output_queue: simpy.Store | None = None,
    ) -> None:
        super().__init__(
            env,
            name=name,
            recorder=recorder,
            input_queue=input_queue,
            output_queue=output_queue,
        )
        self._credits = credits
        self._amount_getter = (
            amount_getter if amount_getter is not None else carried_credits
        )

    def start(self) -> simpy.Process:
        """Start the single CreditReturn process."""
        self._mark_started()
        return self.env.process(self._return_all())

    def _return_all(self) -> Generator[simpy.Event, None, None]:
        while True:
            item = yield self.input_queue.get()
            self.recorder.record_input(
                int(self.env.now), item, name=self.name
            )

            amount = self._amount_getter(item)
            if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
                raise ValueError(
                    "CreditReturn amount must be a non-negative integer"
                )
            if amount:
                yield self._credits.release(amount)

            # No timeout: forwarding itself does not consume a cycle.
            yield self.output_queue.put(item)
            self.recorder.record_output(
                int(self.env.now), item, name=self.name
            )


__all__ = ("CreditReturn",)
