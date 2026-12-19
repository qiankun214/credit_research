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
    # None 表示关闭预扣，Sender 按 Packet 的真实 Data 数申请 Credit。
    sender_precharge_credits: int | None = None
    # 多预扣部分的目标返还延迟；由 MiddleLayer 的独立返还通路执行。
    precharge_refund_delay_cycles: int = 0


@dataclass(frozen=True)
class PacketSendRecord:
    """A completed credit acquisition and its send cycle."""

    packet_id: int
    send_cycle: int


@dataclass(frozen=True)
class PrechargeRefundRecord:
    """Credits returned in one operation after over-reserving a packet."""

    packet_id: int
    refund_cycle: int
    amount: int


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
class OutputBandwidthReport:
    """Output-channel occupancy over the first-to-last Data active window.

    The window is the half-open interval
    ``[window_start_cycle, window_end_cycle)``. A cycle is busy when at least
    one recorded Data occupies it; all other cycles in the window are idle.
    """

    window_start_cycle: int | None
    window_end_cycle: int | None
    total_cycles: int
    busy_cycles: tuple[int, ...]
    idle_cycles: tuple[int, ...]
    utilization: float

    @classmethod
    def from_data_outputs(
        cls, data_outputs: tuple[DataOutputRecord, ...]
    ) -> OutputBandwidthReport:
        """Measure occupancy from the supplied Data output intervals."""
        if not data_outputs:
            return cls(None, None, 0, (), (), 0.0)

        window_start = min(record.start_cycle for record in data_outputs)
        window_end = max(record.end_cycle for record in data_outputs)
        if window_end <= window_start:
            raise ValueError("Data output intervals must have positive duration")

        occupied = bytearray(window_end - window_start)
        for record in data_outputs:
            for cycle in range(record.start_cycle, record.end_cycle):
                occupied[cycle - window_start] = 1

        busy_cycles = tuple(
            window_start + offset
            for offset, is_busy in enumerate(occupied)
            if is_busy
        )
        idle_cycles = tuple(
            window_start + offset
            for offset, is_busy in enumerate(occupied)
            if not is_busy
        )
        total_cycles = window_end - window_start
        return cls(
            window_start_cycle=window_start,
            window_end_cycle=window_end,
            total_cycles=total_cycles,
            busy_cycles=busy_cycles,
            idle_cycles=idle_cycles,
            utilization=len(busy_cycles) / total_cycles,
        )

    @property
    def busy_cycle_count(self) -> int:
        """Return the number of cycles carrying Data output."""
        return len(self.busy_cycles)

    @property
    def idle_cycle_count(self) -> int:
        """Return the number of idle cycles inside the active window."""
        return len(self.idle_cycles)

    def to_dict(self) -> dict[str, object]:
        """Return a fresh JSON-compatible bandwidth report."""
        return {
            "window_start_cycle": self.window_start_cycle,
            "window_end_cycle": self.window_end_cycle,
            "total_cycles": self.total_cycles,
            "busy_cycle_count": self.busy_cycle_count,
            "idle_cycle_count": self.idle_cycle_count,
            "busy_cycles": list(self.busy_cycles),
            "idle_cycles": list(self.idle_cycles),
            "utilization": self.utilization,
        }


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
    # 保留默认值，使未启用预扣的旧调用方和手工结果仍然有效。
    precharge_refunds: tuple[PrechargeRefundRecord, ...] = ()

    @property
    def output_bandwidth(self) -> OutputBandwidthReport:
        """Return output occupancy measured across all recorded Data."""
        return OutputBandwidthReport.from_data_outputs(self.data_outputs)

    def to_dict(self) -> dict[str, object]:
        """Return all recorded events as a fresh JSON-compatible dictionary."""
        return {
            "initial_credits": self.initial_credits,
            "final_credits": self.final_credits,
            "makespan": self.makespan,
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
