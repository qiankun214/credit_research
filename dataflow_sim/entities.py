"""Data structures that flow through the generic dataflow components."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Any


def _is_int(value: object) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _validate_cycles(value: object) -> None:
    if not _is_int(value) or value < 1:
        raise ValueError("cycles must be a positive integer")


def _validate_credit_amount(value: object) -> None:
    if not _is_int(value) or value < 0:
        raise ValueError("credit amounts must be non-negative integers")


def _validate_structure_name(name: object) -> str:
    if not isinstance(name, str) or not name:
        raise ValueError("structure names must be non-empty strings")
    if any(character.isspace() for character in name):
        raise ValueError("structure names must not contain whitespace")
    return name


@dataclass(frozen=True)
class Data:
    """A leaf structure.

    ``cycles`` is the time this structure needs when a component emits it at
    the current layer. ``credits`` is the number of Credits the structure
    carries: Sender acquires this amount before sending it, and a return
    component may release this amount when it receives the structure.

    ``name`` is a VCD-friendly dotted name. A standalone structure defaults to
    ``str(id)``; Packet assigns its children a name prefixed by the parent.
    Names are metadata: equality and hashing compare only ``id``, ``cycles``,
    and ``credits``.
    """

    id: int | str
    cycles: int = 1
    credits: int = 1
    name: str = field(default="", compare=False, kw_only=True)

    def __post_init__(self) -> None:
        _validate_cycles(self.cycles)
        _validate_credit_amount(self.credits)
        object.__setattr__(
            self,
            "name",
            _validate_structure_name(self.name or str(self.id)),
        )


@dataclass(frozen=True)
class Packet:
    """A container of Packet or Data children.

    ``cycles`` applies when this Packet itself is emitted as a child at the
    parent layer. The Packet's own ``credits`` is the recursive sum of the
    Credits carried by its children.

    The Packet's ``name`` defaults to ``str(id)``. Each child is replaced by
    an equal copy named ``<parent name>.<child id>``; nested Packets apply the
    same rule to their own children, producing names such as ``1.11.111``.
    """

    id: int | str
    children: tuple[Packet | Data, ...] = ()
    cycles: int = 1
    name: str = field(default="", compare=False, kw_only=True)

    def __post_init__(self) -> None:
        _validate_cycles(self.cycles)
        children = tuple(self.children)
        for child in children:
            if not isinstance(child, (Packet, Data)):
                raise TypeError("Packet children must be Packet or Data")
        own_name = _validate_structure_name(self.name or str(self.id))
        object.__setattr__(self, "name", own_name)
        named_children = []
        for child in children:
            segment = _validate_structure_name(str(child.id))
            named_children.append(
                replace(child, name=f"{own_name}.{segment}")
            )
        object.__setattr__(self, "children", tuple(named_children))

    @property
    def credits(self) -> int:
        """Return the total Credits carried by all descendant structures."""
        return sum(child.credits for child in self.children)


@dataclass(frozen=True)
class Credit:
    """A Credit-return message carrying the number of Credits to return."""

    amount: int = 1

    def __post_init__(self) -> None:
        _validate_credit_amount(self.amount)

    @property
    def credits(self) -> int:
        """Expose the carried amount under the common structure field name."""
        return self.amount

    @property
    def name(self) -> str:
        """Return the content name used when a Credit is projected to VCD."""
        return f"credit.{self.amount}"


def carried_credits(item: Any) -> int:
    """Return the non-negative integer ``credits`` carried by ``item``."""
    value = getattr(item, "credits", None)
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        raise TypeError("item must carry a non-negative integer 'credits' value")
    return value


__all__ = ("Credit", "Data", "Packet", "carried_credits")
