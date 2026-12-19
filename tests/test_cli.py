"""Tests for the equal-packet command-line tool and its reusable core."""

from __future__ import annotations

import json

import pytest

from credit_sim import (
    CreditSimulation,
    SimulationConfig,
    run_equal_packet_simulation,
    to_vcd,
)
from credit_sim.cli import DEFAULT_JSON_PATH, DEFAULT_VCD_PATH, main


BASE_ARGUMENTS = (
    "--credits",
    "2",
    "--packet-count",
    "4",
    "--data-service-cycles",
    "1",
    "--data-per-packet",
    "2",
    "--link-delay-cycles",
    "1",
)


def test_core_runs_equal_packets_with_default_store_limits() -> None:
    result = run_equal_packet_simulation(
        credits=2,
        packet_count=4,
        data_service_cycles=1,
        data_per_packet=2,
        link_delay_cycles=1,
    )
    expected = CreditSimulation(
        SimulationConfig(
            packet_sizes=(2, 2, 2, 2),
            initial_credits=2,
            link_delay_cycles=1,
            data_service_cycles=1,
            sender_middle_fifo_capacity=-1,
            middle_output_fifo_capacity=2,
        )
    ).run()

    assert result == expected
    assert [record.packet_id for record in result.sends] == [0, 1, 2, 3]
    assert result.output_bandwidth.busy_cycles == (1, 2, 4, 5, 7, 8, 10, 11)
    assert result.output_bandwidth.idle_cycles == (3, 6, 9)
    assert result.output_bandwidth.utilization == pytest.approx(8 / 11)


def test_core_passes_both_store_capacities_to_the_simulation() -> None:
    result = run_equal_packet_simulation(
        credits=4,
        packet_count=3,
        data_service_cycles=2,
        data_per_packet=2,
        link_delay_cycles=1,
        sender_middle_fifo_capacity=1,
        middle_output_fifo_capacity=1,
    )
    expected = CreditSimulation(
        SimulationConfig(
            packet_sizes=(2, 2, 2),
            initial_credits=4,
            link_delay_cycles=1,
            data_service_cycles=2,
            sender_middle_fifo_capacity=1,
            middle_output_fifo_capacity=1,
        )
    ).run()

    assert result == expected


def test_core_can_export_json_and_vcd_to_nested_destinations(tmp_path) -> None:
    json_path = tmp_path / "nested" / "json" / "result.json"
    vcd_path = tmp_path / "nested" / "vcd" / "waveform.vcd"

    result = run_equal_packet_simulation(
        credits=2,
        packet_count=4,
        data_service_cycles=1,
        data_per_packet=2,
        link_delay_cycles=1,
        json_path=json_path,
        vcd_path=vcd_path,
    )

    assert json.loads(json_path.read_text(encoding="utf-8")) == result.to_dict()
    assert vcd_path.read_text(encoding="utf-8") == to_vcd(result)


def test_core_does_not_create_outputs_when_paths_are_omitted(
    tmp_path, monkeypatch
) -> None:
    monkeypatch.chdir(tmp_path)

    run_equal_packet_simulation(
        credits=2,
        packet_count=1,
        data_service_cycles=1,
        data_per_packet=2,
        link_delay_cycles=0,
    )

    assert list(tmp_path.iterdir()) == []


def test_core_rejects_same_json_and_vcd_destination(tmp_path) -> None:
    destination = tmp_path / "result.out"

    with pytest.raises(ValueError, match="different files"):
        run_equal_packet_simulation(
            credits=2,
            packet_count=1,
            data_service_cycles=1,
            data_per_packet=2,
            link_delay_cycles=0,
            json_path=destination,
            vcd_path=destination,
        )


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"credits": 0}, "credits"),
        ({"packet_count": 0}, "packet_count"),
        ({"data_service_cycles": 0}, "data_service_cycles"),
        ({"data_per_packet": 0}, "data_per_packet"),
        ({"link_delay_cycles": -1}, "link_delay_cycles"),
        ({"sender_middle_fifo_capacity": 0}, "sender_middle_fifo_capacity"),
        ({"middle_output_fifo_capacity": -2}, "middle_output_fifo_capacity"),
        ({"credits": 1}, "greater than or equal"),
    ],
)
def test_core_validates_numeric_inputs(overrides, message) -> None:
    arguments = {
        "credits": 2,
        "packet_count": 1,
        "data_service_cycles": 1,
        "data_per_packet": 2,
        "link_delay_cycles": 0,
    }
    arguments.update(overrides)

    with pytest.raises(ValueError, match=message):
        run_equal_packet_simulation(**arguments)


def test_cli_prints_only_the_utilization_by_default(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)

    exit_code = main(BASE_ARGUMENTS)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.out == "带宽利用率：72.73% (8/11 cycles)\n"
    assert captured.err == ""
    assert list(tmp_path.iterdir()) == []


def test_cli_exports_both_default_paths(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    expected = run_equal_packet_simulation(
        credits=2,
        packet_count=4,
        data_service_cycles=1,
        data_per_packet=2,
        link_delay_cycles=1,
    )

    exit_code = main([*BASE_ARGUMENTS, "--json", "--vcd"])

    assert exit_code == 0
    assert capsys.readouterr().out == "带宽利用率：72.73% (8/11 cycles)\n"
    json_text = (tmp_path / DEFAULT_JSON_PATH).read_text(encoding="utf-8")
    vcd_text = (tmp_path / DEFAULT_VCD_PATH).read_text(encoding="utf-8")
    assert json.loads(json_text) == expected.to_dict()
    assert vcd_text == to_vcd(expected)


def test_cli_exports_both_custom_paths(tmp_path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    json_path = tmp_path / "exports" / "result.json"
    vcd_path = tmp_path / "exports" / "waveform.vcd"
    expected = run_equal_packet_simulation(
        credits=2,
        packet_count=4,
        data_service_cycles=1,
        data_per_packet=2,
        link_delay_cycles=1,
    )

    exit_code = main(
        [*BASE_ARGUMENTS, "--json", str(json_path), "--vcd", str(vcd_path)]
    )

    assert exit_code == 0
    assert "72.73% (8/11 cycles)" in capsys.readouterr().out
    assert json.loads(json_path.read_text(encoding="utf-8")) == expected.to_dict()
    assert vcd_path.read_text(encoding="utf-8") == to_vcd(expected)


@pytest.mark.parametrize(
    ("flag", "written", "absent"),
    [
        ("--json", DEFAULT_JSON_PATH, DEFAULT_VCD_PATH),
        ("--vcd", DEFAULT_VCD_PATH, DEFAULT_JSON_PATH),
    ],
)
def test_cli_exports_only_the_requested_default_format(
    tmp_path, monkeypatch, capsys, flag, written, absent
) -> None:
    monkeypatch.chdir(tmp_path)

    exit_code = main([*BASE_ARGUMENTS, flag])

    assert exit_code == 0
    assert "72.73% (8/11 cycles)" in capsys.readouterr().out
    assert (tmp_path / written).is_file()
    assert not (tmp_path / absent).exists()


def test_cli_rejects_credits_smaller_than_a_packet(capsys) -> None:
    arguments = list(BASE_ARGUMENTS)
    arguments[1] = "1"

    with pytest.raises(SystemExit) as exc_info:
        main(arguments)

    assert exc_info.value.code == 2
    assert "--credits 不能小于 --data-per-packet" in capsys.readouterr().err
