"""MiddleLayer delay forwarding with a parallel Credit refund path."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

import simpy

from .credit import CreditPool
from .entities import TimedPacket

if TYPE_CHECKING:
    from .simulation import SimulationRecorder


class MiddleLayer:
    """Fork each dequeued packet into independent delay and refund paths."""

    def __init__(
        self,
        env: simpy.Environment,
        delay_cycles: int,
        sender_middle_fifo: simpy.Store,
        middle_output_fifo: simpy.Store,
        recorder: SimulationRecorder,
        *,
        credits: CreditPool | None = None,
        precharge_credits: int | None = None,
        precharge_refund_delay_cycles: int = 0,
    ) -> None:
        if precharge_credits is not None and credits is None:
            raise ValueError("MiddleLayer requires credits when precharge is enabled")
        self._env = env
        self._delay_cycles = delay_cycles
        self._sender_middle_fifo = sender_middle_fifo
        self._middle_output_fifo = middle_output_fifo
        self._recorder = recorder
        self._credits = credits
        self._precharge_credits = precharge_credits
        self._precharge_refund_delay_cycles = precharge_refund_delay_cycles
        # 已完成链路延迟、等待获得唯一转发名额的 Packet。它与返还通路、
        # 与输出 FIFO 的背压都相互独立。
        self._delay_completions: simpy.Store = simpy.Store(env)

    def start(self) -> simpy.Process:
        """Start the FIFO receiver and the single forwarding process."""
        self._env.process(self._forward())
        return self._env.process(self._receive())

    def _receive(self) -> Generator[simpy.Event, None, None]:
        """Continuously dequeue requests and start both paths independently."""
        while True:
            timed_packet = yield self._sender_middle_fifo.get()
            self._env.process(self._delay_packet(timed_packet))

            if self._precharge_credits is not None:
                packet = timed_packet.packet
                excess_credits = self._precharge_credits - packet.data_count
                if excess_credits > 0:
                    refund_target = (
                        timed_packet.send_cycle
                        + self._precharge_refund_delay_cycles
                    )
                    self._env.process(
                        self._refund_excess(
                            packet.packet_id,
                            excess_credits,
                            refund_target,
                        )
                    )

    def _delay_packet(
        self, timed_packet: TimedPacket
    ) -> Generator[simpy.Event, None, None]:
        """Wait for this packet's link delay without blocking later inputs."""
        earliest_cycle = timed_packet.send_cycle + self._delay_cycles
        now = int(self._env.now)
        if now < earliest_cycle:
            yield self._env.timeout(earliest_cycle - now)
        yield self._delay_completions.put(timed_packet.packet)

    def _forward(self) -> Generator[simpy.Event, None, None]:
        """Move delay-completed packets to the output, at most one per cycle."""
        next_middle_send_cycle = 0

        while True:
            packet = yield self._delay_completions.get()
            now = int(self._env.now)
            if now < next_middle_send_cycle:
                yield self._env.timeout(next_middle_send_cycle - now)

            yield self._middle_output_fifo.put(packet)

            t_out = int(self._env.now)
            self._recorder.record_arrival(packet.packet_id, t_out)
            next_middle_send_cycle = t_out + 1

    def _refund_excess(
        self, packet_id: int, excess_credits: int, target_cycle: int
    ) -> Generator[simpy.Event, None, None]:
        """Release excess on an independent timer, unaffected by forwarding."""
        now = int(self._env.now)
        if now < target_cycle:
            yield self._env.timeout(target_cycle - now)
        yield from self._release_excess(packet_id, excess_credits)

    def _release_excess(
        self, packet_id: int, excess_credits: int
    ) -> Generator[simpy.Event, None, None]:
        """Return all over-reserved credits for a packet in one operation."""
        if self._credits is None:
            raise RuntimeError("precharge refund requires a CreditPool")
        yield self._credits.release(excess_credits)
        self._recorder.record_precharge_refund(
            packet_id=packet_id,
            refund_cycle=int(self._env.now),
            amount=excess_credits,
        )
