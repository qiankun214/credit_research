"""Tests for the SimpleDataflow subclass and its user-defined topology."""

from __future__ import annotations

from pathlib import Path

import pytest

from dataflow_sim import Dataflow, Packet, Data, carried_credits
from scripts.simple_dataflow import (
    DEFAULT_ITEMS,
    INTERMEDIATE_STORE_CAPACITY,
    TOPOLOGY_NAME,
    SimpleDataflow,
    build_simple_dataflow,
    main,
    run_simple_dataflow,
)


class _TrackingSimpleDataflow(SimpleDataflow):
    """Count build() calls to verify the inherited lifecycle."""

    def __init__(self) -> None:
        super().__init__()
        self.build_calls = 0

    def build(self):
        self.build_calls += 1
        return super().build()


def test_simple_dataflow_declares_components_before_build() -> None:
    flow = SimpleDataflow()

    assert isinstance(flow, Dataflow)
    assert flow.name == TOPOLOGY_NAME == "simple_dataflow"
    assert flow.default_output == Path("out/simple_dataflow.vcd")
    assert (
        flow.sender.name,
        flow.delayer.name,
        flow.expander.name,
        flow.returner.name,
        flow.pool.name,
    ) == (
        "sender",
        "delayer",
        "expander",
        "credit_return",
        "credit_pool",
    )
    assert flow.components == (
        flow.sender,
        flow.delayer,
        flow.expander,
        flow.returner,
        flow.pool,
    )
    assert flow.data_components == (
        flow.sender,
        flow.delayer,
        flow.expander,
        flow.returner,
    )
    assert flow.pool.available == 2
    assert flow.env.now == 0
    assert flow.items == ()
    assert flow.sender.items == ()
    assert not flow.built
    assert not flow.started
    assert not flow.has_run
    assert not any(component.started for component in flow.data_components)
    assert flow.intermediate_queues == ()

    # __init__ only declares components; build() has not wired the links yet.
    assert flow.sender.output_queue is not flow.delayer.input_queue
    assert flow.delayer.output_queue is not flow.expander.input_queue
    assert flow.expander.output_queue is not flow.returner.input_queue


def test_run_calls_build_once_and_connects_capacity_one_stores() -> None:
    flow = _TrackingSimpleDataflow()

    assert flow.run() is flow
    assert flow.build_calls == 1
    assert flow.built and flow.started and flow.has_run
    assert flow.env.now == 6
    assert flow.items == DEFAULT_ITEMS
    assert flow.sender.items == DEFAULT_ITEMS

    sender_to_delayer = flow.sender.output_queue
    delayer_to_expander = flow.delayer.output_queue
    expander_to_returner = flow.expander.output_queue
    assert sender_to_delayer is flow.delayer.input_queue
    assert delayer_to_expander is flow.expander.input_queue
    assert expander_to_returner is flow.returner.input_queue
    assert flow.intermediate_queues == (
        sender_to_delayer,
        delayer_to_expander,
        expander_to_returner,
    )
    assert INTERMEDIATE_STORE_CAPACITY == 1
    assert sender_to_delayer.capacity == 1
    assert delayer_to_expander.capacity == 1
    assert expander_to_returner.capacity == 1
    assert flow.returner.output_queue.capacity == float("inf")

    first_vcd = flow.to_vcd()
    assert flow.run() is flow
    assert flow.build_calls == 1
    assert flow.to_vcd() == first_vcd
    assert flow.sender.recorder.output_cycles == (0, 3)
    with pytest.raises(RuntimeError, match="already been started"):
        flow.start()


def test_simple_dataflow_records_timeline_and_returns_at_expander_output() -> (
    None
):
    flow = SimpleDataflow().run()
    sender = flow.sender
    delayer = flow.delayer
    expander = flow.expander
    returner = flow.returner
    pool = flow.pool

    assert isinstance(flow, Dataflow)
    assert flow.built and flow.started and flow.has_run
    assert flow.items == DEFAULT_ITEMS
    assert sender.items == DEFAULT_ITEMS
    assert sender.recorder.input_cycles == (0, 1)
    assert sender.recorder.output_cycles == (0, 3)
    assert tuple(r.item.id for r in sender.recorder.outputs) == (1, 2)
    assert tuple(
        r.item.name for r in sender.recorder.outputs
    ) == ("1", "2")

    assert delayer.recorder.input_cycles == (0, 3)
    assert delayer.recorder.output_cycles == (2, 5)
    assert tuple(
        r.item.name for r in delayer.recorder.outputs
    ) == ("1", "2")
    assert delayer.recorder.outstanding_history == (
        1,
        1,
        0,
        1,
        1,
        0,
        0,
    )
    assert delayer.outstanding == 0

    assert expander.recorder.input_cycles == (2, 5)
    assert expander.recorder.output_cycles == (3, 5, 6)
    assert tuple(r.item.id for r in expander.recorder.outputs) == (
        11,
        12,
        21,
    )
    assert tuple(
        r.item.name for r in expander.recorder.outputs
    ) == ("1.11", "1.12", "2.21")

    # CreditReturn is the direct consumer of Expander output: every leaf
    # triggers its refund in the same cycle, without an extra timeout.
    assert returner.recorder.input_cycles == (3, 5, 6)
    assert returner.recorder.output_cycles == (3, 5, 6)
    assert tuple(
        (r.cycle, r.item) for r in returner.recorder.inputs
    ) == tuple((r.cycle, r.item) for r in expander.recorder.outputs)
    assert tuple(r.item.id for r in returner.recorder.outputs) == (
        11,
        12,
        21,
    )
    assert tuple(
        r.item.name for r in returner.recorder.outputs
    ) == ("1.11", "1.12", "2.21")
    assert tuple(r.id for r in returner.output_queue.items) == (
        11,
        12,
        21,
    )

    # Sender deducts exactly each Packet's recursively carried Credits: 2 at
    # cycle 0 and 1 at cycle 3 (after cycle 3's refund makes one available).
    assert tuple(
        (r.cycle, r.item.amount) for r in pool.recorder.outputs
    ) == ((0, 2), (3, 1))
    assert sum(r.item.amount for r in pool.recorder.outputs) == sum(
        carried_credits(r.item) for r in sender.recorder.outputs
    )

    # Refunds happen only when Expander emits Data, never on Delayer output.
    assert pool.recorder.input_cycles == expander.recorder.output_cycles == (
        3,
        5,
        6,
    )
    assert tuple(r.item.amount for r in pool.recorder.inputs) == (1, 1, 1)
    assert pool.credit_history == (0, 0, 0, 0, 0, 1, 2)
    assert pool.recorder.credit_history == (0, 0, 0, 0, 0, 1, 2)
    assert pool.recorder.credit_cycles == tuple(range(7))
    assert pool.recorder.credit_names == ("credit_pool",) * 7
    assert pool.available == 2
    assert flow.env.now == 6


def test_simple_dataflow_accepts_custom_items_and_parameters() -> None:
    flow = SimpleDataflow(
        initial_credits=1,
        delay_cycles=3,
        items=(Packet(5, (Data(51, cycles=2, credits=1),), cycles=1),),
    ).run()

    assert flow.env.now == 5
    assert flow.sender.recorder.input_cycles == (0,)
    assert flow.sender.recorder.output_cycles == (0,)
    assert flow.delayer.recorder.input_cycles == (0,)
    assert flow.delayer.recorder.output_cycles == (3,)
    assert flow.expander.recorder.output_cycles == (5,)
    assert flow.returner.recorder.input_cycles == (5,)
    assert flow.returner.recorder.output_cycles == (5,)
    assert flow.pool.available == 1
    assert flow.pool.recorder.credit_history == (0, 0, 0, 0, 0, 1)


def test_simple_dataflow_factories_preserve_class_style() -> None:
    unfinished = build_simple_dataflow(initial_credits=4)
    assert isinstance(unfinished, SimpleDataflow)
    assert not unfinished.built
    assert unfinished.pool.available == 4

    flow = run_simple_dataflow()
    assert isinstance(flow, SimpleDataflow)
    assert flow.started and flow.has_run
    assert flow.env.now == 6
    assert flow.items == DEFAULT_ITEMS
    assert flow.sender.items == DEFAULT_ITEMS
    assert flow.pool.available == 2
    assert not hasattr(flow, "topology")


def test_simple_dataflow_main_exports_vcd(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    destination = tmp_path / "nested" / "simple_dataflow.vcd"

    assert main([str(destination)]) == 0

    text = destination.read_text(encoding="utf-8")
    for scope in (
        "sender",
        "delayer",
        "expander",
        "credit_return",
        "credit_pool",
    ):
        assert f"$scope module {scope} $end" in text
    for variable in ("input.name", "output.name"):
        assert f" {variable} $end" in text
    assert " credit $end" in text
    assert "$var string 1 " in text
    for one_hot in (
        " input.1 $end",
        " output.1.11 $end",
        " output.1.12 $end",
        " output.2.21 $end",
        " output.credit.2 $end",
    ):
        assert one_hot not in text
    for label in ("1.11", "1.12", "2.21", "credit.2"):
        assert f"s{label} " in text
    assert "topology: simple_dataflow" in capsys.readouterr().out
