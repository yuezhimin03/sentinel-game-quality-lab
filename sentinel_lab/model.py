"""Reference protocol model and intentionally injectable server mutants.

The protocol guarantees per-player, exactly-once command application even when
the transport duplicates or reorders UDP-like packets.  This module is shared
by neither implementation state nor mutable objects during differential runs.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any


MAX_BUFFERED_PACKETS_PER_ACTOR = 1024


def _safe_int(value: Any) -> int | None:
    """Parse a protocol integer without letting malformed input crash the endpoint."""

    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


class Command(str, Enum):
    JOIN = "join"
    READY = "ready"
    BUY = "buy"
    START = "start"
    ATTACK = "attack"
    HEAL = "heal"
    FINISH = "finish"


@dataclass(frozen=True, slots=True)
class Packet:
    actor: str
    seq: int
    command: Command
    args: dict[str, Any] = field(default_factory=dict)

    @property
    def packet_id(self) -> str:
        return f"{self.actor}:{self.seq}"

    def to_dict(self) -> dict[str, Any]:
        return {
            "actor": self.actor,
            "seq": self.seq,
            "command": self.command.value,
            "args": self.args,
        }

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> "Packet":
        return cls(
            actor=str(value["actor"]),
            seq=int(value["seq"]),
            command=Command(value["command"]),
            args=dict(value.get("args", {})),
        )


@dataclass(slots=True)
class Player:
    joined: bool = False
    ready: bool = False
    coins: int = 100
    potions: int = 0
    hp: int = 100

    def public(self) -> dict[str, int | bool]:
        return {
            "joined": self.joined,
            "ready": self.ready,
            "coins": self.coins,
            "potions": self.potions,
            "hp": self.hp,
        }


class ProtocolMachine:
    """Stateful protocol endpoint.

    ``mutant`` is a test seam that emulates realistic regressions:

    * ``duplicate-apply`` re-applies an already acknowledged packet;
    * ``gap-apply`` executes out-of-order packets instead of buffering them;
    * ``missing-auth`` lets a non-host start or finish a match.
    """

    VALID_MUTANTS = {"correct", "duplicate-apply", "gap-apply", "missing-auth"}

    def __init__(self, mutant: str = "correct") -> None:
        if mutant not in self.VALID_MUTANTS:
            raise ValueError(f"unknown mutant: {mutant}")
        self.mutant = mutant
        self.phase = "lobby"
        self.players: dict[str, Player] = {}
        self.expected_seq: dict[str, int] = {}
        self.buffers: dict[str, dict[int, Packet]] = {}
        self.revision = 0

    def _player(self, actor: str) -> Player:
        return self.players.setdefault(actor, Player())

    def receive(self, packet: Packet) -> None:
        if packet.seq < 0:
            return
        expected = self.expected_seq.setdefault(packet.actor, 0)
        buffer = self.buffers.setdefault(packet.actor, {})

        if packet.seq < expected:
            if self.mutant == "duplicate-apply":
                self._apply(packet)
            return

        if packet.seq > expected:
            if self.mutant == "gap-apply":
                self._apply(packet)
                self.expected_seq[packet.actor] = packet.seq + 1
            elif (
                packet.seq in buffer
                or len(buffer) < MAX_BUFFERED_PACKETS_PER_ACTOR
            ):
                buffer.setdefault(packet.seq, packet)
            return

        self._apply(packet)
        expected += 1
        self.expected_seq[packet.actor] = expected
        while expected in buffer:
            buffered = buffer.pop(expected)
            self._apply(buffered)
            expected += 1
            self.expected_seq[packet.actor] = expected

    def _apply(self, packet: Packet) -> None:
        actor = self._player(packet.actor)
        command = packet.command
        changed = False

        if command is Command.JOIN and self.phase == "lobby":
            if not actor.joined:
                actor.joined = True
                changed = True

        elif command is Command.READY and self.phase == "lobby" and actor.joined:
            ready = bool(packet.args.get("value", True))
            if actor.ready != ready:
                actor.ready = ready
                changed = True

        elif command is Command.BUY and self.phase == "lobby" and actor.joined:
            count = _safe_int(packet.args.get("count", 1))
            cost = count * 20 if count is not None else 0
            if count is not None and 1 <= count <= 3 and actor.coins >= cost:
                actor.coins -= cost
                actor.potions += count
                changed = True

        elif command is Command.START and self.phase == "lobby":
            joined = [player for player in self.players.values() if player.joined]
            authorized = packet.actor == "host" or self.mutant == "missing-auth"
            if authorized and len(joined) >= 2 and all(player.ready for player in joined):
                self.phase = "match"
                changed = True

        elif command is Command.ATTACK and self.phase == "match" and actor.joined and actor.hp > 0:
            target_name = str(packet.args.get("target", ""))
            target = self.players.get(target_name)
            damage = _safe_int(packet.args.get("damage", 10))
            if (
                damage is not None
                and target_name != packet.actor
                and target
                and target.joined
                and target.hp > 0
                and 1 <= damage <= 30
            ):
                target.hp = max(0, target.hp - damage)
                changed = True
                alive = sum(player.joined and player.hp > 0 for player in self.players.values())
                if alive <= 1:
                    self.phase = "result"

        elif command is Command.HEAL and self.phase == "match" and actor.joined:
            if actor.hp > 0 and actor.hp < 100 and actor.potions > 0:
                actor.potions -= 1
                actor.hp = min(100, actor.hp + 25)
                changed = True

        elif command is Command.FINISH and self.phase == "match":
            authorized = packet.actor == "host" or self.mutant == "missing-auth"
            if authorized:
                self.phase = "result"
                changed = True

        if changed:
            self.revision += 1

    def observable(self) -> dict[str, Any]:
        """Return canonical externally relevant protocol and game state."""

        return {
            "phase": self.phase,
            "revision": self.revision,
            "players": {
                name: player.public()
                for name, player in sorted(self.players.items())
            },
            "expected_seq": dict(sorted(self.expected_seq.items())),
            "buffered_seq": {
                name: sorted(buffer)
                for name, buffer in sorted(self.buffers.items())
                if buffer
            },
        }

    def safety_violations(self) -> list[str]:
        violations: list[str] = []
        if self.phase not in {"lobby", "match", "result"}:
            violations.append(f"invalid phase: {self.phase}")
        for name, player in self.players.items():
            if player.coins < 0:
                violations.append(f"{name}: negative coins")
            if player.potions < 0:
                violations.append(f"{name}: negative potions")
            if not 0 <= player.hp <= 100:
                violations.append(f"{name}: hp outside [0,100]")
        for actor, expected in self.expected_seq.items():
            if expected < 0:
                violations.append(f"{actor}: negative expected sequence")
            if any(seq < expected for seq in self.buffers.get(actor, {})):
                violations.append(f"{actor}: stale packet retained")
            if len(self.buffers.get(actor, {})) > MAX_BUFFERED_PACKETS_PER_ACTOR:
                violations.append(f"{actor}: reorder buffer limit exceeded")
        return violations
