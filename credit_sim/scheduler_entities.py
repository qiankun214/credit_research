"""Immutable inputs, records, and results for the scheduled dual-middle model."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
from pathlib import Path

from .entities import DataOutputRecord, OutputBandwidthReport, Packet


class ProcessMark(str, Enum):
    """The middle stage a marked Packet must traverse."""

    MIDDLE_A = "middle_a"
    MIDDLE_B = "middle_b"

    def other(self) -> "ProcessMark":
        """Return the other middle stage's mark."""
        if self is ProcessMark.MIDDLE_A:
            return ProcessMark.MIDDLE_B
        return ProcessMark.MIDDLE_A

    @classmethod
    def parse(cls, value: "ProcessMark | str") -> "ProcessMark":
        """Normalize an enum member or its string value."""
        if isinstance(value, cls):
            return value
        if isinstance(value, str):
            try:
                return cls(value)
            except ValueError:
                pass
        raise ValueError("process mark must be middle_a or middle_b")


@dataclass(frozen=True)
class MarkedPacket(Packet):
    """A Packet with the process mark that selects its middle stage."""

    process_mark: ProcessMark

    def __post_init__(self) -> None:
        object.__setattr__(
            self,
            "process_mark",
            ProcessMark.parse(self.process_mark),
        )


@dataclass(frozen=True)
class SchedulerSimulationConfig:
    """Inputs for the dual-middle round-robin scheduling model.

    Packets are sent in list order. The process mark on each Packet selects
    either the fixed-delay middle A or middle B. Both stages feed independent
    FIFOs of the scheduler, which grants at most one Packet per cycle.

    Every FIFO capacity is either ``-1`` (unlimited) or a positive integer.
    """

    packet_sizes: tuple[int, ...]
    process_marks: tuple[ProcessMark | str, ...]
    initial_credits: int
    middle_a_delay_cycles: int
    middle_b_delay_cycles: int
    data_service_cycles: int
    rr_start_mark: ProcessMark | str = ProcessMark.MIDDLE_A
    sender_middle_a_fifo_capacity: int = -1
    sender_middle_b_fifo_capacity: int = -1
    middle_a_scheduler_fifo_capacity: int = -1
    middle_b_scheduler_fifo_capacity: int = -1
    scheduler_output_fifo_capacity: int = -1


@dataclass(frozen=True)
class RoutedPacketSendRecord:
    """A marked Packet whose Credits were acquired and was sent."""

    packet_id: int
    process_mark: ProcessMark
    send_cycle: int


@dataclass(frozen=True)
class MiddleDeliveryRecord:
    """A Packet accepted by the scheduling FIFO after its selected delay."""

    packet_id: int
    process_mark: ProcessMark
    delivery_cycle: int


@dataclass(frozen=True)
class SchedulerGrantRecord:
    """One Packet successfully granted to the output stage by the scheduler."""

    packet_id: int
    process_mark: ProcessMark
    grant_cycle: int


@dataclass(frozen=True)
class SchedulerSimulationResult:
    """Immutable observable result of one scheduled-model run."""

    sends: tuple[RoutedPacketSendRecord, ...]
    middle_deliveries: tuple[MiddleDeliveryRecord, ...]
    scheduler_grants: tuple[SchedulerGrantRecord, ...]
    data_outputs: tuple[DataOutputRecord, ...]
    initial_credits: int
    final_credits: int
    makespan: int
    rr_start_mark: ProcessMark = ProcessMark.MIDDLE_A
    credit_history: tuple[int, ...] = ()

    @property
    def output_bandwidth(self) -> OutputBandwidthReport:
        """Return output-channel occupancy from all recorded Data intervals."""
        return OutputBandwidthReport.from_data_outputs(self.data_outputs)

    def to_dict(self) -> dict[str, object]:
        """Return all recorded events as a fresh JSON-compatible mapping."""
        return {
            "initial_credits": self.initial_credits,
            "final_credits": self.final_credits,
            "makespan": self.makespan,
            "rr_start_mark": self.rr_start_mark.value,
            "credit_history": list(self.credit_history),
            "output_bandwidth": self.output_bandwidth.to_dict(),
            "sends": [
                {
                    "packet_id": record.packet_id,
                    "process_mark": record.process_mark.value,
                    "send_cycle": record.send_cycle,
                }
                for record in self.sends
            ],
            "middle_deliveries": [
                {
                    "packet_id": record.packet_id,
                    "process_mark": record.process_mark.value,
                    "delivery_cycle": record.delivery_cycle,
                }
                for record in self.middle_deliveries
            ],
            "scheduler_grants": [
                {
                    "packet_id": record.packet_id,
                    "process_mark": record.process_mark.value,
                    "grant_cycle": record.grant_cycle,
                }
                for record in self.scheduler_grants
            ],
            "data_outputs": [
                {
                    "packet_id": record.packet_id,
                    "data_index": record.data_index,
                    "start_cycle": record.start_cycle,
                    "end_cycle": record.end_cycle,
                }
                for record in self.data_outputs
            ],
        }

    def to_json(self, *, indent: int | None = 2) -> str:
        """Serialize the recorded result to UTF-8 JSON text."""
        return json.dumps(
            self.to_dict(),
            ensure_ascii=False,
            indent=indent,
            allow_nan=False,
        )

    def save_json(self, path: str | Path, *, indent: int | None = 2) -> Path:
        """Write the JSON output to a file, creating missing parent directories."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            self.to_json(indent=indent) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return destination


__all__ = (
    "MarkedPacket",
    "MiddleDeliveryRecord",
    "ProcessMark",
    "RoutedPacketSendRecord",
    "SchedulerGrantRecord",
    "SchedulerSimulationConfig",
    "SchedulerSimulationResult",
)
