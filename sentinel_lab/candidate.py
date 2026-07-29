"""Independent candidate endpoint used by the differential runner.

This implementation deliberately does not inherit from or delegate transitions
to the reference ``ProtocolMachine``.  It shares only immutable protocol value
types so a state-transition defect in one side is observable by the other.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .model import Command, MAX_BUFFERED_PACKETS_PER_ACTOR, Packet


def _protocol_int(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError, OverflowError):
        return None


@dataclass(slots=True)
class CandidatePlayer:
    joined: bool = False
    ready: bool = False
    coins: int = 100
    potions: int = 0
    hp: int = 100

    def snapshot(self) -> dict[str, int | bool]:
        return {
            "joined": self.joined,
            "ready": self.ready,
            "coins": self.coins,
            "potions": self.potions,
            "hp": self.hp,
        }


class CandidateProtocolMachine:
    """Candidate server with mutation seams kept separate from the oracle."""

    VALID_MUTANTS = {"correct", "duplicate-apply", "gap-apply", "missing-auth"}

    def __init__(self, mutant: str = "correct") -> None:
        if mutant not in self.VALID_MUTANTS:
            raise ValueError(f"unknown mutant: {mutant}")
        self.mutant = mutant
        self.phase = "lobby"
        self.players: dict[str, CandidatePlayer] = {}
        self.next_sequence: dict[str, int] = {}
        self.pending: dict[str, dict[int, Packet]] = {}
        self.revision = 0

    def _player(self, actor: str) -> CandidatePlayer:
        player = self.players.get(actor)
        if player is None:
            player = CandidatePlayer()
            self.players[actor] = player
        return player

    def receive(self, packet: Packet) -> None:
        if packet.seq < 0:
            return

        next_sequence = self.next_sequence.setdefault(packet.actor, 0)
        pending = self.pending.setdefault(packet.actor, {})

        if packet.seq < next_sequence:
            if self.mutant == "duplicate-apply":
                self._execute(packet)
            return

        if packet.seq > next_sequence:
            if self.mutant == "gap-apply":
                self._execute(packet)
                self.next_sequence[packet.actor] = packet.seq + 1
            elif (
                packet.seq in pending
                or len(pending) < MAX_BUFFERED_PACKETS_PER_ACTOR
            ):
                pending.setdefault(packet.seq, packet)
            return

        self._execute(packet)
        next_sequence += 1
        self.next_sequence[packet.actor] = next_sequence
        while next_sequence in pending:
            self._execute(pending.pop(next_sequence))
            next_sequence += 1
            self.next_sequence[packet.actor] = next_sequence

    def _execute(self, packet: Packet) -> None:
        player = self._player(packet.actor)
        changed = False

        if packet.command == Command.JOIN:
            if self.phase == "lobby" and not player.joined:
                player.joined = True
                changed = True

        elif packet.command == Command.READY:
            if self.phase == "lobby" and player.joined:
                requested = bool(packet.args.get("value", True))
                if requested != player.ready:
                    player.ready = requested
                    changed = True

        elif packet.command == Command.BUY:
            count = _protocol_int(packet.args.get("count", 1))
            if (
                self.phase == "lobby"
                and player.joined
                and count is not None
                and 1 <= count <= 3
                and player.coins >= count * 20
            ):
                player.coins -= count * 20
                player.potions += count
                changed = True

        elif packet.command == Command.START:
            joined = [item for item in self.players.values() if item.joined]
            authorized = packet.actor == "host" or self.mutant == "missing-auth"
            if (
                self.phase == "lobby"
                and authorized
                and len(joined) >= 2
                and all(item.ready for item in joined)
            ):
                self.phase = "match"
                changed = True

        elif packet.command == Command.ATTACK:
            target_name = str(packet.args.get("target", ""))
            target = self.players.get(target_name)
            damage = _protocol_int(packet.args.get("damage", 10))
            if (
                self.phase == "match"
                and player.joined
                and player.hp > 0
                and damage is not None
                and target_name != packet.actor
                and target is not None
                and target.joined
                and target.hp > 0
                and 1 <= damage <= 30
            ):
                target.hp = max(0, target.hp - damage)
                changed = True
                if sum(
                    item.joined and item.hp > 0
                    for item in self.players.values()
                ) <= 1:
                    self.phase = "result"

        elif packet.command == Command.HEAL:
            if (
                self.phase == "match"
                and player.joined
                and 0 < player.hp < 100
                and player.potions > 0
            ):
                player.potions -= 1
                player.hp = min(100, player.hp + 25)
                changed = True

        elif packet.command == Command.FINISH:
            authorized = packet.actor == "host" or self.mutant == "missing-auth"
            if self.phase == "match" and authorized:
                self.phase = "result"
                changed = True

        if changed:
            self.revision += 1

    def observable(self) -> dict[str, Any]:
        return {
            "phase": self.phase,
            "revision": self.revision,
            "players": {
                name: player.snapshot()
                for name, player in sorted(self.players.items())
            },
            "expected_seq": dict(sorted(self.next_sequence.items())),
            "buffered_seq": {
                actor: sorted(buffer)
                for actor, buffer in sorted(self.pending.items())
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
        for actor, expected in self.next_sequence.items():
            if expected < 0:
                violations.append(f"{actor}: negative expected sequence")
            if any(seq < expected for seq in self.pending.get(actor, {})):
                violations.append(f"{actor}: stale packet retained")
            if len(self.pending.get(actor, {})) > MAX_BUFFERED_PACKETS_PER_ACTOR:
                violations.append(f"{actor}: reorder buffer limit exceeded")
        return violations
