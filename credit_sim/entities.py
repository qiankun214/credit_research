"""Immutable inputs and observable results of the Credit simulation."""

from __future__ import annotations

from dataclasses import dataclass
import json
from pathlib import Path


@dataclass(frozen=True)
class Packet:
    """A packet sent as one unit and charged by its Data count."""

    packet_id: int
    data_count: int


@dataclass(frozen=True)
class TimedPacket:
    """A packet carrying the cycle at which its credits were acquired."""

    packet: Packet
    send_cycle: int


@dataclass(frozen=True)
class SimulationConfig:
    """All inputs for one simulation."""

    packet_sizes: tuple[int, ...]
    initial_credits: int
    link_delay_cycles: int
    data_service_cycles: int
    sender_middle_fifo_capacity: int = -1
    middle_output_fifo_capacity: int = 2


@dataclass(frozen=True)
class PacketSendRecord:
    """A completed credit acquisition and its send cycle."""

    packet_id: int
    send_cycle: int


@dataclass(frozen=True)
class PacketArrivalRecord:
    """A packet successfully accepted by the output FIFO."""

    packet_id: int
    arrival_cycle: int


@dataclass(frozen=True)
class DataOutputRecord:
    """The occupied half-open interval of one Data on the output channel."""

    packet_id: int
    data_index: int
    start_cycle: int
    end_cycle: int


@dataclass(frozen=True)
class SimulationResult:
    """The complete observable result of one simulation run."""

    sends: tuple[PacketSendRecord, ...]
    arrivals: tuple[PacketArrivalRecord, ...]
    data_outputs: tuple[DataOutputRecord, ...]
    initial_credits: int
    final_credits: int
    makespan: int
    # 保留默认值，使旧调用方构造的手工结果仍然有效。
    credit_history: tuple[int, ...] = ()

    def to_dict(self) -> dict[str, object]:
        """Return all recorded events as a fresh JSON-compatible dictionary."""
        return {
            "initial_credits": self.initial_credits,
            "final_credits": self.final_credits,
            "makespan": self.makespan,
            "credit_history": list(self.credit_history),
            "sends": [
                {
                    "packet_id": record.packet_id,
                    "send_cycle": record.send_cycle,
                }
                for record in self.sends
            ],
            "arrivals": [
                {
                    "packet_id": record.packet_id,
                    "arrival_cycle": record.arrival_cycle,
                }
                for record in self.arrivals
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
