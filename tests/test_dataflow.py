"""Tests for the inheritable Dataflow base class."""

from __future__ import annotations

from pathlib import Path

import pytest
import simpy

from dataflow_sim import (
    CreditPool,
    CreditReturn,
    Data,
    Dataflow,
    Packet,
    Sender,
    to_vcd,
)


class PassThroughFlow(Dataflow):
    """Small user-defined subclass used to exercise the base class."""

    def __init__(self, items=None, *, env=None, name=None) -> None:
        super().__init__(env=env, name=name)
        self.pool = CreditPool(self.env, 1, name="pool")
        self.sender = Sender(self.env, credits=self.pool, name="sender")
        self.returner = CreditReturn(
            self.env, self.pool, name="returner"
        )
        self._pending = (
            (Data(7, cycles=1, credits=1),) if items is None else items
        )
        self.build_calls = 0

    def build(self):
        self.build_calls += 1
        self.connect(self.sender, self.returner, capacity=1)
        return self._pending


class _EmptyFlow(Dataflow):
    def build(self):
        return ()


class _PoolOnlyFlow(Dataflow):
    def __init__(self) -> None:
        super().__init__()
        self.pool = CreditPool(self.env, 1, name="pool")

    def build(self):
        return ()


class _TwoSendersFlow(Dataflow):
    def __init__(self) -> None:
        super().__init__()
        self.pool = CreditPool(self.env, 2, name="pool")
        self.first = Sender(self.env, credits=self.pool, name="first")
        self.second = Sender(self.env, credits=self.pool, name="second")

    def build(self):
        return ()


class _MismatchedEnvironmentFlow(Dataflow):
    def __init__(self) -> None:
        super().__init__()
        self.pool = CreditPool(self.env, 1, name="pool")
        self.sender = Sender(self.env, credits=self.pool, name="sender")
        self.returner = CreditReturn(
            simpy.Environment(), self.pool, name="returner"
        )

    def build(self):
        return ()


class _BadItemsFlow(PassThroughFlow):
    def __init__(self, value) -> None:
        super().__init__()
        self.value = value

    def build(self):
        self.build_calls += 1
        return self.value


def test_base_requires_subclass_build_implementation() -> None:
    flow = Dataflow()

    assert flow.name == "dataflow"
    assert flow.env.now == 0
    assert flow.components == ()
    assert flow.data_components == ()
    assert flow.intermediate_queues == ()
    assert flow.items == ()
    assert flow.default_output == Path("out/dataflow.vcd")
    assert not flow.built and not flow.started and not flow.has_run

    with pytest.raises(NotImplementedError, match="implement build"):
        flow.start()
    assert not flow.built and not flow.started and not flow.has_run


def test_subclass_declares_components_and_run_builds_it_once() -> None:
    items = (Data(7, cycles=1, credits=1),)
    flow = PassThroughFlow(items)

    assert flow.name == "pass_through_flow"
    assert flow.components == (flow.pool, flow.sender, flow.returner)
    assert flow.data_components == (flow.sender, flow.returner)
    assert flow.intermediate_queues == ()
    assert flow.pool.available == 1
    assert flow.env.now == 0
    assert not flow.built and not flow.started and not flow.has_run
    assert flow.items == ()
    assert flow.sender.items == ()
    assert flow.sender.output_queue is not flow.returner.input_queue

    assert flow.run() is flow
    assert flow.build_calls == 1
    assert flow.built and flow.started and flow.has_run
    assert flow.items == items
    assert flow.sender.items == items
    assert flow.sender.output_queue is flow.returner.input_queue
    assert flow.sender.output_queue.capacity == 1
    assert flow.intermediate_queues == (flow.sender.output_queue,)
    assert flow.returner.output_queue not in flow.intermediate_queues
    assert flow.sender.recorder.output_cycles == (0,)
    assert flow.returner.recorder.input_cycles == (0,)
    assert flow.pool.available == 1
    assert flow.env.now == 0
    first_vcd = flow.to_vcd()

    assert flow.run() is flow
    assert flow.build_calls == 1
    assert flow.to_vcd() == first_vcd
    assert flow.sender.recorder.output_cycles == (0,)
    with pytest.raises(RuntimeError, match="already been started"):
        flow.start()


def test_to_vcd_runs_lazily_and_projects_bound_components() -> None:
    flow = PassThroughFlow()

    assert not flow.built and not flow.has_run
    text = flow.to_vcd()

    assert flow.built and flow.started and flow.has_run
    assert flow.build_calls == 1
    assert flow.env.now == 0
    assert text == to_vcd(flow.components)
    assert text == flow.to_vcd()
    assert "\n" in text and not text.startswith("\ufeff")


def test_write_vcd_uses_default_and_explicit_destinations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.chdir(tmp_path)
    named = PassThroughFlow(items=(), name="lazy_flow")

    default_result = named.write_vcd()
    default_path = tmp_path / "out" / "lazy_flow.vcd"
    assert default_result == named.default_output == Path("out/lazy_flow.vcd")
    assert named.build_calls == 1
    assert named.built and named.started and named.has_run
    assert default_path.is_file()
    assert default_path.read_text(encoding="utf-8") == named.to_vcd()

    other = PassThroughFlow(items=(), name="explicit_flow")
    explicit = tmp_path / "nested" / "chosen.vcd"
    explicit_result = other.write_vcd(explicit)
    assert explicit_result == explicit
    assert explicit.is_file()
    assert explicit.read_text(encoding="utf-8") == other.to_vcd()


def test_start_can_stage_components_before_manual_environment_run() -> None:
    flow = PassThroughFlow()

    assert flow.start() is flow
    assert flow.built and flow.started and not flow.has_run
    assert flow.build_calls == 1
    assert flow.env.now == 0
    with pytest.raises(RuntimeError, match="already been started"):
        flow.start()

    flow.env.run()

    assert flow.env.now == 0
    assert not flow.has_run
    assert flow.run() is flow
    assert flow.has_run
    assert flow.build_calls == 1


@pytest.mark.parametrize(
    "value", ["abc", b"abc", 3, None]
)
def test_build_must_return_a_valid_items_sequence(value) -> None:
    flow = _BadItemsFlow(value)

    with pytest.raises(TypeError, match=r"build\(\) must return"):
        flow.run()
    assert flow.build_calls == 1
    assert not flow.built and not flow.started and not flow.has_run


def test_rejects_missing_or_misplaced_components() -> None:
    with pytest.raises(ValueError, match="at least one component"):
        _EmptyFlow().run()
    with pytest.raises(ValueError, match=r"exactly one Sender \(found 0\)"):
        _PoolOnlyFlow().run()
    with pytest.raises(ValueError, match=r"exactly one Sender \(found 2\)"):
        _TwoSendersFlow().run()
    with pytest.raises(
        ValueError, match="share the Dataflow environment"
    ):
        _MismatchedEnvironmentFlow().run()


def test_rejects_invalid_constructor_arguments() -> None:
    for invalid_name in ("", "   ", "bad name", 3):
        with pytest.raises(ValueError, match="name"):
            PassThroughFlow(name=invalid_name)
    with pytest.raises(TypeError, match="simpy.Environment"):
        PassThroughFlow(env=object())


def test_rejects_components_started_before_build() -> None:
    flow = PassThroughFlow()
    flow.sender.set_items((Data(8, cycles=1, credits=1),))
    flow.sender.start()

    with pytest.raises(
        RuntimeError, match="component 'sender' has already been started"
    ):
        flow.run()
    assert flow.build_calls == 0
    assert not flow.built and not flow.started and not flow.has_run


def test_connect_helper_creates_shared_store_and_validates() -> None:
    flow = PassThroughFlow(items=())

    shared = flow.connect(flow.sender, flow.returner)
    assert isinstance(shared, simpy.Store)
    assert shared is flow.sender.output_queue
    assert shared is flow.returner.input_queue
    assert shared.capacity == float("inf")
    assert flow.intermediate_queues == (shared,)

    bounded = flow.connect(flow.sender, flow.returner, capacity=1)
    assert bounded is flow.sender.output_queue
    assert bounded is flow.returner.input_queue
    assert bounded.capacity == 1
    assert flow.intermediate_queues == (bounded,)

    with pytest.raises(TypeError, match="upstream must be"):
        flow.connect(flow.pool, flow.sender)
    with pytest.raises(TypeError, match="downstream must be"):
        flow.connect(flow.sender, flow.pool)
    for capacity in (0, -1, True, 1.5, "1"):
        with pytest.raises(ValueError, match="capacity"):
            flow.connect(
                flow.sender,
                flow.returner,
                capacity=capacity,  # type: ignore[arg-type]
            )

    flow.start()
    with pytest.raises(RuntimeError, match="cannot connect"):
        flow.connect(flow.sender, flow.returner, capacity=1)


def test_sender_defers_stimulus_until_set_items() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 2, name="pool")
    sender = Sender(env, credits=pool, name="sender")

    assert sender.items == ()
    with pytest.raises(RuntimeError, match="no input sequence configured"):
        sender.start()
    assert not sender.started

    pending = [Data("first")]
    sender.set_items(pending)
    pending.append(Data("ignored"))
    assert sender.items == (Data("first"),)
    sender.start()
    with pytest.raises(RuntimeError, match="already been started"):
        sender.set_items((Data("late"),))
    env.run()

    assert sender.recorder.input_cycles == (0,)
    assert tuple(record.item_name for record in sender.recorder.outputs) == (
        "first",
    )
