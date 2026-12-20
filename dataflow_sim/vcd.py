"""Export dataflow component records as VCD waveforms."""

from __future__ import annotations

from collections.abc import Iterable
from dataclasses import dataclass
from io import StringIO
from pathlib import Path
from typing import Any

from vcd import VCDWriter

from .recorder import Record, Recorder


@dataclass(frozen=True, slots=True)
class _Series:
    """One component's I/O records and optional per-cycle numeric samples."""

    name: str
    inputs: tuple[Record, ...]
    outputs: tuple[Record, ...]
    outstanding: tuple[int, ...] | None
    credit: tuple[int, ...] | None


@dataclass(frozen=True, slots=True)
class _Signal:
    scope: str
    name: str
    width: int
    values: tuple[int | str, ...]
    terminal: int | str
    vartype: str = "wire"


def _validate_component_name(name: object) -> str:
    if not isinstance(name, str) or not name.strip():
        raise ValueError(
            "each component name must be a non-empty string for VCD export"
        )
    if any(character.isspace() for character in name):
        raise ValueError(
            "component names must not contain whitespace for VCD export"
        )
    return name


def _validate_cycle(cycle: object, what: str) -> int:
    if (
        not isinstance(cycle, int)
        or isinstance(cycle, bool)
        or cycle < 0
    ):
        raise ValueError(f"{what} must be a non-negative integer")
    return cycle


def _is_component(value: object) -> bool:
    return hasattr(value, "recorder") and hasattr(value, "name")


def _coerce_sources(sources: object) -> tuple[object, ...]:
    if isinstance(sources, Recorder) or _is_component(sources):
        return (sources,)
    if not isinstance(sources, Iterable) or isinstance(sources, (str, bytes)):
        raise TypeError(
            "components must be a component, Recorder, or an iterable of them"
        )
    result = tuple(sources)
    if not result:
        raise ValueError("at least one component or Recorder is required")
    return result


def _component_series(source: Any) -> tuple[_Series, int | None]:
    recorder = source.recorder
    if not isinstance(recorder, Recorder):
        raise TypeError("component.recorder must be a Recorder instance")
    name = _validate_component_name(source.name)
    inputs = tuple(
        record for record in recorder.inputs if record.name == name
    )
    outputs = tuple(
        record for record in recorder.outputs if record.name == name
    )
    outstanding_records = recorder.outstanding
    if any(record.name != name for record in outstanding_records):
        raise ValueError(
            "a shared Recorder with outstanding records from multiple "
            "components cannot be projected separately; use one Recorder "
            "per component"
        )
    outstanding = (
        tuple(record.item for record in outstanding_records)
        if outstanding_records
        else None
    )
    credit_records = recorder.credits
    if any(record.name != name for record in credit_records):
        raise ValueError(
            "a shared Recorder with credit records from multiple components "
            "cannot be projected separately; use one Recorder per component"
        )
    credit = (
        tuple(record.item for record in credit_records)
        if credit_records
        else None
    )
    env = getattr(source, "env", None)
    now = getattr(env, "now", None)
    if now is None:
        now = None
    else:
        now = _validate_cycle(now, "component env.now")
    return _Series(name, inputs, outputs, outstanding, credit), now


def _recorder_series(recorder: Recorder) -> tuple[_Series, ...]:
    outstanding_records = recorder.outstanding
    credit_records = recorder.credits
    record_names = (
        *(record.name for record in recorder.inputs),
        *(record.name for record in recorder.outputs),
        *(record.name for record in outstanding_records),
        *(record.name for record in credit_records),
    )
    if record_names:
        names = list(
            dict.fromkeys(
                _validate_component_name(name) for name in record_names
            )
        )
    else:
        if not recorder.name:
            raise ValueError(
                "a bare Recorder needs a non-empty name or named records "
                "for VCD export"
            )
        names = [_validate_component_name(recorder.name)]
    outstanding_names = {record.name for record in outstanding_records}
    if len(outstanding_names) > 1:
        raise ValueError(
            "a shared Recorder with outstanding records from multiple "
            "names cannot be projected separately; pass components instead"
        )
    outstanding = (
        tuple(record.item for record in outstanding_records)
        if outstanding_records
        else None
    )
    only_outstanding_name = (
        next(iter(outstanding_names)) if outstanding_names else None
    )
    credit_names = {record.name for record in credit_records}
    if len(credit_names) > 1:
        raise ValueError(
            "a shared Recorder with credit records from multiple names "
            "cannot be projected separately; pass components instead"
        )
    credit = (
        tuple(record.item for record in credit_records)
        if credit_records
        else None
    )
    only_credit_name = next(iter(credit_names)) if credit_names else None
    result = []
    for name in names:
        result.append(
            _Series(
                name,
                tuple(
                    record
                    for record in recorder.inputs
                    if record.name == name
                ),
                tuple(
                    record
                    for record in recorder.outputs
                    if record.name == name
                ),
                outstanding if only_outstanding_name == name else None,
                credit if only_credit_name == name else None,
            )
        )
    return tuple(result)


def _unsigned_width(maximum: int) -> int:
    return max(1, maximum.bit_length())


def _counts(cycles: tuple[int, ...], end_cycle: int) -> list[int]:
    counts = [0] * (end_cycle + 1)
    for cycle in cycles:
        checked = _validate_cycle(cycle, "record cycle")
        if checked > end_cycle:
            raise ValueError(
                f"end_cycle must cover every recorded cycle (got {checked})"
            )
        counts[checked] += 1
    return counts


def _content_name(item: object) -> str | None:
    """Return a named item's content label, or None for unnamed items."""
    value = getattr(item, "name", None)
    if not isinstance(value, str) or not value:
        return None
    if any(character.isspace() for character in value):
        raise ValueError(
            "item names must not contain whitespace for VCD export"
        )
    return value


_IDLE_CONTENT = "-"
_UNNAMED_CONTENT = "<unnamed>"


def _record_label(record: Record) -> str:
    label = _content_name(record.item)
    return label if label is not None else _UNNAMED_CONTENT


def _name_values(
    records: tuple[Record, ...],
    end_cycle: int,
) -> tuple[str, ...]:
    """Return the current content name(s) seen on a port at each cycle."""
    labels: list[list[str]] = [[] for _ in range(end_cycle + 1)]
    for record in records:
        checked = _validate_cycle(record.cycle, "record cycle")
        labels[checked].append(_record_label(record))
    return tuple(
        ",".join(group) if group else _IDLE_CONTENT for group in labels
    )


def _timeline_values(
    values: tuple[int, ...],
    end_cycle: int,
    label: str,
) -> list[int]:
    if not values:
        return []
    checked = [
        _validate_cycle(value, f"{label} value") for value in values
    ]
    if len(checked) - 1 > end_cycle:
        raise ValueError(
            f"end_cycle must cover every recorded {label} cycle "
            f"(latest is {len(checked) - 1})"
        )
    checked.extend([checked[-1]] * (end_cycle + 1 - len(checked)))
    return checked


def _signals(
    series: tuple[_Series, ...],
    end_cycle: int,
) -> list[_Signal]:
    signals: list[_Signal] = []
    for item in series:
        input_counts = _counts(
            tuple(record.cycle for record in item.inputs), end_cycle
        )
        output_counts = _counts(
            tuple(record.cycle for record in item.outputs), end_cycle
        )
        signals.append(
            _Signal(
                item.name,
                "input",
                _unsigned_width(max(input_counts)),
                tuple(input_counts),
                0,
            )
        )
        signals.append(
            _Signal(
                item.name,
                "input.name",
                1,
                _name_values(item.inputs, end_cycle),
                _IDLE_CONTENT,
                "string",
            )
        )
        signals.append(
            _Signal(
                item.name,
                "output",
                _unsigned_width(max(output_counts)),
                tuple(output_counts),
                0,
            )
        )
        signals.append(
            _Signal(
                item.name,
                "output.name",
                1,
                _name_values(item.outputs, end_cycle),
                _IDLE_CONTENT,
                "string",
            )
        )
        if item.outstanding is not None:
            outstanding = _timeline_values(
                item.outstanding, end_cycle, "outstanding"
            )
            signals.append(
                _Signal(
                    item.name,
                    "outstanding",
                    _unsigned_width(max(outstanding)),
                    tuple(outstanding),
                    outstanding[-1],
                )
            )
        if item.credit is not None:
            credit = _timeline_values(item.credit, end_cycle, "credit")
            signals.append(
                _Signal(
                    item.name,
                    "credit",
                    _unsigned_width(max(credit)),
                    tuple(credit),
                    credit[-1],
                )
            )
    return signals


def to_vcd(
    components: Iterable[Any] | Any,
    *,
    end_cycle: int | None = None,
) -> str:
    """Return VCD text for dataflow components or Recorder instances.

    Each component name is registered as a VCD scope. It always has the
    aggregate count wires ``input`` and ``output`` and the string signals
    ``input.name`` and ``output.name``. A name signal shows the content seen
    on that port in each cycle: its ``Record.item_name``, comma-joined names
    for multiple records in the same cycle, ``<unnamed>`` for unnamed content,
    or ``-`` when the port has no record. Data and Packet names are dotted
    paths generated by their containing structures; a Credit is named
    ``credit.<amount>``. When recorded, ``outstanding`` and ``credit`` are
    added from the Recorder's per-cycle timelines.

    ``end_cycle`` defaults to the latest recorded cycle or the largest
    ``env.now`` among the supplied components. The waveform closes one cycle
    later, where input and output return to zero while outstanding and
    credit keep their final values.
    """
    raw_sources = _coerce_sources(components)
    series: list[_Series] = []
    seen: set[str] = set()
    latest = 0
    env_ends: list[int] = []
    for source in raw_sources:
        if isinstance(source, Recorder):
            group = _recorder_series(source)
            env_end = None
        elif _is_component(source):
            item, env_end = _component_series(source)
            group = (item,)
        else:
            raise TypeError(
                "each VCD source must be a component or Recorder instance"
            )
        for item in group:
            if item.name in seen:
                raise ValueError(
                    f"component name {item.name!r} is duplicated in VCD export"
                )
            seen.add(item.name)
            series.append(item)
            for record in item.inputs:
                latest = max(
                    latest, _validate_cycle(record.cycle, "record cycle")
                )
            for record in item.outputs:
                latest = max(
                    latest, _validate_cycle(record.cycle, "record cycle")
                )
            if item.outstanding is not None:
                latest = max(latest, len(item.outstanding) - 1)
            if item.credit is not None:
                latest = max(latest, len(item.credit) - 1)
        if env_end is not None:
            env_ends.append(env_end)

    if end_cycle is None:
        resolved_end = max([latest, *env_ends])
    else:
        resolved_end = _validate_cycle(end_cycle, "end_cycle")
        if resolved_end < latest:
            raise ValueError(
                "end_cycle must cover every recorded cycle "
                f"(latest is {latest})"
            )

    signals = _signals(tuple(series), resolved_end)
    output = StringIO()
    with VCDWriter(
        output,
        timescale="1ns",
        date="",
        version="dataflow_sim VCD generator",
        comment=(
            "One integer tick is one abstract cycle, not physical time. "
            "input and output are per-cycle record counts; outstanding "
            "and credit are recorded per-cycle values. input.name and "
            "output.name are string signals holding the current content name(s); "
            "- means no record and <unnamed> is unnamed content."
        ),
    ) as writer:
        variables = []
        for signal in signals:
            if signal.vartype == "string":
                variable = writer.register_var(
                    signal.scope,
                    signal.name,
                    "string",
                    init=signal.values[0],
                )
            else:
                variable = writer.register_var(
                    signal.scope,
                    signal.name,
                    "wire",
                    signal.width,
                    init=0,
                )
            variables.append(variable)
        for cycle in range(resolved_end + 1):
            for variable, signal in zip(variables, signals, strict=True):
                writer.change(variable, cycle, signal.values[cycle])
        for variable, signal in zip(variables, signals, strict=True):
            writer.change(
                variable,
                resolved_end + 1,
                signal.terminal,
            )
        writer.close(resolved_end + 1)
    return output.getvalue()


def write_vcd(
    components: Iterable[Any] | Any,
    path: str | Path,
    *,
    end_cycle: int | None = None,
) -> Path:
    """Write generated VCD text as UTF-8 with LF, creating parent folders."""
    text = to_vcd(components, end_cycle=end_cycle)
    destination = Path(path)
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_text(text, encoding="utf-8", newline="\n")
    return destination
