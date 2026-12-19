"""Black-box tests for exporting recorded simulation results as VCD."""

from __future__ import annotations

import shutil
import uuid
from collections.abc import Iterator
from dataclasses import dataclass, replace
from pathlib import Path

import pytest

from credit_sim import (
    CreditSimulation,
    DataOutputRecord,
    PacketArrivalRecord,
    PacketSendRecord,
    SimulationConfig,
    SimulationResult,
    to_vcd,
    write_vcd,
)


EXAMPLE_CONFIG = SimulationConfig(
    packet_sizes=(2, 3, 1),
    initial_credits=3,
    link_delay_cycles=2,
    data_service_cycles=2,
    sender_middle_fifo_capacity=-1,
    middle_output_fifo_capacity=2,
)

EXPECTED_HISTORY = (1, 1, 1, 1, 2, 2, 0, 0, 0, 0, 0, 0, 1, 1, 2, 2, 3)
EXPECTED_SENDS = {0: 0, 6: 1, 10: 2}
EXPECTED_ARRIVALS = {2: 0, 8: 1, 12: 2}
EXPECTED_OUTPUT_INTERVALS = (
    (0, 0, 2, 4),
    (0, 1, 4, 6),
    (1, 0, 8, 10),
    (1, 1, 10, 12),
    (1, 2, 12, 14),
    (2, 0, 14, 16),
)
EXPECTED_RETURNS = {
    4: (0, 0),
    6: (0, 1),
    10: (1, 0),
    12: (1, 1),
    14: (1, 2),
    16: (2, 0),
}


@pytest.fixture
def write_dir() -> Iterator[Path]:
    """Provide a writable directory without pytest's private-mode temp path."""
    directory = Path(__file__).resolve().parent.parent / f".vcd-test-{uuid.uuid4().hex}"
    directory.mkdir()
    try:
        yield directory
    finally:
        shutil.rmtree(directory)


@dataclass(frozen=True, slots=True)
class VcdVariable:
    """One variable declaration found in a test VCD."""

    scope: str
    name: str
    width: int
    var_type: str
    identifier: str

    @property
    def full_name(self) -> str:
        return f"{self.scope}.{self.name}"


class ParsedVcd:
    """Read the small, fixed VCD subset emitted by this project."""

    def __init__(self, text: str) -> None:
        self.timescale = ""
        self.variables: dict[str, VcdVariable] = {}
        self._by_identifier: dict[str, VcdVariable] = {}
        self.states: dict[int, dict[str, int]] = {}

        scopes: list[str] = []
        changes: dict[int, list[tuple[str, int, str | None]]] = {}
        current_time: int | None = None
        in_definitions = False

        for raw_line in text.splitlines():
            line = raw_line.strip()
            if not line:
                continue
            if not in_definitions:
                tokens = line.split()
                if tokens[0] == "$timescale":
                    assert tokens[-1] == "$end"
                    self.timescale = " ".join(tokens[1:-1])
                elif tokens[0] == "$scope":
                    assert tokens[1] == "module" and tokens[-1] == "$end"
                    scopes.append(tokens[2])
                elif tokens[0] == "$upscope":
                    assert line == "$upscope $end"
                    scopes.pop()
                elif tokens[0] == "$var":
                    assert tokens[-1] == "$end"
                    var_type, width_text, identifier, name = tokens[1:5]
                    assert len(tokens) == 6 and len(identifier) == 1
                    variable = VcdVariable(
                        scope=scopes[-1],
                        name=name,
                        width=int(width_text),
                        var_type=var_type,
                        identifier=identifier,
                    )
                    assert variable.full_name not in self.variables
                    assert identifier not in self._by_identifier
                    self.variables[variable.full_name] = variable
                    self._by_identifier[identifier] = variable
                elif tokens[0] == "$enddefinitions":
                    assert line == "$enddefinitions $end"
                    in_definitions = True
                continue

            if line in {"$dumpvars", "$end"}:
                continue
            if line.startswith("#"):
                current_time = int(line[1:])
                assert current_time not in changes
                changes[current_time] = []
                continue

            assert current_time is not None
            fields = line.split()
            if fields[0].startswith("b"):
                assert len(fields) == 2
                bits, identifier = fields[0][1:], fields[1]
                variable = self._by_identifier[identifier]
                # VCD left-zero-extends shorter vectors; PyVCD omits the padding.
                assert 1 <= len(bits) <= variable.width
                assert set(bits) <= {"0", "1"}
                value = int(bits, 2)
                changes[current_time].append((identifier, value, bits))
            else:
                assert len(fields) == 1
                level, identifier = line[0], line[1:]
                assert level in "01" and len(identifier) == 1
                variable = self._by_identifier[identifier]
                assert variable.width == 1
                changes[current_time].append((identifier, int(level), None))

        current_values: dict[str, int] = {}
        for time in sorted(changes):
            for identifier, value, _bits in changes[time]:
                current_values[identifier] = value
            assert len(current_values) == len(self._by_identifier)
            self.states[time] = {
                variable.full_name: current_values[identifier]
                for identifier, variable in self._by_identifier.items()
            }

    @property
    def times(self) -> tuple[int, ...]:
        return tuple(self.states)

    def width_of(self, full_name: str) -> int:
        return self.variables[full_name].width

    def value(self, full_name: str, time: int) -> int:
        # A VCD value remains in effect until the next change, so cycles with no
        # changes need not have their own timestamp.
        effective_time = next(
            observed for observed in reversed(self.states) if observed <= time
        )
        return self.states[effective_time][full_name]


def run_example() -> SimulationResult:
    return CreditSimulation(EXAMPLE_CONFIG).run()


def output_identities_by_cycle() -> dict[int, tuple[int, int]]:
    return {
        cycle: (packet_id, data_index)
        for packet_id, data_index, start, end in EXPECTED_OUTPUT_INTERVALS
        for cycle in range(start, end)
    }


def test_example_records_the_expected_credit_history() -> None:
    result = run_example()

    assert result.makespan == 16
    assert result.credit_history == EXPECTED_HISTORY


def test_vcd_declares_five_scopes_and_projects_every_recorded_cycle() -> None:
    result = run_example()
    vcd = ParsedVcd(to_vcd(result))

    assert vcd.timescale == "1 ns"
    assert [
        (variable.scope, variable.name, variable.width, variable.var_type)
        for variable in vcd.variables.values()
    ] == [
        ("credit", "count", 2, "wire"),
        ("credit_return", "valid", 1, "wire"),
        ("credit_return", "packet_id", 2, "wire"),
        ("credit_return", "data_index", 2, "wire"),
        ("input_packet", "valid", 1, "wire"),
        ("input_packet", "packet_id", 2, "wire"),
        ("middle_output_packet", "valid", 1, "wire"),
        ("middle_output_packet", "packet_id", 2, "wire"),
        ("output_data", "valid", 1, "wire"),
        ("output_data", "packet_id", 2, "wire"),
        ("output_data", "data_index", 2, "wire"),
    ]
    assert vcd.times == tuple(range(18))

    outputs = output_identities_by_cycle()
    for cycle in range(result.makespan + 1):
        assert vcd.value("credit.count", cycle) == result.credit_history[cycle]

        send = EXPECTED_SENDS.get(cycle)
        assert vcd.value("input_packet.valid", cycle) == int(send is not None)
        assert vcd.value("input_packet.packet_id", cycle) == (send or 0)

        arrival = EXPECTED_ARRIVALS.get(cycle)
        assert vcd.value("middle_output_packet.valid", cycle) == int(
            arrival is not None
        )
        assert vcd.value("middle_output_packet.packet_id", cycle) == (arrival or 0)

        output = outputs.get(cycle)
        assert vcd.value("output_data.valid", cycle) == int(output is not None)
        assert vcd.value("output_data.packet_id", cycle) == (output or (0,))[0]
        assert vcd.value("output_data.data_index", cycle) == (
            output or (0, 0)
        )[1]

        returned = EXPECTED_RETURNS.get(cycle)
        assert vcd.value("credit_return.valid", cycle) == int(returned is not None)
        assert vcd.value("credit_return.packet_id", cycle) == (returned or (0,))[0]
        assert vcd.value("credit_return.data_index", cycle) == (
            returned or (0, 0)
        )[1]


def test_unchanged_credit_count_does_not_hide_simultaneous_behaviours() -> None:
    vcd = ParsedVcd(to_vcd(run_example()))

    assert vcd.value("credit.count", 9) == 0
    assert vcd.value("credit.count", 10) == 0
    assert vcd.value("input_packet.valid", 10) == 1
    assert vcd.value("input_packet.packet_id", 10) == 2
    assert vcd.value("credit_return.valid", 10) == 1
    assert vcd.value("credit_return.packet_id", 10) == 1
    assert vcd.value("credit_return.data_index", 10) == 0


def test_adjacent_data_keep_valid_high_and_change_identity_at_boundary() -> None:
    vcd = ParsedVcd(to_vcd(run_example()))

    assert [vcd.value("output_data.valid", cycle) for cycle in range(2, 6)] == [
        1,
        1,
        1,
        1,
    ]
    assert [
        (
            vcd.value("output_data.packet_id", cycle),
            vcd.value("output_data.data_index", cycle),
        )
        for cycle in range(2, 6)
    ] == [(0, 0), (0, 0), (0, 1), (0, 1)]


def test_terminal_boundary_closes_pulses_but_keeps_last_recorded_credit() -> None:
    vcd = ParsedVcd(to_vcd(run_example()))

    assert vcd.value("credit.count", 16) == 3
    assert vcd.value("credit_return.valid", 16) == 1
    assert vcd.value("credit_return.packet_id", 16) == 2
    assert vcd.value("credit_return.data_index", 16) == 0

    assert vcd.value("credit.count", 17) == 3
    for scope in (
        "input_packet",
        "middle_output_packet",
        "output_data",
        "credit_return",
    ):
        assert vcd.value(f"{scope}.valid", 17) == 0
        assert vcd.value(f"{scope}.packet_id", 17) == 0
    assert vcd.value("output_data.data_index", 17) == 0
    assert vcd.value("credit_return.data_index", 17) == 0


def test_zero_valued_result_uses_at_least_one_bit_for_every_variable() -> None:
    result = SimulationResult(
        sends=(),
        arrivals=(),
        data_outputs=(),
        initial_credits=0,
        final_credits=0,
        makespan=0,
        credit_history=(0,),
    )

    vcd = ParsedVcd(to_vcd(result))

    assert vcd.times == (0, 1)
    assert len(vcd.variables) == 11
    assert {variable.width for variable in vcd.variables.values()} == {1}
    for cycle in vcd.times:
        assert vcd.value("credit.count", cycle) == 0
        assert all(
            vcd.value(variable.full_name, cycle) == 0
            for variable in vcd.variables.values()
        )


def test_multi_bit_credit_and_identifiers_are_declared_and_encoded() -> None:
    result = SimulationResult(
        sends=(PacketSendRecord(packet_id=300, send_cycle=0),),
        arrivals=(PacketArrivalRecord(packet_id=300, arrival_cycle=0),),
        data_outputs=(
            DataOutputRecord(
                packet_id=300,
                data_index=12,
                start_cycle=0,
                end_cycle=3,
            ),
        ),
        initial_credits=300,
        final_credits=300,
        makespan=3,
        credit_history=(300, 300, 300, 300),
    )

    vcd = ParsedVcd(to_vcd(result))

    # PyVCD emits changes only: cycle 2 holds the values from #1.
    assert vcd.times == (0, 1, 3, 4)
    assert vcd.width_of("credit.count") == 9
    for scope in (
        "input_packet",
        "middle_output_packet",
        "output_data",
        "credit_return",
    ):
        assert vcd.width_of(f"{scope}.packet_id") == 9
    assert vcd.width_of("output_data.data_index") == 4
    assert vcd.width_of("credit_return.data_index") == 4

    for cycle in range(4):
        assert vcd.value("credit.count", cycle) == 300
    for scope in ("input_packet", "middle_output_packet"):
        assert vcd.value(f"{scope}.packet_id", 0) == 300
    assert vcd.value("output_data.valid", 0) == 1
    assert vcd.value("output_data.packet_id", 0) == 300
    assert vcd.value("output_data.data_index", 0) == 12
    assert vcd.value("output_data.valid", 3) == 0
    assert vcd.value("credit_return.valid", 3) == 1
    assert vcd.value("credit_return.packet_id", 3) == 300
    assert vcd.value("credit_return.data_index", 3) == 12
    assert vcd.value("credit_return.valid", 4) == 0
    assert vcd.value("credit.count", 4) == 300


@pytest.mark.parametrize(
    "history",
    [
        pytest.param((), id="missing"),
        pytest.param((1,) * 18, id="one-entry-too-long"),
        pytest.param((1,) * 16, id="one-entry-too-short"),
    ],
)
def test_export_rejects_missing_or_mismatched_credit_history(
    history: tuple[int, ...],
) -> None:
    result = replace(run_example(), credit_history=history)

    with pytest.raises(ValueError, match="credit_history"):
        to_vcd(result)


def test_write_rejects_bad_history_before_creating_destination(write_dir: Path) -> None:
    result = replace(run_example(), credit_history=())
    destination = write_dir / "missing-parent" / "invalid.vcd"

    with pytest.raises(ValueError, match="credit_history"):
        write_vcd(result, destination)

    assert not destination.exists()


def test_export_is_deterministic_read_only_and_does_not_rerun(
    monkeypatch: pytest.MonkeyPatch,
    write_dir: Path,
) -> None:
    result = run_example()
    before = result.to_dict()

    def fail_if_rerun(self: CreditSimulation) -> SimulationResult:
        raise AssertionError("export must not run the simulation again")

    monkeypatch.setattr(CreditSimulation, "run", fail_if_rerun)
    first_text = to_vcd(result)
    second_text = to_vcd(result)
    destination = write_vcd(result, write_dir / "again.vcd")

    assert first_text == second_text
    assert destination.read_text(encoding="utf-8") == first_text
    assert result.to_dict() == before


def test_write_creates_parents_and_uses_utf8_without_crlf(write_dir: Path) -> None:
    result = run_example()
    destination = write_dir / "nested" / "deeper" / "credit-example.vcd"

    exported = write_vcd(result, destination)

    assert exported == destination
    content = destination.read_bytes()
    assert content == to_vcd(result).encode("utf-8")
    assert b"\r" not in content
    assert content.endswith(b"\n")
    assert not content.startswith(b"\xef\xbb\xbf")
