"""Event recorder for the dual-middle round-robin scheduling model."""

from __future__ import annotations

from .entities import DataOutputRecord
from .scheduler_entities import (
    MiddleDeliveryRecord,
    ProcessMark,
    RoutedPacketSendRecord,
    SchedulerGrantRecord,
    SchedulerSimulationResult,
)


class SchedulerSimulationRecorder:
    """Collect the scheduled model's observable events in occurrence order."""

    def __init__(self) -> None:
        self._sends: list[RoutedPacketSendRecord] = []
        self._middle_deliveries: list[MiddleDeliveryRecord] = []
        self._scheduler_grants: list[SchedulerGrantRecord] = []
        self._data_outputs: list[DataOutputRecord] = []

    def record_send(
        self, packet_id: int, process_mark: ProcessMark, cycle: int
    ) -> None:
        """Record a marked Packet whose Credit acquisition succeeded."""
        self._sends.append(
            RoutedPacketSendRecord(
                packet_id=packet_id,
                process_mark=process_mark,
                send_cycle=cycle,
            )
        )

    def record_middle_delivery(
        self, packet_id: int, process_mark: ProcessMark, cycle: int
    ) -> None:
        """Record a Packet accepted by the scheduler's matching input FIFO."""
        self._middle_deliveries.append(
            MiddleDeliveryRecord(
                packet_id=packet_id,
                process_mark=process_mark,
                delivery_cycle=cycle,
            )
        )

    def record_scheduler_grant(
        self, packet_id: int, process_mark: ProcessMark, cycle: int
    ) -> None:
        """Record a Packet successfully granted to the output stage."""
        self._scheduler_grants.append(
            SchedulerGrantRecord(
                packet_id=packet_id,
                process_mark=process_mark,
                grant_cycle=cycle,
            )
        )

    def record_data_output(
        self,
        packet_id: int,
        data_index: int,
        start_cycle: int,
        end_cycle: int,
    ) -> None:
        """Record one Data's occupied interval on the output channel."""
        self._data_outputs.append(
            DataOutputRecord(
                packet_id=packet_id,
                data_index=data_index,
                start_cycle=start_cycle,
                end_cycle=end_cycle,
            )
        )

    def build_result(
        self,
        *,
        initial_credits: int,
        final_credits: int,
        makespan: int,
        rr_start_mark: ProcessMark,
        credit_history: tuple[int, ...] = (),
    ) -> SchedulerSimulationResult:
        """Return an immutable snapshot of all recorded events."""
        return SchedulerSimulationResult(
            sends=tuple(self._sends),
            middle_deliveries=tuple(self._middle_deliveries),
            scheduler_grants=tuple(self._scheduler_grants),
            data_outputs=tuple(self._data_outputs),
            initial_credits=initial_credits,
            final_credits=final_credits,
            makespan=makespan,
            rr_start_mark=rr_start_mark,
            credit_history=credit_history,
        )


__all__ = ("SchedulerSimulationRecorder",)
