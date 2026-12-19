"""The shared Credit pool."""

from __future__ import annotations

import simpy


class CreditPool:
    """A SimPy container holding credits and their end-of-cycle history."""

    def __init__(self, env: simpy.Environment, initial_credits: int) -> None:
        self._env = env
        self._container = simpy.Container(
            env,
            capacity=initial_credits,
            init=initial_credits,
        )
        # 第 i 项始终表示 cycle i 结束时的可用 Credit。第一次访问时会把
        # 上一个余额延续到当前 cycle，并补齐中间没有 Credit 变化的周期。
        self._credit_history = [initial_credits]

    @property
    def available(self) -> int:
        """Return the current number of available credits."""
        return int(self._container.level)

    @property
    def credit_history(self) -> tuple[int, ...]:
        """Return end-of-cycle balances from cycle 0 through the current cycle."""
        current_cycle = int(self._env.now)
        if len(self._credit_history) <= current_cycle:
            self._credit_history.extend(
                [self._credit_history[-1]]
                * (current_cycle + 1 - len(self._credit_history))
            )
        return tuple(self._credit_history)

    def _record_balance(self, _event: simpy.Event) -> None:
        """Capture the post-operation balance without advancing simulation time."""
        cycle = int(self._env.now)
        if len(self._credit_history) <= cycle:
            self._credit_history.extend(
                [self._credit_history[-1]]
                * (cycle + 1 - len(self._credit_history))
            )
        self._credit_history[cycle] = self.available

    def acquire(self, amount: int) -> simpy.Event:
        """Request credits, waiting if the balance is insufficient."""
        event = self._container.get(amount)
        event.callbacks.append(self._record_balance)
        return event

    def release(self, amount: int = 1) -> simpy.Event:
        """Return credits to the pool."""
        event = self._container.put(amount)
        event.callbacks.append(self._record_balance)
        return event
