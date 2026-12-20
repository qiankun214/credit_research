"""Tests for the generic dataflow_sim components."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import pytest
import simpy

from credit_sim.credit import CreditPool as CreditSimCreditPool
from dataflow_sim import (
    Credit,
    CreditPool,
    CreditReturn,
    Data,
    Delayer,
    Expander,
    Packet,
    Record,
    Recoder,
    Recorder,
    Sender,
    carried_credits,
)


# ---------------------------------------------------------------------------
# Data structures and Recorder
# ---------------------------------------------------------------------------


def test_entities_and_carried_credits() -> None:
    leaf = Data(1, cycles=3, credits=2)
    nested = Packet(
        "nested",
        (Data("a", credits=1), Data("b", credits=4)),
        cycles=2,
    )
    root = Packet("root", [nested, leaf], cycles=7)

    assert leaf.id == 1
    assert leaf.cycles == 3
    assert leaf.credits == 2
    assert nested.credits == 5
    assert root.credits == 7
    assert isinstance(root.children, tuple)
    assert root.children == (nested, leaf)
    assert Packet("empty").credits == 0
    assert Credit().amount == 1
    assert Credit(3).credits == 3
    assert leaf.name == "1"
    assert nested.name == "nested"
    assert root.name == "root"
    assert Credit().name == "credit.1"
    assert carried_credits(leaf) == 2
    assert carried_credits(nested) == 5
    assert carried_credits(Credit(4)) == 4


def test_packet_generates_hierarchical_names_for_its_children() -> None:
    leaf = Data("C")
    middle = Packet("B", (leaf,))
    top = Packet("A", (middle, Data("D")))

    assert top.name == "A"
    assert [child.name for child in top.children] == ["A.B", "A.D"]
    assert top.children[0].children[0].name == "A.B.C"
    assert leaf.name == "C"
    assert middle.children[0].id == "C"
    assert top == Packet("A", (Packet("B", (Data("C"),)), Data("D")))
    assert top.children[0].name == "A.B"


def test_structure_names_are_non_empty_strings_without_whitespace() -> None:
    assert Data(1, name="custom").name == "custom"
    assert Packet("root", name="renamed").name == "renamed"
    with pytest.raises(ValueError, match="non-empty"):
        Data("")
    with pytest.raises(ValueError, match="non-empty"):
        Packet("")
    with pytest.raises(ValueError, match="whitespace"):
        Data(1, name="bad name")
    with pytest.raises(ValueError, match="whitespace"):
        Packet("root", (Data("bad child"),))


def test_entities_are_frozen() -> None:
    leaf = Data(1)
    with pytest.raises(FrozenInstanceError):
        leaf.cycles = 2  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        leaf.credits = 2  # type: ignore[misc]
    packet = Packet("p")
    with pytest.raises(FrozenInstanceError):
        packet.cycles = 2  # type: ignore[misc]
    credit = Credit(1)
    with pytest.raises(FrozenInstanceError):
        credit.amount = 2  # type: ignore[misc]
    with pytest.raises(FrozenInstanceError):
        leaf.name = "renamed"  # type: ignore[misc]


@pytest.mark.parametrize("cycles", [0, -1, True, 1.5, "1"])
def test_cycles_must_be_a_positive_integer(cycles: object) -> None:
    with pytest.raises(ValueError, match="cycles"):
        Data(1, cycles=cycles)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="cycles"):
        Packet(1, cycles=cycles)  # type: ignore[arg-type]


@pytest.mark.parametrize("credits", [-1, True, 1.5, "1"])
def test_credit_amounts_must_be_non_negative_integers(credits: object) -> None:
    with pytest.raises(ValueError, match="credit amounts"):
        Data(1, credits=credits)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="credit amounts"):
        Credit(amount=credits)  # type: ignore[arg-type]


def test_packet_children_must_be_packet_or_data() -> None:
    with pytest.raises(TypeError, match="Packet children"):
        Packet("p", (Credit(1),))  # type: ignore[arg-type]
    with pytest.raises(TypeError, match="Packet children"):
        Packet("p", ([],))  # type: ignore[arg-type]


def test_carried_credits_rejects_missing_or_invalid_value() -> None:
    with pytest.raises(TypeError, match="credits"):
        carried_credits(object())
    with pytest.raises(TypeError, match="credits"):
        carried_credits(type("Bad", (), {"credits": -1})())


def test_recoder_alias_and_separate_input_output_records() -> None:
    assert Recoder is Recorder
    recorder = Recoder("sender")
    first = Data(1)
    second = Data(2)

    recorder.record_input(3, first)
    recorder.record_input(4, second)
    recorder.record_output(5, first)

    assert recorder.name == "sender"
    assert recorder.inputs == (
        Record(cycle=3, item=first, name="sender"),
        Record(cycle=4, item=second, name="sender"),
    )
    assert recorder.outputs == (
        Record(cycle=5, item=first, name="sender"),
    )
    assert recorder.input_cycles == (3, 4)
    assert recorder.output_cycles == (5,)
    assert recorder.input_names == ("sender", "sender")
    assert recorder.output_names == ("sender",)
    assert tuple(record.item_name for record in recorder.inputs) == (
        "1",
        "2",
    )
    assert recorder.outputs[0].item_name == "1"

    recorder.clear()
    assert recorder.inputs == ()
    assert recorder.outputs == ()
    assert recorder.input_cycles == ()
    assert recorder.output_cycles == ()


def test_recorder_record_name_can_be_overridden_per_call() -> None:
    recorder = Recorder("base")
    item = Data(1)

    recorder.record_input(0, item)
    recorder.record_input(1, item, name="override")
    recorder.record_output(2, item, name="out")

    assert recorder.inputs == (
        Record(cycle=0, item=item, name="base"),
        Record(cycle=1, item=item, name="override"),
    )
    assert recorder.outputs == (Record(cycle=2, item=item, name="out"),)
    assert recorder.input_names == ("base", "override")
    assert recorder.output_names == ("out",)
    assert tuple(record.item_name for record in recorder.inputs) == (
        "1",
        "1",
    )


def test_recorder_outstanding_timeline_fills_and_replaces_cycles() -> None:
    recorder = Recorder("base")
    assert recorder.outstanding == ()
    assert recorder.outstanding_history == ()

    recorder.record_outstanding(2, 3)
    recorder.record_outstanding(2, 1, name="override")
    recorder.record_outstanding(4, 2)

    assert recorder.outstanding_history == (0, 0, 1, 1, 2)
    assert recorder.outstanding_cycles == (0, 1, 2, 3, 4)
    assert recorder.outstanding_names == (
        "base",
        "base",
        "override",
        "override",
        "base",
    )
    assert recorder.outstanding_records == (
        Record(0, 0, "base"),
        Record(1, 0, "base"),
        Record(2, 1, "override"),
        Record(3, 1, "override"),
        Record(4, 2, "base"),
    )
    assert recorder.outstanding == recorder.outstanding_records
    assert recorder.inputs == ()
    assert recorder.outputs == ()
    assert all(record.item_name is None for record in recorder.outstanding)

    recorder.clear()
    assert recorder.outstanding == ()
    assert recorder.outstanding_history == ()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"cycle": -1, "value": 0},
        {"cycle": True, "value": 0},
        {"cycle": 1.0, "value": 0},
        {"cycle": "1", "value": 0},
        {"cycle": 0, "value": -1},
        {"cycle": 0, "value": True},
        {"cycle": 0, "value": 1.5},
        {"cycle": 0, "value": "1"},
    ],
)
def test_recorder_outstanding_rejects_invalid_samples(
    kwargs: dict[str, object],
) -> None:
    recorder = Recorder("base")
    with pytest.raises(ValueError, match="outstanding"):
        recorder.record_outstanding(**kwargs)  # type: ignore[arg-type]
    assert recorder.outstanding == ()


def test_recorder_credit_timeline_fills_and_replaces_cycles() -> None:
    recorder = Recorder("credit_pool")
    assert recorder.credits == ()
    assert recorder.credit_history == ()

    recorder.record_credit(2, 3)
    recorder.record_credit(2, 1, name="override")
    recorder.record_credit(4, 2)

    assert recorder.credit_history == (0, 0, 1, 1, 2)
    assert recorder.credit_cycles == (0, 1, 2, 3, 4)
    assert recorder.credit_names == (
        "credit_pool",
        "credit_pool",
        "override",
        "override",
        "credit_pool",
    )
    assert recorder.credit_records == (
        Record(0, 0, "credit_pool"),
        Record(1, 0, "credit_pool"),
        Record(2, 1, "override"),
        Record(3, 1, "override"),
        Record(4, 2, "credit_pool"),
    )
    assert recorder.credits == recorder.credit_records
    assert recorder.inputs == ()
    assert recorder.outputs == ()
    assert recorder.outstanding == ()

    recorder.clear()
    assert recorder.credits == ()
    assert recorder.credit_history == ()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"cycle": -1, "value": 0},
        {"cycle": True, "value": 0},
        {"cycle": 1.0, "value": 0},
        {"cycle": "1", "value": 0},
        {"cycle": 0, "value": -1},
        {"cycle": 0, "value": True},
        {"cycle": 0, "value": 1.5},
        {"cycle": 0, "value": "1"},
    ],
)
def test_recorder_credit_rejects_invalid_samples(
    kwargs: dict[str, object],
) -> None:
    recorder = Recorder("credit_pool")
    with pytest.raises(ValueError, match="credit"):
        recorder.record_credit(**kwargs)  # type: ignore[arg-type]
    assert recorder.credits == ()


# ---------------------------------------------------------------------------
# Sender
# ---------------------------------------------------------------------------


def test_sender_emits_one_item_per_cycle_when_credits_allow() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 10, name="credit_pool")
    items = (
        Data(0, cycles=3, credits=1),
        Packet(
            "p",
            (Data("a", credits=1), Data("b", credits=1)),
        ),
        Data(2, credits=1),
    )
    sender = Sender(env, items, pool, name="sender")

    assert sender.started is False
    process = sender.start()
    assert isinstance(process, simpy.Process)
    assert sender.started is True
    assert sender.recoder is sender.recorder
    env.run()

    assert sender.recorder.input_cycles == (0, 1, 2)
    assert sender.recorder.output_cycles == (0, 1, 2)
    assert tuple(r.item for r in sender.recorder.inputs) == items
    assert tuple(r.item for r in sender.recorder.outputs) == items
    assert pool.recorder.output_cycles == (0, 1, 2)
    assert tuple(r.item.amount for r in pool.recorder.outputs) == (1, 2, 1)
    assert pool.recorder.inputs == ()
    assert pool.available == 6

    with pytest.raises(RuntimeError, match="already been started"):
        sender.start()


def test_sender_waits_for_credit_then_emits_without_rerecording_input() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 2, name="credit_pool")
    items = (Data(1, credits=2), Data(2, credits=1))
    sender = Sender(env, items, pool, name="sender")

    def releaser():
        yield env.timeout(5)
        yield pool.release(1)

    env.process(releaser())
    sender.start()
    env.run()

    assert sender.recorder.input_cycles == (0, 1)
    assert sender.recorder.output_cycles == (0, 5)
    assert tuple(r.item for r in sender.recorder.outputs) == items
    assert pool.recorder.output_cycles == (0, 5)
    assert tuple(r.item.amount for r in pool.recorder.outputs) == (2, 1)
    assert pool.recorder.inputs == (
        Record(5, Credit(1), name="credit_pool"),
    )
    assert pool.available == 0


def test_sender_output_record_waits_for_output_fifo_space() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 5, name="credit_pool")
    out_q: simpy.Store = simpy.Store(env, capacity=1)
    blocker = Data("blocker", credits=0)
    out_q.put(blocker)
    items = (Data(1, credits=1), Data(2, credits=1))
    sender = Sender(
        env, items, pool, name="sender", output_queue=out_q
    )
    taken: list[tuple[int, Data]] = []

    def consumer():
        yield env.timeout(4)
        item = yield out_q.get()
        taken.append((int(env.now), item))
        yield env.timeout(2)
        item = yield out_q.get()
        taken.append((int(env.now), item))

    env.process(consumer())
    sender.start()
    env.run()

    assert sender.recorder.input_cycles == (0, 5)
    assert sender.recorder.output_cycles == (4, 6)
    assert tuple(r.item for r in sender.recorder.outputs) == items
    assert taken == [(4, blocker), (6, items[0])]
    assert list(out_q.items) == [items[1]]
    assert pool.recorder.output_cycles == (0, 5)


def test_sender_emits_zero_credit_structures_without_acquiring() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 1, name="credit_pool")
    items = (Packet("empty"), Data("free", credits=0))
    sender = Sender(env, items, pool, name="sender")
    sender.start()
    env.run()

    assert sender.recorder.input_cycles == (0, 1)
    assert sender.recorder.output_cycles == (0, 1)
    assert tuple(r.item for r in sender.recorder.outputs) == items
    assert pool.recorder.outputs == ()
    assert pool.recorder.inputs == ()
    assert pool.available == 1


# ---------------------------------------------------------------------------
# Delayer
# ---------------------------------------------------------------------------


def test_delayer_delays_each_item_and_forwards_in_order() -> None:
    env = simpy.Environment()
    delayer = Delayer(env, 5, name="delayer")
    items = tuple(Data(i, credits=0) for i in range(3))
    delayer.start()

    def feed():
        for item in items:
            yield delayer.input_queue.put(item)
            yield env.timeout(1)

    env.process(feed())
    env.run()

    assert delayer.recorder.input_cycles == (0, 1, 2)
    assert delayer.recorder.output_cycles == (5, 6, 7)
    assert tuple(r.item for r in delayer.recorder.outputs) == items
    assert delayer.outstanding_limit is None
    assert delayer.outstanding == 0
    assert delayer.recorder.outstanding_history == (1, 2, 3, 3, 3, 2, 1, 0)
    assert delayer.recorder.outstanding_cycles == tuple(range(8))
    assert delayer.recorder.outstanding_names == ("delayer",) * 8
    assert tuple(
        record.item for record in delayer.recorder.outstanding
    ) == (1, 2, 3, 3, 3, 2, 1, 0)


def test_delayer_outstanding_history_covers_idle_and_unchanged_cycles() -> None:
    env = simpy.Environment()
    delayer = Delayer(env, 2, name="delayer")
    item = Data(0, credits=0)

    def feed_later():
        yield env.timeout(2)
        yield delayer.input_queue.put(item)

    def wait_for_tail():
        yield env.timeout(7)

    delayer.start()
    env.process(feed_later())
    env.process(wait_for_tail())
    env.run()

    assert env.now == 7
    assert delayer.recorder.input_cycles == (2,)
    assert delayer.recorder.output_cycles == (4,)
    assert delayer.recorder.outstanding_history == (
        0,
        0,
        1,
        1,
        0,
        0,
        0,
        0,
    )
    assert delayer.recorder.outstanding_cycles == tuple(range(8))
    assert delayer.recorder.outstanding_names == ("delayer",) * 8


def test_delayer_outstanding_records_use_component_name() -> None:
    env = simpy.Environment()
    injected = Recorder("external")
    delayer = Delayer(env, 1, name="stage", recorder=injected)
    delayer.input_queue.put(Data(0, credits=0))
    delayer.start()
    env.run()

    assert delayer.recorder is injected
    assert injected.outstanding_history == (1, 0)
    assert injected.outstanding_names == ("stage", "stage")


def test_delayer_input_spacing_uses_each_inputs_cycles_field() -> None:
    env = simpy.Environment()
    delayer = Delayer(env, 0, name="delayer")
    items = (
        Data(0, cycles=3, credits=0),
        Data(1, cycles=1, credits=0),
        Data(2, cycles=2, credits=0),
        Data(3, cycles=1, credits=0),
    )
    for item in items:
        delayer.input_queue.put(item)
    delayer.start()
    env.run()

    assert delayer.recorder.input_cycles == (0, 3, 4, 6)
    assert delayer.recorder.output_cycles == (0, 3, 4, 6)
    assert tuple(r.item for r in delayer.recorder.outputs) == items


def test_delayer_passes_any_structure_unchanged_with_default_interval() -> None:
    class Opaque:
        pass

    env = simpy.Environment()
    delayer = Delayer(env, 2, name="delayer")
    opaque = Opaque()
    items = (
        Packet("p", (Data("c", credits=1),), cycles=2),
        Data("d", cycles=3, credits=2),
        Credit(4),
        opaque,
    )
    for item in items:
        delayer.input_queue.put(item)
    delayer.start()
    env.run()

    # Packet cycles=2, Data cycles=3, Credit defaults to 1, opaque defaults to 1.
    assert delayer.recorder.input_cycles == (0, 2, 5, 6)
    assert delayer.recorder.output_cycles == (2, 4, 7, 8)
    outputs = [r.item for r in delayer.recorder.outputs]
    assert len(outputs) == len(items)
    assert all(output is item for output, item in zip(outputs, items))


def test_delayer_interval_getter_supports_custom_objects() -> None:
    class Chunk:
        def __init__(self, name: str, spacing: int) -> None:
            self.name = name
            self.spacing = spacing

    env = simpy.Environment()
    chunks = (Chunk("a", 3), Chunk("b", 1))
    delayer = Delayer(
        env, 1, name="delayer", interval_getter=lambda item: item.spacing
    )
    for chunk in chunks:
        delayer.input_queue.put(chunk)
    delayer.start()
    env.run()

    assert delayer.recorder.input_cycles == (0, 3)
    assert delayer.recorder.output_cycles == (1, 4)
    assert tuple(r.item for r in delayer.recorder.outputs) == chunks


def test_delayer_refund_path_is_independent_of_delay_and_blocked_output() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 1, name="credit_pool")
    blocked: simpy.Store = simpy.Store(env, capacity=1)
    blocked.put(Data("blocker", credits=0))
    items = (Data(1, credits=1), Data(2, credits=1))
    sender = Sender(env, items, pool, name="sender")
    delayer = Delayer(
        env,
        10,
        name="delayer",
        credits=pool,
        refund_delay_cycles=2,
        input_queue=sender.output_queue,
        output_queue=blocked,
    )
    sender.start()
    delayer.start()
    env.run()

    assert sender.recorder.input_cycles == (0, 1)
    assert sender.recorder.output_cycles == (0, 2)
    assert delayer.recorder.input_cycles == (0, 2)
    assert delayer.recorder.output_cycles == ()
    assert pool.recorder.inputs == (
        Record(2, Credit(1), name="credit_pool"),
        Record(4, Credit(1), name="credit_pool"),
    )
    assert pool.recorder.output_cycles == (0, 2)
    assert pool.available == 1
    assert list(blocked.items) == [Data("blocker", credits=0)]


def test_delayer_supports_custom_refund_amount_and_delay() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 5, name="credit_pool")

    def drain():
        yield pool.acquire(5)

    env.process(drain())
    items = (Data(1, credits=1), Data(2, credits=2))
    delayer = Delayer(
        env,
        3,
        name="delayer",
        credits=pool,
        refund_delay_cycles=1,
        refund_amount=lambda item: 4 - item.credits,
    )
    for item in items:
        delayer.input_queue.put(item)
    delayer.start()
    env.run()

    assert delayer.recorder.input_cycles == (0, 1)
    assert delayer.recorder.output_cycles == (3, 4)
    assert pool.recorder.inputs == (
        Record(1, Credit(3), name="credit_pool"),
        Record(2, Credit(2), name="credit_pool"),
    )
    assert pool.recorder.outputs == (
        Record(0, Credit(5), name="credit_pool"),
    )
    assert pool.available == 5


def test_delayer_default_refund_uses_packet_carried_credits() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 3, name="credit_pool")

    def drain():
        yield pool.acquire(3)

    env.process(drain())
    packet = Packet(
        "p",
        (Data(1, credits=1), Data(2, credits=2)),
        cycles=1,
    )
    delayer = Delayer(env, 2, name="delayer", credits=pool)
    delayer.input_queue.put(packet)
    delayer.start()
    env.run()

    assert delayer.recorder.input_cycles == (0,)
    assert delayer.recorder.output_cycles == (2,)
    assert delayer.recorder.outputs[0].item is packet
    assert pool.recorder.inputs == (
        Record(0, Credit(3), name="credit_pool"),
    )
    assert pool.available == 3


def test_delayer_outstanding_limit_blocks_receiving_until_output() -> None:
    env = simpy.Environment()
    delayer = Delayer(env, 3, name="delayer", outstanding_limit=2)
    items = tuple(Data(i, cycles=1, credits=0) for i in range(5))
    for item in items:
        delayer.input_queue.put(item)
    delayer.start()

    env.run(until=1.5)
    assert delayer.outstanding_limit == 2
    assert delayer.outstanding == 2
    assert delayer.recorder.input_cycles == (0, 1)
    assert delayer.recorder.output_cycles == ()
    assert delayer.recorder.outstanding_history == (1, 2)

    env.run()
    assert delayer.outstanding == 0
    assert delayer.recorder.input_cycles == (0, 1, 3, 4, 6)
    assert delayer.recorder.output_cycles == (3, 4, 6, 7, 9)
    assert delayer.recorder.outstanding_history == (
        1,
        2,
        2,
        2,
        2,
        2,
        2,
        1,
        1,
        0,
    )
    assert tuple(r.item for r in delayer.recorder.outputs) == items


def test_delayer_outstanding_limit_includes_blocked_output() -> None:
    env = simpy.Environment()
    blocked: simpy.Store = simpy.Store(env, capacity=1)
    blocker = Data("blocker", credits=0)
    blocked.put(blocker)
    items = tuple(Data(i, cycles=1, credits=0) for i in range(3))
    delayer = Delayer(
        env,
        0,
        name="delayer",
        outstanding_limit=1,
        output_queue=blocked,
    )
    for item in items:
        delayer.input_queue.put(item)
    taken: list[tuple[int, Data]] = []

    def consumer():
        yield env.timeout(4)
        item = yield blocked.get()
        taken.append((int(env.now), item))
        for _ in items:
            item = yield blocked.get()
            taken.append((int(env.now), item))

    env.process(consumer())
    delayer.start()
    env.run(until=3.5)
    assert delayer.outstanding == 1
    assert delayer.recorder.input_cycles == (0,)
    assert delayer.recorder.output_cycles == ()
    assert delayer.recorder.outstanding_history == (1, 1, 1, 1)

    env.run()
    assert delayer.outstanding == 0
    assert delayer.recorder.input_cycles == (0, 4, 5)
    assert delayer.recorder.output_cycles == (4, 5, 6)
    assert delayer.recorder.outstanding_history == (1, 1, 1, 1, 1, 1, 0)
    assert taken == [
        (4, blocker),
        (4, items[0]),
        (5, items[1]),
        (6, items[2]),
    ]


def test_delayer_outstanding_limit_does_not_delay_refunds() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 2, name="credit_pool")

    def drain():
        yield pool.acquire(2)

    env.process(drain())
    items = (Data(1, cycles=1, credits=1), Data(2, cycles=1, credits=1))
    delayer = Delayer(
        env,
        10,
        name="delayer",
        credits=pool,
        outstanding_limit=1,
        refund_delay_cycles=2,
    )
    for item in items:
        delayer.input_queue.put(item)
    delayer.start()
    env.run()

    assert delayer.recorder.input_cycles == (0, 10)
    assert delayer.recorder.output_cycles == (10, 20)
    assert delayer.outstanding == 0
    assert delayer.recorder.outstanding_history == (1,) * 20 + (0,)
    assert pool.recorder.inputs == (
        Record(2, Credit(1), name="credit_pool"),
        Record(12, Credit(1), name="credit_pool"),
    )
    assert pool.available == 2


@pytest.mark.parametrize("limit", [0, -1, True, 1.5, "1"])
def test_delayer_rejects_invalid_outstanding_limit(limit: object) -> None:
    env = simpy.Environment()
    with pytest.raises(ValueError, match="outstanding_limit"):
        Delayer(
            env,
            1,
            name="delayer",
            outstanding_limit=limit,  # type: ignore[arg-type]
        )


def test_delayer_rejects_invalid_configuration() -> None:
    env = simpy.Environment()
    with pytest.raises(ValueError, match="delay_cycles"):
        Delayer(env, -1, name="delayer")
    with pytest.raises(ValueError, match="refund settings require a CreditPool"):
        Delayer(env, 1, name="delayer", refund_amount=1)
    with pytest.raises(ValueError, match="refund settings require a CreditPool"):
        Delayer(env, 1, name="delayer", refund_delay_cycles=1)
    pool = CreditPool(env, 1, name="credit_pool")
    with pytest.raises(ValueError, match="refund_delay_cycles"):
        Delayer(
            env, 1, name="delayer", credits=pool, refund_delay_cycles=-1
        )
    with pytest.raises(ValueError, match="refund_amount"):
        Delayer(env, 1, name="delayer", credits=pool, refund_amount=-1)
    with pytest.raises(ValueError, match="refund_amount"):
        Delayer(env, 1, name="delayer", credits=pool, refund_amount=True)


# ---------------------------------------------------------------------------
# Expander
# ---------------------------------------------------------------------------


def test_expander_one_level_emits_direct_children_with_their_cycles() -> None:
    env = simpy.Environment()
    expander = Expander(env, name="expander", recursive=False)
    sub = Packet("sub", (Data("x", cycles=1),), cycles=5)
    root = Packet(
        "root",
        (Data("a", cycles=2), sub, Data("c", cycles=1)),
        cycles=99,
    )
    expander.input_queue.put(root)
    expander.start()
    env.run()

    # The top-level Packet's own cycles is not an output cost of this layer.
    assert expander.recorder.input_cycles == (0,)
    assert expander.recorder.output_cycles == (2, 7, 8)
    assert tuple(r.item for r in expander.recorder.outputs) == root.children
    assert expander.recorder.outputs[1].item is root.children[1]
    assert tuple(
        record.item.name for record in expander.recorder.outputs
    ) == ("root.a", "root.sub", "root.c")


def test_expander_recursive_flattens_nested_packets_depth_first() -> None:
    env = simpy.Environment()
    expander = Expander(env, name="expander")
    root = Packet(
        "root",
        (
            Data("A", cycles=2),
            Packet(
                "B",
                (Data("B0", cycles=1), Data("B1", cycles=3)),
                cycles=4,
            ),
            Data("C", cycles=1),
        ),
        cycles=1,
    )
    expander.input_queue.put(root)
    expander.start()
    env.run()

    assert expander.recorder.input_cycles == (0,)
    assert expander.recorder.output_cycles == (2, 7, 10, 11)
    outputs = tuple(r.item for r in expander.recorder.outputs)
    assert all(isinstance(item, Data) for item in outputs)
    assert tuple(item.id for item in outputs) == ("A", "B0", "B1", "C")
    assert tuple(item.name for item in outputs) == (
        "root.A",
        "root.B.B0",
        "root.B.B1",
        "root.C",
    )


def test_expander_backpressure_delays_output_and_recorded_cycle() -> None:
    env = simpy.Environment()
    out_q: simpy.Store = simpy.Store(env, capacity=1)
    blocker = Data("blocker", credits=0)
    out_q.put(blocker)
    first = Data("first", cycles=1, credits=0)
    second = Data("second", cycles=1, credits=0)
    root = Packet("root", (first, second), cycles=1)
    expander = Expander(env, name="expander", output_queue=out_q)
    expander.input_queue.put(root)
    taken: list[tuple[int, Data]] = []

    def consumer():
        yield env.timeout(5)
        item = yield out_q.get()
        taken.append((int(env.now), item))
        yield env.timeout(2)
        item = yield out_q.get()
        taken.append((int(env.now), item))

    env.process(consumer())
    expander.start()
    env.run()

    assert expander.recorder.input_cycles == (0,)
    assert expander.recorder.output_cycles == (5, 7)
    assert tuple(r.item for r in expander.recorder.outputs) == (first, second)
    assert taken == [(5, blocker), (7, first)]
    assert list(out_q.items) == [second]


def test_expander_rejects_non_packet_input() -> None:
    env = simpy.Environment()
    expander = Expander(env, name="expander")
    expander.input_queue.put(Data(1))
    expander.start()
    with pytest.raises(TypeError, match="Expander expects Packet input"):
        env.run()


# ---------------------------------------------------------------------------
# CreditPool wrapper
# ---------------------------------------------------------------------------


def test_credit_pool_reuses_credit_sim_semantics_and_records_balance() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 2, name="credit_pool")

    assert isinstance(pool, CreditSimCreditPool)
    assert pool.available == 2
    assert pool.credit_history == (2,)
    assert pool.recoder is pool.recorder

    def scenario():
        yield env.timeout(1)
        yield pool.acquire(2)
        yield env.timeout(2)
        yield pool.release(1)

    env.process(scenario())
    env.run()

    assert pool.available == 1
    assert pool.credit_history == (2, 0, 0, 1)
    assert pool.recorder.credit_history == (2, 0, 0, 1)
    assert pool.recorder.credit_cycles == (0, 1, 2, 3)
    assert pool.recorder.credit_names == ("credit_pool",) * 4
    assert pool.recorder.credits == (
        Record(0, 2, "credit_pool"),
        Record(1, 0, "credit_pool"),
        Record(2, 0, "credit_pool"),
        Record(3, 1, "credit_pool"),
    )
    assert pool.recorder.outputs == (
        Record(1, Credit(2), name="credit_pool"),
    )
    assert pool.recorder.inputs == (
        Record(3, Credit(1), name="credit_pool"),
    )


def test_credit_pool_records_acquire_only_when_granted() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 1, name="credit_pool")
    state: dict[str, object] = {}

    def scenario():
        yield pool.acquire(1)
        pending = pool.acquire(1)
        state["requested_at"] = int(env.now)
        state["pending_before"] = pending.triggered
        yield env.timeout(3)
        yield pool.release(1)

    env.process(scenario())
    env.run()

    assert state == {"requested_at": 0, "pending_before": False}
    assert pool.available == 0
    assert pool.recorder.output_cycles == (0, 3)
    assert tuple(r.item.amount for r in pool.recorder.outputs) == (1, 1)
    assert pool.recorder.inputs == (
        Record(3, Credit(1), name="credit_pool"),
    )
    assert pool.credit_history == (0, 0, 0, 0)
    assert pool.recorder.credit_history == (0, 0, 0, 0)


def test_credit_pool_credit_timeline_extends_through_idle_cycles() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 3, name="credit_pool")

    def advance():
        yield env.timeout(4)

    env.process(advance())
    env.run()

    assert env.now == 4
    assert pool.available == 3
    assert pool.recorder.credit_history == (3, 3, 3, 3, 3)
    assert pool.recorder.credit_cycles == (0, 1, 2, 3, 4)
    assert pool.recorder.credit_names == ("credit_pool",) * 5


# ---------------------------------------------------------------------------
# CreditReturn
# ---------------------------------------------------------------------------


def test_credit_return_releases_carried_credits_without_consuming_time() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 5, name="credit_pool")

    def drain():
        yield pool.acquire(5)

    env.process(drain())
    returner = CreditReturn(env, pool, name="credit_return")
    items = (
        Credit(2),
        Data("d", credits=1),
        Packet(
            "p",
            (Data("x", credits=2), Data("y", credits=0)),
        ),
    )
    returner.start()
    for item in items:
        returner.input_queue.put(item)
    env.run()

    assert returner.recorder.input_cycles == (0, 0, 0)
    assert returner.recorder.output_cycles == (0, 0, 0)
    assert tuple(r.item for r in returner.recorder.inputs) == items
    assert tuple(r.item for r in returner.recorder.outputs) == items
    assert pool.recorder.outputs == (
        Record(0, Credit(5), name="credit_pool"),
    )
    assert pool.recorder.input_cycles == (0, 0, 0)
    assert tuple(r.item.amount for r in pool.recorder.inputs) == (2, 1, 2)
    assert pool.available == 5


def test_credit_return_preserves_arrival_cycles_and_skips_zero_amount() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 3, name="credit_pool")

    def drain():
        yield pool.acquire(3)

    env.process(drain())
    returner = CreditReturn(env, pool, name="credit_return")
    returner.start()

    def feed():
        yield returner.input_queue.put(Credit(1))
        yield env.timeout(4)
        yield returner.input_queue.put(Credit(2))
        yield env.timeout(2)
        yield returner.input_queue.put(Data("free", credits=0))

    env.process(feed())
    env.run()

    assert returner.recorder.input_cycles == (0, 4, 6)
    assert returner.recorder.output_cycles == (0, 4, 6)
    assert tuple(r.item.id for r in returner.recorder.outputs[2:]) == (
        "free",
    )
    assert pool.recorder.inputs == (
        Record(0, Credit(1), name="credit_pool"),
        Record(4, Credit(2), name="credit_pool"),
    )
    assert pool.available == 3


def test_credit_return_amount_getter_supports_custom_objects() -> None:
    class Token:
        def __init__(self, value: int) -> None:
            self.value = value

    env = simpy.Environment()
    pool = CreditPool(env, 2, name="credit_pool")

    def drain():
        yield pool.acquire(2)

    env.process(drain())
    token = Token(2)
    returner = CreditReturn(
        env,
        pool,
        name="credit_return",
        amount_getter=lambda item: item.value,
    )
    returner.input_queue.put(token)
    returner.start()
    env.run()

    assert returner.recorder.inputs == (
        Record(0, token, name="credit_return"),
    )
    assert returner.recorder.outputs == (
        Record(0, token, name="credit_return"),
    )
    assert pool.recorder.inputs == (
        Record(0, Credit(2), name="credit_pool"),
    )
    assert pool.available == 2


# ---------------------------------------------------------------------------
# Integrated pipeline
# ---------------------------------------------------------------------------


def test_integrated_pipeline_records_every_component_and_restores_credits() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 2, name="credit_pool")
    items = (
        Packet(
            1,
            (Data(11, cycles=1, credits=1), Data(12, cycles=2, credits=1)),
            cycles=1,
        ),
        Packet(2, (Data(21, cycles=1, credits=1),), cycles=1),
    )
    sender = Sender(env, items, pool, name="sender")
    delayer = Delayer(
        env, 2, name="delayer", input_queue=sender.output_queue
    )
    expander = Expander(
        env, name="expander", input_queue=delayer.output_queue
    )
    returner = CreditReturn(
        env, pool, name="credit_return", input_queue=expander.output_queue
    )
    for component in (sender, delayer, expander, returner):
        component.start()
    env.run()

    assert sender.recorder.input_cycles == (0, 1)
    assert sender.recorder.output_cycles == (0, 3)
    assert delayer.recorder.input_cycles == (0, 3)
    assert delayer.recorder.output_cycles == (2, 5)
    assert expander.recorder.input_cycles == (2, 5)
    assert expander.recorder.output_cycles == (3, 5, 6)
    assert tuple(r.item.id for r in expander.recorder.outputs) == (11, 12, 21)
    assert returner.recorder.input_cycles == (3, 5, 6)
    assert returner.recorder.output_cycles == (3, 5, 6)
    assert tuple(r.item.id for r in returner.recorder.outputs) == (11, 12, 21)
    assert pool.recorder.output_cycles == (0, 3)
    assert tuple(r.item.amount for r in pool.recorder.outputs) == (2, 1)
    assert pool.recorder.input_cycles == (3, 5, 6)
    assert tuple(r.item.amount for r in pool.recorder.inputs) == (1, 1, 1)
    assert pool.available == 2
    assert pool.credit_history == (0, 0, 0, 0, 0, 1, 2)
    assert tuple(item.id for item in returner.output_queue.items) == (
        11,
        12,
        21,
    )


# ---------------------------------------------------------------------------
# Component names
# ---------------------------------------------------------------------------


def test_every_component_requires_a_name() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 1, name="credits")

    with pytest.raises(TypeError):
        CreditPool(env, 1)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        Sender(env, (), pool)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        Delayer(env, 1)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        Expander(env)  # type: ignore[call-arg]
    with pytest.raises(TypeError):
        CreditReturn(env, pool)  # type: ignore[call-arg]


@pytest.mark.parametrize("bad_name", ["", "   ", None, 7])
def test_components_reject_invalid_names(bad_name: object) -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 1, name="credits")

    with pytest.raises(ValueError, match="name must be a non-empty string"):
        CreditPool(env, 1, name=bad_name)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="name must be a non-empty string"):
        Sender(env, (), pool, name=bad_name)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="name must be a non-empty string"):
        Delayer(env, 1, name=bad_name)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="name must be a non-empty string"):
        Expander(env, name=bad_name)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match="name must be a non-empty string"):
        CreditReturn(env, pool, name=bad_name)  # type: ignore[arg-type]


def test_component_name_tags_every_record_even_with_custom_recorder() -> None:
    env = simpy.Environment()
    pool = CreditPool(env, 3, name="credits-main")
    packet = Packet(
        "p",
        (Data(1, cycles=1, credits=1), Data(2, cycles=1, credits=2)),
    )
    injected = Recorder("external")
    sender = Sender(
        env, (packet,), pool, name="tx", recorder=injected
    )
    delayer = Delayer(
        env, 1, name="wire", input_queue=sender.output_queue
    )
    expander = Expander(
        env, name="split", input_queue=delayer.output_queue
    )
    returner = CreditReturn(
        env, pool, name="refund", input_queue=expander.output_queue
    )
    for component in (sender, delayer, expander, returner):
        component.start()
    env.run()

    assert [c.name for c in (sender, delayer, expander, returner)] == [
        "tx",
        "wire",
        "split",
        "refund",
    ]
    assert sender.recorder is injected
    assert injected.name == "external"
    assert sender.recorder.inputs == (
        Record(0, packet, name="tx"),
    )
    assert sender.recorder.outputs == (
        Record(0, packet, name="tx"),
    )
    assert sender.recorder.input_names == ("tx",)
    assert sender.recorder.output_names == ("tx",)

    for component, expected_name in (
        (delayer, "wire"),
        (expander, "split"),
        (returner, "refund"),
        (pool, "credits-main"),
    ):
        assert component.recorder.name == expected_name
        assert component.recorder.input_names
        assert component.recorder.output_names
        assert set(component.recorder.input_names) == {expected_name}
        assert set(component.recorder.output_names) == {expected_name}
