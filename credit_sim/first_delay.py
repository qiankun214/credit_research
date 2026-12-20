"""First fixed-delay stage with an optional parallel excess-Credit refund."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

import simpy

from .credit import CreditPool
from .entities import TimedPacket

if TYPE_CHECKING:
    from .refined_recorder import RefinedSimulationRecorder


class FirstDelayLayer:
    """Delay every accepted Packet independently by a fixed cycle count.

    The optional parallel refund path is the first-delay refund mode. It
    targets ``send_cycle + precharge_refund_delay_cycles`` and is independent
    of the Packet-delay path.
    """

    def __init__(
        self,
        env: simpy.Environment,
        delay_cycles: int,
        sender_middle_fifo: simpy.Store,
        expansion_input_fifo: simpy.Store,
        recorder: RefinedSimulationRecorder,
        *,
        credits: CreditPool | None = None,
        precharge_credits: int | None = None,
        precharge_refund_delay_cycles: int = 0,
    ) -> None:
        if precharge_credits is not None and credits is None:
            raise ValueError("FirstDelayLayer requires credits when precharge is enabled")
        self._env = env
        self._delay_cycles = delay_cycles
        self._sender_middle_fifo = sender_middle_fifo
        self._expansion_input_fifo = expansion_input_fifo
        self._recorder = recorder
        self._credits = credits
        self._precharge_credits = precharge_credits
        self._precharge_refund_delay_cycles = precharge_refund_delay_cycles

    def start(self) -> simpy.Process:
        """Start continuously receiving TimedPacket entries."""
        return self._env.process(self._receive())

    def _receive(self) -> Generator[simpy.Event, None, None]:
        while True:
            timed_packet = yield self._sender_middle_fifo.get()
            self._env.process(self._delay_packet(timed_packet))

            if self._precharge_credits is not None:
                excess = self._precharge_credits - timed_packet.packet.data_count
                if excess > 0:
                    target = (
                        timed_packet.send_cycle
                        + self._precharge_refund_delay_cycles
                    )
                    self._env.process(
                        self._refund_excess(
                            timed_packet.packet.packet_id,
                            excess,
                            target,
                        )
                    )

    def _delay_packet(
        self, timed_packet: TimedPacket
    ) -> Generator[simpy.Event, None, None]:
        earliest_cycle = timed_packet.send_cycle + self._delay_cycles
        now = int(self._env.now)
        if now < earliest_cycle:
            yield self._env.timeout(earliest_cycle - now)

        yield self._expansion_input_fifo.put(timed_packet.packet)
        self._recorder.record_first_delay_arrival(
            packet_id=timed_packet.packet.packet_id,
            cycle=int(self._env.now),
        )

    def _refund_excess(
        self, packet_id: int, amount: int, target_cycle: int
    ) -> Generator[simpy.Event, None, None]:
        now = int(self._env.now)
        if now < target_cycle:
            yield self._env.timeout(target_cycle - now)
        if self._credits is None:
            raise RuntimeError("first-delay refund requires a CreditPool")
        yield self._credits.release(amount)
        self._recorder.record_precharge_refund(
            packet_id=packet_id,
            refund_cycle=int(self._env.now),
            amount=amount,
        )


__all__ = ("FirstDelayLayer",)
