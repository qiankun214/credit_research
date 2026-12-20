"""CreditPool wrapper based on the existing credit_sim implementation."""

from __future__ import annotations

import simpy

from credit_sim.credit import CreditPool as _CreditSimCreditPool

from ._component import _validate_name
from .entities import Credit
from .recorder import Recorder


class CreditPool(_CreditSimCreditPool):
    """credit_sim's CreditPool plus Credit I/O and balance recording.

    Balance, blocking acquire, immediate release, capacity, and
    ``credit_history`` keep the semantics of ``credit_sim.credit.CreditPool``.
    A successfully granted acquire is recorded as an output (Credits leaving
    the pool); a successful release is recorded as an input (Credits entering
    the pool). The record's item is ``Credit(amount=...)``. After every
    balance-changing callback, the resulting available count is submitted to
    the Recorder for that cycle; reading the timeline also fills unchanged
    cycles up to the environment's current cycle.
    """

    def __init__(
        self,
        env: simpy.Environment,
        initial_credits: int,
        *,
        name: str,
        recorder: Recorder | None = None,
    ) -> None:
        name = _validate_name(name)
        super().__init__(env, initial_credits)
        self.name = name
        self.recorder = recorder if recorder is not None else Recorder(name)
        self.recoder = self.recorder
        self.recorder.bind_clock(lambda: int(self._env.now))
        self.recorder.record_credit(
            int(self._env.now), self.available, name=self.name
        )

    def acquire(self, amount: int) -> simpy.Event:
        """Request Credits and record the granted amount when the event fires."""
        event = super().acquire(amount)

        def _record(_event: simpy.Event) -> None:
            self.recorder.record_output(
                int(self._env.now), Credit(amount=amount), name=self.name
            )
            self.recorder.record_credit(
                int(self._env.now), self.available, name=self.name
            )

        event.callbacks.append(_record)
        return event

    def release(self, amount: int = 1) -> simpy.Event:
        """Return Credits and record the amount when the event fires."""
        event = super().release(amount)

        def _record(_event: simpy.Event) -> None:
            self.recorder.record_input(
                int(self._env.now), Credit(amount=amount), name=self.name
            )
            self.recorder.record_credit(
                int(self._env.now), self.available, name=self.name
            )

        event.callbacks.append(_record)
        return event


__all__ = ("CreditPool",)
