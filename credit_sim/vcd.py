"""Export the recorded Credit simulation result as a VCD waveform."""

from __future__ import annotations

from dataclasses import dataclass
from io import StringIO
from pathlib import Path

from vcd import VCDWriter

from .entities import SimulationResult


@dataclass(frozen=True, slots=True)
class _Signal:
    scope: str
    name: str
    width: int


def _signals(
    credit_width: int,
    packet_width: int,
    data_width: int,
) -> tuple[_Signal, ...]:
    """Lay out the five waveform groups in their fixed registration order."""
    return (
        _Signal("credit", "count", credit_width),
        _Signal("input_packet", "valid", 1),
        _Signal("input_packet", "packet_id", packet_width),
        _Signal("middle_output_packet", "valid", 1),
        _Signal("middle_output_packet", "packet_id", packet_width),
        _Signal("output_data", "valid", 1),
        _Signal("output_data", "packet_id", packet_width),
        _Signal("output_data", "data_index", data_width),
        _Signal("credit_return", "valid", 1),
        _Signal("credit_return", "packet_id", packet_width),
        _Signal("credit_return", "data_index", data_width),
    )


def _require_credit_history(result: SimulationResult) -> tuple[int, ...]:
    history = result.credit_history
    if not history or len(history) != result.makespan + 1:
        raise ValueError(
            "SimulationResult.credit_history must be recorded with "
            "makespan + 1 entries"
        )
    return history


def _unsigned_width(maximum: int) -> int:
    return max(1, maximum.bit_length())


def to_vcd(result: SimulationResult) -> str:
    """Return VCD text projected directly from one recorded simulation result.

    Credit counts come from ``credit_history``; all other signals come from the
    recorded sends, arrivals, and Data output intervals. ``VCDWriter`` emits
    value changes at integer ticks and closes the waveform one tick after the
    last recorded cycle.
    """
    history = _require_credit_history(result)
    packet_ids = [record.packet_id for record in result.sends]
    packet_ids.extend(record.packet_id for record in result.arrivals)
    packet_ids.extend(record.packet_id for record in result.data_outputs)
    packet_width = _unsigned_width(max(packet_ids, default=0))
    data_width = _unsigned_width(
        max((record.data_index for record in result.data_outputs), default=0)
    )
    credit_width = _unsigned_width(max(history))
    signals = _signals(credit_width, packet_width, data_width)

    sends_by_cycle = {
        record.send_cycle: record.packet_id for record in result.sends
    }
    arrivals_by_cycle = {
        record.arrival_cycle: record.packet_id for record in result.arrivals
    }
    active_outputs: dict[int, tuple[int, int]] = {}
    returns_by_cycle: dict[int, tuple[int, int]] = {}
    for record in result.data_outputs:
        identity = (record.packet_id, record.data_index)
        for cycle in range(record.start_cycle, record.end_cycle):
            active_outputs[cycle] = identity
        returns_by_cycle[record.end_cycle] = identity

    output = StringIO()
    with VCDWriter(
        output,
        timescale="1ns",
        date="",
        version="Credit simulation VCD generator",
        comment=(
            "One integer tick is one abstract cycle, not physical time. "
            "All signals are unsigned binary values."
        ),
    ) as writer:
        variables = [
            writer.register_var(
                signal.scope,
                signal.name,
                "wire",
                signal.width,
                init=0,
            )
            for signal in signals
        ]
        for cycle in range(result.makespan + 1):
            packet_id = sends_by_cycle.get(cycle)
            arrival_id = arrivals_by_cycle.get(cycle)
            active_output = active_outputs.get(cycle)
            returned = returns_by_cycle.get(cycle)
            values = (
                history[cycle],
                int(packet_id is not None),
                packet_id if packet_id is not None else 0,
                int(arrival_id is not None),
                arrival_id if arrival_id is not None else 0,
                int(active_output is not None),
                active_output[0] if active_output is not None else 0,
                active_output[1] if active_output is not None else 0,
                int(returned is not None),
                returned[0] if returned is not None else 0,
                returned[1] if returned is not None else 0,
            )
            for variable, value in zip(variables, values, strict=True):
                writer.change(variable, cycle, value)

        closed = (history[-1], *(0 for _ in variables[1:]))
        for variable, value in zip(variables, closed, strict=True):
            writer.change(variable, result.makespan + 1, value)
        writer.close(result.makespan + 1)
    return output.getvalue()


def write_vcd(result: SimulationResult, path: str | Path) -> Path:
    """Write PyVCD-generated text as UTF-8 with LF, creating parent directories."""
    text = to_vcd(result)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding="utf-8", newline="\n")
    return destination
