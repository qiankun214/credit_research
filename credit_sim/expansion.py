"""Serial Packet-to-Data Expansion stage for the refined Credit model."""

from __future__ import annotations

from collections.abc import Generator
from typing import TYPE_CHECKING

import simpy

from .credit import CreditPool
from .refined_entities import DataUnit

if TYPE_CHECKING:
    from .refined_recorder import RefinedSimulationRecorder


class ExpansionLayer:
    """Split Packets into Data, serving one Data at a time.

    A Data occupies the expansion output for ``service_cycles``. This stage
    never returns the genuine one-Credit-per-Data reservation; it can only
    return a Packet's excess Credits when configured to do so at its exit.
    """

    def __init__(
        self,
        env: simpy.Environment,
        service_cycles: int,
        expansion_input_fifo: simpy.Store,
        second_delay_input_fifo: simpy.Store,
        recorder: RefinedSimulationRecorder,
        *,
        credits: CreditPool | None = None,
        precharge_credits: int | None = None,
        refund_at_expansion_exit: bool = False,
    ) -> None:
        if (
            refund_at_expansion_exit
            and precharge_credits is not None
            and credits is None
        ):
            raise ValueError(
                "ExpansionLayer requires credits for expansion-exit refunds"
            )
        self._env = env
        self._service_cycles = service_cycles
        self._expansion_input_fifo = expansion_input_fifo
        self._second_delay_input_fifo = second_delay_input_fifo
        self._recorder = recorder
        self._credits = credits
        self._precharge_credits = precharge_credits
        self._refund_at_expansion_exit = refund_at_expansion_exit

    def start(self) -> simpy.Process:
        """Start the single Expansion server."""
        return self._env.process(self._expand())

    def _expand(self) -> Generator[simpy.Event, None, None]:
        while True:
            packet = yield self._expansion_input_fifo.get()
            last_index = packet.data_count - 1

            for data_index in range(packet.data_count):
                start_cycle = int(self._env.now)
                yield self._env.timeout(self._service_cycles)

                yield self._second_delay_input_fifo.put(
                    DataUnit(packet_id=packet.packet_id, data_index=data_index)
                )
                # The Data leaves the Expansion output only when the downstream
                # FIFO accepts it. If that FIFO is full, the occupied interval
                # includes the blocked wait.
                end_cycle = int(self._env.now)
                self._recorder.record_data_output(
                    packet.packet_id,
                    data_index,
                    start_cycle,
                    end_cycle,
                )

                if (
                    self._refund_at_expansion_exit
                    and self._precharge_credits is not None
                    and data_index == last_index
                ):
                    excess = self._precharge_credits - packet.data_count
                    if excess > 0:
                        if self._credits is None:
                            raise RuntimeError(
                                "expansion-exit refund requires a CreditPool"
                            )
                        yield self._credits.release(excess)
                        self._recorder.record_precharge_refund(
                            packet_id=packet.packet_id,
                            refund_cycle=int(self._env.now),
                            amount=excess,
                        )


__all__ = ("ExpansionLayer",)
