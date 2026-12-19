"""Tests for the initial-Credit sweep experiment and its CLI."""

from __future__ import annotations

import subprocess
import sys

import pytest

from credit_sim import CreditSimulation, SimulationConfig
from credit_sim.__main__ import main as module_main
from credit_sim.sweep import (
    CreditSweepRow,
    format_sweep_table,
    main,
    sweep_equal_packet_credits,
)


SWEEP_ARGUMENTS = (
    "--packet-count",
    "6",
    "--data-service-cycles",
    "2",
    "--data-per-packet",
    "2",
    "--link-delay-cycles",
    "3",
)


def test_sweep_starts_at_data_per_packet_and_stops_at_first_full_utilization() -> None:
    rows = sweep_equal_packet_credits(
        packet_count=6,
        data_service_cycles=2,
        data_per_packet=2,
        link_delay_cycles=3,
    )

    assert [row.credits for row in rows] == [2, 3, 4]
    assert [row.busy_cycle_count for row in rows] == [24, 24, 24]
    assert [row.total_cycles for row in rows] == [39, 29, 24]
    assert rows[0].utilization == pytest.approx(24 / 39)
    assert rows[1].utilization == pytest.approx(24 / 29)
    assert rows[2].utilization == 1.0


def test_sweep_stops_immediately_when_the_first_credit_is_enough() -> None:
    rows = sweep_equal_packet_credits(
        packet_count=1,
        data_service_cycles=2,
        data_per_packet=3,
        link_delay_cycles=4,
        sender_middle_fifo_capacity=-1,
        middle_output_fifo_capacity=-1,
    )

    assert rows == (
        CreditSweepRow(
            credits=3,
            utilization=1.0,
            busy_cycle_count=6,
            total_cycles=6,
        ),
    )


def test_sweep_matches_individual_simulations_and_passes_store_capacities() -> None:
    arguments = {
        "packet_count": 3,
        "data_service_cycles": 1,
        "data_per_packet": 1,
        "link_delay_cycles": 2,
        "sender_middle_fifo_capacity": 1,
        "middle_output_fifo_capacity": -1,
    }

    rows = sweep_equal_packet_credits(**arguments)

    assert [row.credits for row in rows] == [1, 2, 3]
    assert (rows[-1].busy_cycle_count, rows[-1].total_cycles) == (3, 3)
    assert rows[-1].utilization == 1.0
    for row in rows:
        result = CreditSimulation(
            SimulationConfig(
                packet_sizes=(1, 1, 1),
                initial_credits=row.credits,
                link_delay_cycles=2,
                data_service_cycles=1,
                sender_middle_fifo_capacity=1,
                middle_output_fifo_capacity=-1,
            )
        ).run()
        report = result.output_bandwidth
        assert row.busy_cycle_count == report.busy_cycle_count
        assert row.total_cycles == report.total_cycles
        assert row.utilization == report.utilization


def test_sweep_reports_all_useful_credits_when_full_utilization_is_unreachable() -> None:
    rows = sweep_equal_packet_credits(
        packet_count=4,
        data_service_cycles=1,
        data_per_packet=1,
        link_delay_cycles=3,
        sender_middle_fifo_capacity=1,
        middle_output_fifo_capacity=-1,
    )

    assert [row.credits for row in rows] == [1, 2, 3, 4]
    assert [row.busy_cycle_count for row in rows] == [4, 4, 4, 4]
    assert [row.total_cycles for row in rows] == [13, 6, 5, 5]
    assert max(row.utilization for row in rows) < 1.0


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"packet_count": 0}, "packet_count"),
        ({"data_service_cycles": 0}, "data_service_cycles"),
        ({"data_per_packet": 0}, "data_per_packet"),
        ({"link_delay_cycles": -1}, "link_delay_cycles"),
        ({"sender_middle_fifo_capacity": 0}, "sender_middle_fifo_capacity"),
        ({"middle_output_fifo_capacity": -2}, "middle_output_fifo_capacity"),
    ],
)
def test_sweep_core_validates_numeric_inputs(overrides, message) -> None:
    arguments = {
        "packet_count": 1,
        "data_service_cycles": 1,
        "data_per_packet": 2,
        "link_delay_cycles": 0,
    }
    arguments.update(overrides)

    with pytest.raises(ValueError, match=message):
        sweep_equal_packet_credits(**arguments)


def test_format_sweep_table_aligns_all_columns() -> None:
    rows = (
        CreditSweepRow(2, 24 / 39, 24, 39),
        CreditSweepRow(3, 24 / 29, 24, 29),
        CreditSweepRow(4, 1.0, 24, 24),
    )

    assert format_sweep_table(rows) == (
        "Credit | Bandwidth utilization | Busy/Total cycles\n"
        "-------+-----------------------+------------------\n"
        "     2 |                61.54% |             24/39\n"
        "     3 |                82.76% |             24/29\n"
        "     4 |               100.00% |             24/24"
    )


def test_cli_prints_table_until_full_utilization_without_writing_files(
    tmp_path, monkeypatch, capsys
) -> None:
    monkeypatch.chdir(tmp_path)

    exit_code = main(SWEEP_ARGUMENTS)

    captured = capsys.readouterr()
    assert exit_code == 0
    assert captured.err == ""
    assert captured.out == (
        "Credit | Bandwidth utilization | Busy/Total cycles\n"
        "-------+-----------------------+------------------\n"
        "     2 |                61.54% |             24/39\n"
        "     3 |                82.76% |             24/29\n"
        "     4 |               100.00% |             24/24\n"
    )
    assert list(tmp_path.iterdir()) == []


def test_cli_reports_unreachable_full_utilization_with_nonzero_exit(
    capsys,
) -> None:
    exit_code = main(
        [
            "--packet-count",
            "4",
            "--data-service-cycles",
            "1",
            "--data-per-packet",
            "1",
            "--link-delay-cycles",
            "3",
            "--sender-middle-fifo-capacity",
            "1",
        ]
    )

    captured = capsys.readouterr()
    assert exit_code == 1
    assert captured.out == (
        "Credit | Bandwidth utilization | Busy/Total cycles\n"
        "-------+-----------------------+------------------\n"
        "     1 |                30.77% |              4/13\n"
        "     2 |                66.67% |               4/6\n"
        "     3 |                80.00% |               4/5\n"
        "     4 |                80.00% |               4/5\n"
    )
    assert captured.err == (
        "未达到 100% 带宽利用率；Credit 已遍历到 4（总 Data 数），"
        "最高利用率为 80.00%。\n"
    )


def test_main_dispatches_sweep_subcommand_and_keeps_single_run_entry(capsys) -> None:
    assert module_main(["sweep", *SWEEP_ARGUMENTS]) == 0
    sweep_output = capsys.readouterr()
    assert sweep_output.out.startswith("Credit | Bandwidth utilization")
    assert sweep_output.err == ""

    assert (
        module_main(
            [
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
            ]
        )
        == 0
    )
    single_output = capsys.readouterr()
    assert single_output.out == "带宽利用率：72.73% (8/11 cycles)\n"
    assert single_output.err == ""


def test_module_entrypoint_runs_without_runpy_warning() -> None:
    completed = subprocess.run(
        [
            sys.executable,
            "-X",
            "utf8",
            "-W",
            "error",
            "-m",
            "credit_sim.sweep",
            *SWEEP_ARGUMENTS,
        ],
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )

    assert completed.returncode == 0, completed.stderr
    assert completed.stderr == ""
    assert completed.stdout == (
        "Credit | Bandwidth utilization | Busy/Total cycles\n"
        "-------+-----------------------+------------------\n"
        "     2 |                61.54% |             24/39\n"
        "     3 |                82.76% |             24/29\n"
        "     4 |               100.00% |             24/24\n"
    )
