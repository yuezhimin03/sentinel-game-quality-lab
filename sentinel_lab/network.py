"""Seeded network fault injection for packet loss, duplication and reordering."""

from __future__ import annotations

from dataclasses import dataclass
import random
from typing import Iterable

from .model import Packet


@dataclass(frozen=True, slots=True)
class FaultProfile:
    loss_rate: float = 0.05
    duplicate_rate: float = 0.15
    max_delay_ticks: int = 4

    def __post_init__(self) -> None:
        if not 0.0 <= self.loss_rate <= 1.0:
            raise ValueError("loss_rate must be in [0,1]")
        if not 0.0 <= self.duplicate_rate <= 1.0:
            raise ValueError("duplicate_rate must be in [0,1]")
        if self.max_delay_ticks < 0:
            raise ValueError("max_delay_ticks must be non-negative")


@dataclass(frozen=True, slots=True)
class Delivery:
    tick: int
    copy: int
    packet: Packet

    def to_dict(self) -> dict[str, object]:
        return {
            "tick": self.tick,
            "copy": self.copy,
            "packet": self.packet.to_dict(),
        }

    @classmethod
    def from_dict(cls, value: dict[str, object]) -> "Delivery":
        packet_value = value["packet"]
        if not isinstance(packet_value, dict):
            raise ValueError("delivery.packet must be an object")
        tick_value = value["tick"]
        copy_value = value.get("copy", 0)
        if isinstance(tick_value, bool) or isinstance(copy_value, bool):
            raise ValueError("delivery.tick and copy must be integers")
        tick = int(tick_value)
        copy = int(copy_value)
        if tick < 0 or copy < 0:
            raise ValueError("delivery.tick and copy must be non-negative")
        return cls(tick=tick, copy=copy, packet=Packet.from_dict(packet_value))


def inject_faults(
    packets: Iterable[Packet],
    *,
    seed: int,
    profile: FaultProfile,
) -> list[Delivery]:
    """Apply a deterministic transport schedule.

    Delay is sampled independently for each copy; sorting by arrival tick creates
    bounded reordering.  A private tie breaker makes simultaneous arrivals stable.
    """

    rng = random.Random(seed)
    scheduled: list[tuple[int, float, int, Packet]] = []
    for sent_tick, packet in enumerate(packets):
        if rng.random() < profile.loss_rate:
            continue
        copies = 2 if rng.random() < profile.duplicate_rate else 1
        for copy in range(copies):
            delay = rng.randint(0, profile.max_delay_ticks)
            scheduled.append((sent_tick + delay, rng.random(), copy, packet))

    scheduled.sort(key=lambda item: (item[0], item[1]))
    return [
        Delivery(tick=tick, copy=copy, packet=packet)
        for tick, _, copy, packet in scheduled
    ]
