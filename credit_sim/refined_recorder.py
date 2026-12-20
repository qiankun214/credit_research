"""Event recorder for the refined delay → expansion → delay model."""

from __future__ import annotations

from .entities import (
    DataOutputRecord,
    PacketSendRecord,
    PrechargeRefundRecord,
)
from .refined_entities import (
    DataArrivalRecord,
    PacketFirstDelayArrivalRecord,
    RefinedSimulationResult,
    RefundMode,
)


class RefinedSimulationRecorder:
    """Collect the refined model's observable events in occurrence order."""

    def __init__(self) -> None:
        self._sends: list[PacketSendRecord] = []
        self._first_delay_arrivals: list[PacketFirstDelayArrivalRecord] = []
        self._data_outputs: list[DataOutputRecord] = []
        self._data_arrivals: list[DataArrivalRecord] = []
        self._precharge_refunds: list[PrechargeRefundRecord] = []

    def record_send(self, packet_id: int, cycle: int) -> None:
        """Record a Packet whose Credit reservation succeeded."""
        self._sends.append(PacketSendRecord(packet_id=packet_id, send_cycle=cycle))

    def record_first_delay_arrival(self, packet_id: int, cycle: int) -> None:
        """Record a Packet accepted by Expansion after the first delay."""
        self._first_delay_arrivals.append(
            PacketFirstDelayArrivalRecord(packet_id=packet_id, arrival_cycle=cycle)
        )

    def record_data_output(
        self,
        packet_id: int,
        data_index: int,
        start_cycle: int,
        end_cycle: int,
    ) -> None:
        """Record one Data's occupied interval on Expansion's output."""
        self._data_outputs.append(
            DataOutputRecord(
                packet_id=packet_id,
                data_index=data_index,
                start_cycle=start_cycle,
                end_cycle=end_cycle,
            )
        )

    def record_data_arrival(
        self, packet_id: int, data_index: int, cycle: int
    ) -> None:
        """Record a Data reaching final output after the second delay."""
        self._data_arrivals.append(
            DataArrivalRecord(
                packet_id=packet_id,
                data_index=data_index,
                arrival_cycle=cycle,
            )
        )

    def record_precharge_refund(
        self, packet_id: int, refund_cycle: int, amount: int
    ) -> None:
        """Record one operation returning a Packet's excess Credits."""
        self._precharge_refunds.append(
            PrechargeRefundRecord(
                packet_id=packet_id,
                refund_cycle=refund_cycle,
                amount=amount,
            )
        )

    def build_result(
        self,
        *,
        initial_credits: int,
        final_credits: int,
        makespan: int,
        credit_history: tuple[int, ...] = (),
        refund_mode: RefundMode = RefundMode.FIRST_DELAY,
    ) -> RefinedSimulationResult:
        """Return an immutable snapshot of all recorded events."""
        return RefinedSimulationResult(
            sends=tuple(self._sends),
            first_delay_arrivals=tuple(self._first_delay_arrivals),
            data_outputs=tuple(self._data_outputs),
            data_arrivals=tuple(self._data_arrivals),
            initial_credits=initial_credits,
            final_credits=final_credits,
            makespan=makespan,
            credit_history=credit_history,
            precharge_refunds=tuple(self._precharge_refunds),
            refund_mode=refund_mode,
        )


__all__ = ("RefinedSimulationRecorder",)
