"""Delayer: paced input, fixed delay forwarding, optional Credit return."""

from __future__ import annotations

from collections.abc import Callable, Generator
from typing import Any

import simpy

from ._component import _Component
from .credit_pool import CreditPool
from .entities import carried_credits
from .recorder import Recorder


def _default_input_interval(item: Any) -> int:
    return getattr(item, "cycles", 1)


class Delayer(_Component):
    """Delay each accepted structure by ``delay_cycles`` before forwarding.

    Input acceptance is serialized: after accepting an item at cycle ``t``,
    the next item may enter at ``t + item.cycles`` (items without a ``cycles``
    attribute default to 1; ``interval_getter`` can override the lookup).
    Forwarding allows at most one item per cycle and keeps acceptance order.

    Passing a CreditPool enables an independent Credit-return path. For every
    accepted item, a separate process waits ``refund_delay_cycles`` from the
    acceptance cycle and releases the carried credit amount (``refund_amount``
    may override this per item). The refund path is not blocked by the delay
    of the data, by forwarding, or by output backpressure, mirroring
    credit_sim's MiddleLayer refund path. Any structure type is forwarded
    unchanged.

    ``outstanding_limit`` optionally caps how many accepted items have not yet
    been written to ``output_queue``. At the cap, ``_receive`` waits for a slot
    before taking the next item; a slot is released only after forwarding
    succeeds. Items waiting in ``input_queue`` are not outstanding. The refund
    path remains independent of this limit.

    The recorder also receives an outstanding value for every cycle. It changes
    when an item is accepted or written downstream; unchanged cycles are filled
    with the latest value, including the tail up to the environment's current
    cycle. The initial value is 0.
    """

    def __init__(
        self,
        env: simpy.Environment,
        delay_cycles: int,
        *,
        name: str,
        credits: CreditPool | None = None,
        outstanding_limit: int | None = None,
        refund_delay_cycles: int = 0,
        refund_amount: int | Callable[[Any], int] | None = None,
        interval_getter: Callable[[Any], int] | None = None,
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
        if not _is_non_negative_int(delay_cycles):
            raise ValueError("delay_cycles must be a non-negative integer")
        if not _is_non_negative_int(refund_delay_cycles):
            raise ValueError(
                "refund_delay_cycles must be a non-negative integer"
            )
        if credits is None and (
            refund_delay_cycles != 0 or refund_amount is not None
        ):
            raise ValueError("refund settings require a CreditPool")
        if refund_amount is not None and not callable(refund_amount):
            if not _is_non_negative_int(refund_amount):
                raise ValueError(
                    "refund_amount must be a non-negative integer or a callable"
                )
        if outstanding_limit is not None and not _is_positive_int(
            outstanding_limit
        ):
            raise ValueError(
                "outstanding_limit must be a positive integer or None"
            )

        self._delay_cycles = delay_cycles
        self._credits = credits
        self._outstanding_limit = outstanding_limit
        self._outstanding = 0
        self._outstanding_slots: simpy.Container | None = (
            simpy.Container(
                env,
                capacity=outstanding_limit,
                init=outstanding_limit,
            )
            if outstanding_limit is not None
            else None
        )
        self._refund_delay_cycles = refund_delay_cycles
        self._refund_amount = refund_amount
        self._interval_getter = (
            interval_getter
            if interval_getter is not None
            else _default_input_interval
        )
        # Delay-completed items wait here for the single forwarding slot.
        self._delay_completions: simpy.Store = simpy.Store(env)
        self.recorder.record_outstanding(
            int(self.env.now), 0, name=self.name
        )

    @property
    def outstanding(self) -> int:
        """Return the number of accepted items not yet written downstream."""
        return self._outstanding

    @property
    def outstanding_limit(self) -> int | None:
        """Return the configured outstanding cap, or None when unlimited."""
        return self._outstanding_limit

    def start(self) -> simpy.Process:
        """Start forwarding and receiving; return the receive process."""
        self._mark_started()
        self._forward_process = self.env.process(self._forward())
        self._receive_process = self.env.process(self._receive())
        return self._receive_process

    def _receive(self) -> Generator[simpy.Event, None, None]:
        next_input_cycle = 0
        while True:
            now = int(self.env.now)
            if now < next_input_cycle:
                yield self.env.timeout(next_input_cycle - now)

            if self._outstanding_slots is not None:
                yield self._outstanding_slots.get(1)

            item = yield self.input_queue.get()
            now = int(self.env.now)
            self.recorder.record_input(now, item, name=self.name)

            interval = self._interval_getter(item)
            if not _is_positive_int(interval):
                raise ValueError(
                    "Delayer input interval must be a positive integer"
                )
            next_input_cycle = now + interval

            self._outstanding += 1
            self.recorder.record_outstanding(
                now, self._outstanding, name=self.name
            )
            self.env.process(self._delay_item(item))
            if self._credits is not None:
                self.env.process(self._refund_item(item))

    def _delay_item(self, item: Any) -> Generator[simpy.Event, None, None]:
        """Start this item's fixed delay as soon as it is accepted."""
        if self._delay_cycles:
            yield self.env.timeout(self._delay_cycles)
        yield self._delay_completions.put(item)

    def _forward(self) -> Generator[simpy.Event, None, None]:
        """Move delay-completed items to the output, at most one per cycle."""
        next_output_cycle = 0
        while True:
            item = yield self._delay_completions.get()
            now = int(self.env.now)
            if now < next_output_cycle:
                yield self.env.timeout(next_output_cycle - now)

            yield self.output_queue.put(item)
            output_cycle = int(self.env.now)
            self.recorder.record_output(output_cycle, item, name=self.name)
            next_output_cycle = output_cycle + 1
            self._outstanding -= 1
            self.recorder.record_outstanding(
                output_cycle, self._outstanding, name=self.name
            )
            if self._outstanding_slots is not None:
                yield self._outstanding_slots.put(1)

    def _refund_item(self, item: Any) -> Generator[simpy.Event, None, None]:
        """Return Credits on an independent path, unaffected by forwarding."""
        if self._refund_delay_cycles:
            yield self.env.timeout(self._refund_delay_cycles)

        if self._refund_amount is None:
            amount = carried_credits(item)
        elif callable(self._refund_amount):
            amount = self._refund_amount(item)
        else:
            amount = self._refund_amount
        if isinstance(amount, bool) or not isinstance(amount, int) or amount < 0:
            raise ValueError(
                "Delayer refund amount must be a non-negative integer"
            )
        if amount:
            if self._credits is None:
                raise RuntimeError("credit refund requires a CreditPool")
            yield self._credits.release(amount)


def _is_positive_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 1


def _is_non_negative_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool) and value >= 0


__all__ = ("Delayer",)
