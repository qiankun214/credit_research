"""Immutable configuration, records, and results for the refined model."""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
import json
from pathlib import Path

from .entities import (
    DataOutputRecord,
    OutputBandwidthReport,
    PacketSendRecord,
    PrechargeRefundRecord,
)


class RefundMode(str, Enum):
    """Where over-reserved (excess) credits are returned."""

    FIRST_DELAY = "first_delay"
    EXPANSION_EXIT = "expansion_exit"


@dataclass(frozen=True)
class RefinedSimulationConfig:
    """Inputs for the delay → expansion → delay model.

    ``first_delay_cycles`` delays each Packet independently. Expansion then
    serves one Data at a time; each Data occupies ``data_service_cycles``.
    ``second_delay_cycles`` independently delays every emitted Data before its
    final output. There is no extra service time after the second delay.

    Each FIFO capacity is either ``-1`` (unlimited) or a positive integer.
    All three default to unlimited to preserve the original refined-model
    behavior.
    """

    packet_sizes: tuple[int, ...]
    initial_credits: int
    first_delay_cycles: int
    second_delay_cycles: int
    data_service_cycles: int
    sender_precharge_credits: int | None = None
    precharge_refund_delay_cycles: int = 0
    refund_mode: RefundMode | str = RefundMode.FIRST_DELAY
    sender_first_delay_fifo_capacity: int = -1
    first_delay_expansion_fifo_capacity: int = -1
    expansion_second_delay_fifo_capacity: int = -1


@dataclass(frozen=True)
class DataUnit:
    """One Data emitted by Expansion and delayed by the second stage."""

    packet_id: int
    data_index: int


@dataclass(frozen=True)
class PacketFirstDelayArrivalRecord:
    """A Packet accepted by Expansion's input FIFO after the first delay."""

    packet_id: int
    arrival_cycle: int


@dataclass(frozen=True)
class DataArrivalRecord:
    """A Data that reached final output after the second delay."""

    packet_id: int
    data_index: int
    arrival_cycle: int


@dataclass(frozen=True)
class RefinedSimulationResult:
    """Immutable observable result of one refined-model run."""

    sends: tuple[PacketSendRecord, ...]
    first_delay_arrivals: tuple[PacketFirstDelayArrivalRecord, ...]
    data_outputs: tuple[DataOutputRecord, ...]
    data_arrivals: tuple[DataArrivalRecord, ...]
    initial_credits: int
    final_credits: int
    makespan: int
    credit_history: tuple[int, ...] = ()
    precharge_refunds: tuple[PrechargeRefundRecord, ...] = ()
    refund_mode: RefundMode = RefundMode.FIRST_DELAY

    @property
    def output_bandwidth(self) -> OutputBandwidthReport:
        """Return occupancy of the Expansion output channel."""
        return OutputBandwidthReport.from_data_outputs(self.data_outputs)

    def to_dict(self) -> dict[str, object]:
        """Return all recorded events as a fresh JSON-compatible mapping."""
        return {
            "initial_credits": self.initial_credits,
            "final_credits": self.final_credits,
            "makespan": self.makespan,
            "refund_mode": self.refund_mode.value,
            "credit_history": list(self.credit_history),
            "precharge_refunds": [
                {
                    "packet_id": record.packet_id,
                    "refund_cycle": record.refund_cycle,
                    "amount": record.amount,
                }
                for record in self.precharge_refunds
            ],
            "output_bandwidth": self.output_bandwidth.to_dict(),
            "sends": [
                {
                    "packet_id": record.packet_id,
                    "send_cycle": record.send_cycle,
                }
                for record in self.sends
            ],
            "first_delay_arrivals": [
                {
                    "packet_id": record.packet_id,
                    "arrival_cycle": record.arrival_cycle,
                }
                for record in self.first_delay_arrivals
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
            "data_arrivals": [
                {
                    "packet_id": record.packet_id,
                    "data_index": record.data_index,
                    "arrival_cycle": record.arrival_cycle,
                }
                for record in self.data_arrivals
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
        """Write the JSON output, creating missing parent directories."""
        destination = Path(path)
        destination.parent.mkdir(parents=True, exist_ok=True)
        destination.write_text(
            self.to_json(indent=indent) + "\n",
            encoding="utf-8",
            newline="\n",
        )
        return destination


__all__ = (
    "DataArrivalRecord",
    "DataUnit",
    "PacketFirstDelayArrivalRecord",
    "RefinedSimulationConfig",
    "RefinedSimulationResult",
    "RefundMode",
)
