"""The Sender process."""

from __future__ import annotations

from collections.abc import Generator, Sequence
from typing import TYPE_CHECKING

import simpy

from .credit import CreditPool
from .entities import Packet, TimedPacket

if TYPE_CHECKING:
    from .simulation import SimulationRecorder


class Sender:
    """Send packets in order, subject to credits, pacing, and FIFO capacity."""

    def __init__(
        self,
        env: simpy.Environment,
        packets: Sequence[Packet],
        credits: CreditPool,
        sender_middle_fifo: simpy.Store,
        recorder: SimulationRecorder,
        *,
        precharge_credits: int | None = None,
    ) -> None:
        self._env = env
        self._packets = tuple(packets)
        self._credits = credits
        self._sender_middle_fifo = sender_middle_fifo
        self._recorder = recorder
        self._precharge_credits = precharge_credits

    def start(self) -> simpy.Process:
        """Start the single Sender process."""
        return self._env.process(self._send_all())

    def _send_all(self) -> Generator[simpy.Event, None, None]:
        last_index = len(self._packets) - 1
        for index, packet in enumerate(self._packets):
            reserved_credits = (
                packet.data_count
                if self._precharge_credits is None
                else self._precharge_credits
            )
            yield self._credits.acquire(reserved_credits)

            send_cycle = int(self._env.now)
            self._recorder.record_send(packet.packet_id, send_cycle)

            yield self._sender_middle_fifo.put(
                TimedPacket(packet=packet, send_cycle=send_cycle)
            )

            if index < last_index:
                yield self._env.timeout(1)
