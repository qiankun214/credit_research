"""Tests for the dataflow_sim VCD waveform projection."""

from __future__ import annotations

from dataclasses import dataclass
from types import SimpleNamespace

import pytest
import simpy

from dataflow_sim import (
    CreditPool,
    CreditReturn,
    Data,
    Delayer,
    Expander,
    Packet,
    Recorder,
    Sender,
    to_vcd,
    write_vcd,
)


@dataclass(frozen=True, slots=True)
class _Waveform:
    signals: dict[str, tuple[str, int, str]]
    changes: tuple[tuple[int, str, int | str], ...]

    def value_at(self, full_name: str, cycle: int) -> int | str:
        identity, _, var_type = self.signals[full_name]
        value: int | str = "-" if var_type == "string" else 0
        for time, current_identity, changed in self.changes:
            if time > cycle:
                break
            if current_identity == identity:
                value = changed
        return value


def _parse_vcd(text: str) -> _Waveform:
    lines = text.splitlines()
    scopes: list[str] = []
    signals: dict[str, tuple[str, int, str]] = {}
    index = 0
    while index < len(lines):
        line = lines[index].strip()
        index += 1
        if line.startswith("$scope "):
            scopes.append(line.split()[2])
        elif line == "$upscope $end":
            scopes.pop()
        elif line.startswith("$var "):
            parts = line.split()
            var_type = parts[1]
            width = int(parts[2])
            identity = parts[3]
            name = ".".join([*scopes, parts[4]])
            signals[name] = (identity, width, var_type)
        elif line == "$enddefinitions $end":
            break

    changes: list[tuple[int, str, int | str]] = []
    cycle = 0
    for raw_line in lines[index:]:
        line = raw_line.strip()
        if not line or line.startswith("$"):
            continue
        if line.startswith("#"):
            cycle = int(line[1:])
            continue
        if line[0] in "bB":
            bits, identity = line[1:].split()
            value = int(bits, 2)
        elif line[0] == "s":
            value, identity = line[1:].rsplit(" ", 1)
        else:
            value = int(line[0])
            identity = line[1:]
        changes.append((cycle, identity, value))
    return _Waveform(signals, tuple(changes))


def _run_pipeline() -> tuple[object, ...]:
    env = simpy.Environment()
    pool = CreditPool(env, 2, name="credit_pool")
    items = (
        Packet(
            1,
            (
                Data(11, cycles=1, credits=1),
                Data(12, cycles=2, credits=1),
            ),
            cycles=1,
        ),
        Packet(2, (Data(21, cycles=1, credits=1),), cycles=1),
    )
    sender = Sender(env, items, pool, name="sender")
    delayer = Delayer(
        env,
        2,
        name="delayer",
        input_queue=sender.output_queue,
    )
    expander = Expander(
        env,
        name="expander",
        input_queue=delayer.output_queue,
    )
    returner = CreditReturn(
        env,
        pool,
        name="credit_return",
        input_queue=expander.output_queue,
    )
    for component in (sender, delayer, expander, returner):
        component.start()
    env.run()
    return sender, delayer, expander, returner, pool


_PIPELINE_COUNTS: dict[str, tuple[int, ...]] = {
    "sender.input": (1, 1, 0, 0, 0, 0, 0),
    "sender.output": (1, 0, 0, 1, 0, 0, 0),
    "delayer.input": (1, 0, 0, 1, 0, 0, 0),
    "delayer.output": (0, 0, 1, 0, 0, 1, 0),
    "delayer.outstanding": (1, 1, 0, 1, 1, 0, 0),
    "expander.input": (0, 0, 1, 0, 0, 1, 0),
    "expander.output": (0, 0, 0, 1, 0, 1, 1),
    "credit_return.input": (0, 0, 0, 1, 0, 1, 1),
    "credit_return.output": (0, 0, 0, 1, 0, 1, 1),
    "credit_pool.input": (0, 0, 0, 1, 0, 1, 1),
    "credit_pool.output": (1, 0, 0, 1, 0, 0, 0),
}

_PIPELINE_NAMES: dict[str, tuple[str, ...]] = {
    "sender.input.name": ("1", "2", "-", "-", "-", "-", "-"),
    "sender.output.name": ("1", "-", "-", "2", "-", "-", "-"),
    "delayer.input.name": ("1", "-", "-", "2", "-", "-", "-"),
    "delayer.output.name": ("-", "-", "1", "-", "-", "2", "-"),
    "expander.input.name": ("-", "-", "1", "-", "-", "2", "-"),
    "expander.output.name": ("-", "-", "-", "1.11", "-", "1.12", "2.21"),
    "credit_return.input.name": (
        "-",
        "-",
        "-",
        "1.11",
        "-",
        "1.12",
        "2.21",
    ),
    "credit_return.output.name": (
        "-",
        "-",
        "-",
        "1.11",
        "-",
        "1.12",
        "2.21",
    ),
    "credit_pool.input.name": (
        "-",
        "-",
        "-",
        "credit.1",
        "-",
        "credit.1",
        "credit.1",
    ),
    "credit_pool.output.name": (
        "credit.2",
        "-",
        "-",
        "credit.1",
        "-",
        "-",
        "-",
    ),
}

_PIPELINE_CREDIT: tuple[int, ...] = (0, 0, 0, 0, 0, 1, 2)


def test_declares_scoped_signals_and_writer_metadata() -> None:
    components = _run_pipeline()
    text = to_vcd(components)
    waveform = _parse_vcd(text)

    assert set(waveform.signals) == {
        *_PIPELINE_COUNTS,
        *_PIPELINE_NAMES,
        "credit_pool.credit",
    }
    assert all(
        width == 1
        for name, (_, width, _) in waveform.signals.items()
        if name != "credit_pool.credit"
    )
    assert waveform.signals["credit_pool.credit"][1:] == (2, "wire")
    assert waveform.signals["sender.output"][2] == "wire"
    assert waveform.signals["sender.output.name"][2] == "string"
    assert "$version dataflow_sim VCD generator $end" in text
    assert "One integer tick is one abstract cycle" in text
    assert "input.name and output.name" in text
    assert to_vcd(components) == text


def test_projects_the_integration_example_as_per_cycle_signals() -> None:
    sender, delayer, expander, returner, pool = _run_pipeline()
    waveform = _parse_vcd(
        to_vcd((sender, delayer, expander, returner, pool))
    )
    for name, values in _PIPELINE_COUNTS.items():
        assert [
            waveform.value_at(name, cycle) for cycle in range(7)
        ] == list(values)
        assert waveform.value_at(name, 7) == 0
    for name, values in _PIPELINE_NAMES.items():
        assert [
            waveform.value_at(name, cycle) for cycle in range(7)
        ] == list(values)
        assert waveform.value_at(name, 7) == "-"
    assert [
        waveform.value_at("credit_pool.credit", cycle)
        for cycle in range(7)
    ] == list(_PIPELINE_CREDIT)
    assert waveform.value_at("credit_pool.credit", 7) == 2


def test_counts_are_numeric_and_names_show_current_content() -> None:
    recorder = Recorder("events")
    recorder.record_input(0, Data("first"))
    for index in range(3):
        recorder.record_input(1, Data(index))
    recorder.record_output(2, Data("last"))

    waveform = _parse_vcd(to_vcd(recorder, end_cycle=3))

    assert waveform.signals["events.input"][1] == 2
    assert waveform.signals["events.output"][1] == 1
    assert waveform.signals["events.input.name"][2] == "string"
    assert waveform.signals["events.output.name"][2] == "string"
    assert [
        waveform.value_at("events.input", cycle) for cycle in range(4)
    ] == [1, 3, 0, 0]
    assert [
        waveform.value_at("events.output", cycle) for cycle in range(4)
    ] == [0, 0, 1, 0]
    assert waveform.value_at("events.input", 4) == 0
    assert waveform.value_at("events.output", 4) == 0
    assert [
        waveform.value_at("events.input.name", cycle)
        for cycle in range(4)
    ] == ["first", "0,1,2", "-", "-"]
    assert [
        waveform.value_at("events.output.name", cycle)
        for cycle in range(4)
    ] == ["-", "-", "last", "-"]
    assert waveform.value_at("events.input.name", 4) == "-"
    assert waveform.value_at("events.output.name", 4) == "-"


def test_name_signals_show_duplicates_and_unnamed_content() -> None:
    recorder = Recorder("events")
    first = Data("same")
    recorder.record_input(0, first)
    recorder.record_input(0, Data("same"))
    recorder.record_input(1, first)
    recorder.record_input(2, object())
    recorder.record_output(0, object())

    waveform = _parse_vcd(to_vcd(recorder, end_cycle=2))

    assert set(waveform.signals) == {
        "events.input",
        "events.input.name",
        "events.output",
        "events.output.name",
    }
    assert waveform.signals["events.input"][1] == 2
    assert [
        waveform.value_at("events.input", cycle) for cycle in range(3)
    ] == [2, 1, 1]
    assert [
        waveform.value_at("events.input.name", cycle)
        for cycle in range(3)
    ] == ["same,same", "same", "<unnamed>"]
    assert [
        waveform.value_at("events.output", cycle) for cycle in range(3)
    ] == [1, 0, 0]
    assert [
        waveform.value_at("events.output.name", cycle)
        for cycle in range(3)
    ] == ["<unnamed>", "-", "-"]
    assert waveform.value_at("events.input", 3) == 0
    assert waveform.value_at("events.output", 3) == 0
    assert waveform.value_at("events.input.name", 3) == "-"
    assert waveform.value_at("events.output.name", 3) == "-"


def test_outstanding_extends_to_end_cycle_and_survives_close() -> None:
    recorder = Recorder("stage")
    recorder.record_input(0, Data("in"))
    recorder.record_output(2, Data("out"))
    recorder.record_outstanding(0, 0)
    recorder.record_outstanding(2, 2)

    waveform = _parse_vcd(to_vcd(recorder, end_cycle=5))

    assert waveform.signals["stage.outstanding"][1] == 2
    assert [
        waveform.value_at("stage.outstanding", cycle)
        for cycle in range(6)
    ] == [0, 0, 2, 2, 2, 2]
    assert waveform.value_at("stage.outstanding", 6) == 2
    assert [
        waveform.value_at("stage.input", cycle) for cycle in range(6)
    ] == [1, 0, 0, 0, 0, 0]
    assert waveform.value_at("stage.input", 6) == 0


def test_credit_balance_is_a_wire_that_survives_terminal_close() -> None:
    recorder = Recorder("credit_pool")
    recorder.record_credit(0, 3)
    recorder.record_credit(2, 1)

    waveform = _parse_vcd(to_vcd(recorder, end_cycle=4))

    assert waveform.signals["credit_pool.credit"][1:] == (2, "wire")
    assert [
        waveform.value_at("credit_pool.credit", cycle)
        for cycle in range(5)
    ] == [3, 3, 1, 1, 1]
    assert waveform.value_at("credit_pool.credit", 5) == 1
    assert set(waveform.signals) == {
        "credit_pool.input",
        "credit_pool.input.name",
        "credit_pool.output",
        "credit_pool.output.name",
        "credit_pool.credit",
    }


def test_rejects_end_cycle_before_latest_credit_sample() -> None:
    recorder = Recorder("credit_pool")
    recorder.record_credit(4, 1)
    with pytest.raises(ValueError, match="latest is 4"):
        to_vcd(recorder, end_cycle=3)


def test_rejects_shared_recorder_with_mixed_credit_names() -> None:
    shared = Recorder("shared")
    shared.record_credit(0, 1, name="first")
    shared.record_credit(1, 2, name="second")
    with pytest.raises(ValueError, match="credit records"):
        to_vcd(shared)
    component = SimpleNamespace(
        name="first",
        recorder=shared,
        env=SimpleNamespace(now=1),
    )
    with pytest.raises(ValueError, match="credit records"):
        to_vcd(component)


def test_accepts_single_source_and_respects_component_name() -> None:
    recorder = Recorder("external")
    recorder.record_input(0, Data("in"), name="stage")
    recorder.record_output(1, Data("out"), name="stage")
    recorder.record_outstanding(0, 1, name="stage")
    component = SimpleNamespace(
        name="stage",
        recorder=recorder,
        env=SimpleNamespace(now=1),
    )

    waveform = _parse_vcd(to_vcd(component))

    assert set(waveform.signals) == {
        "stage.input",
        "stage.input.name",
        "stage.output",
        "stage.output.name",
        "stage.outstanding",
    }
    assert waveform.value_at("stage.input", 0) == 1
    assert waveform.value_at("stage.input.name", 0) == "in"
    assert waveform.value_at("stage.input.name", 1) == "-"
    assert waveform.value_at("stage.output", 1) == 1
    assert waveform.value_at("stage.output.name", 1) == "out"
    assert waveform.value_at("stage.outstanding", 0) == 1
    assert waveform.value_at("stage.outstanding", 1) == 1
    assert waveform.value_at("stage.input.name", 2) == "-"
    assert waveform.value_at("stage.output.name", 2) == "-"


def test_named_empty_recorder_still_declares_zero_signals() -> None:
    waveform = _parse_vcd(to_vcd(Recorder("idle")))

    assert set(waveform.signals) == {
        "idle.input",
        "idle.input.name",
        "idle.output",
        "idle.output.name",
    }
    assert waveform.value_at("idle.input", 0) == 0
    assert waveform.value_at("idle.output", 0) == 0
    assert waveform.value_at("idle.input.name", 0) == "-"
    assert waveform.value_at("idle.output.name", 0) == "-"


def test_rejects_duplicate_and_invalid_component_names() -> None:
    with pytest.raises(ValueError, match="duplicated"):
        to_vcd((Recorder("same"), Recorder("same")))
    with pytest.raises(ValueError, match="whitespace"):
        to_vcd(Recorder("bad name"))
    with pytest.raises(ValueError, match="non-empty"):
        to_vcd(Recorder(""))
    unnamed = Recorder()
    unnamed.record_input(0, Data("payload"))
    with pytest.raises(ValueError, match="non-empty"):
        to_vcd(unnamed)
    recorder = Recorder("unused")
    component = SimpleNamespace(
        name="bad name",
        recorder=recorder,
        env=SimpleNamespace(now=0),
    )
    with pytest.raises(ValueError, match="whitespace"):
        to_vcd(component)
    bad_item = Recorder("items")
    bad_item.record_input(0, SimpleNamespace(name="bad name"))
    with pytest.raises(ValueError, match="item names"):
        to_vcd(bad_item)


def test_rejects_invalid_sources() -> None:
    with pytest.raises(ValueError, match="at least one"):
        to_vcd([])
    with pytest.raises(TypeError, match="components must"):
        to_vcd("sender")
    with pytest.raises(TypeError, match="components must"):
        to_vcd(3)
    with pytest.raises(TypeError, match="each VCD source"):
        to_vcd([object()])


@pytest.mark.parametrize("end_cycle", [-1, True, 1.5, "3"])
def test_rejects_invalid_end_cycle(end_cycle: object) -> None:
    with pytest.raises(ValueError, match="end_cycle must be a non-negative"):
        to_vcd(
            Recorder("stage"),
            end_cycle=end_cycle,  # type: ignore[arg-type]
        )


def test_rejects_end_cycle_before_latest_record() -> None:
    recorder = Recorder("stage")
    recorder.record_input(4, Data("late"))
    with pytest.raises(ValueError, match="latest is 4"):
        to_vcd(recorder, end_cycle=3)


def test_rejects_shared_recorder_with_mixed_outstanding_names() -> None:
    shared = Recorder("shared")
    shared.record_outstanding(0, 1, name="first")
    shared.record_outstanding(1, 2, name="second")
    with pytest.raises(ValueError, match="shared Recorder"):
        to_vcd(shared)
    component = SimpleNamespace(
        name="first",
        recorder=shared,
        env=SimpleNamespace(now=0),
    )
    with pytest.raises(ValueError, match="shared Recorder"):
        to_vcd(component)


def test_write_vcd_creates_parents_utf8_lf_without_bom(tmp_path) -> None:
    recorder = Recorder("writer")
    recorder.record_input(0, Data("payload"))
    destination = tmp_path / "nested" / "wave.vcd"
    result = write_vcd(recorder, destination, end_cycle=2)
    payload = destination.read_bytes()

    assert result == destination
    assert payload.decode("utf-8") == to_vcd(recorder, end_cycle=2)
    assert payload.startswith(b"$comment ")
    assert not payload.startswith(b"\xef\xbb\xbf")
    assert b"\r\n" not in payload
