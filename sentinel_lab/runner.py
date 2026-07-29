"""Trace generation, differential execution, hunting and replay artifacts."""

from __future__ import annotations

from dataclasses import dataclass
import json
import random
from pathlib import Path
from time import perf_counter
from typing import Any, Iterable

from .candidate import CandidateProtocolMachine
from .model import Command, Packet, ProtocolMachine
from .network import Delivery, FaultProfile, inject_faults
from .shrink import ddmin


@dataclass(slots=True)
class Finding:
    mutant: str
    delivery_index: int
    reason: str
    expected: dict[str, Any]
    actual: dict[str, Any]
    deliveries: list[Delivery]

    def summary(self) -> dict[str, Any]:
        return {
            "mutant": self.mutant,
            "delivery_index": self.delivery_index,
            "reason": self.reason,
            "delivery_count": len(self.deliveries),
        }


def _packet(
    actor: str,
    sequences: dict[str, int],
    command: Command,
    **args: Any,
) -> Packet:
    packet = Packet(actor, sequences[actor], command, args)
    sequences[actor] += 1
    return packet


def generate_trace(seed: int, steps: int = 40) -> list[Packet]:
    """Generate a reproducible mix of valid and adversarial game commands."""

    if steps < 1:
        return []
    rng = random.Random(seed)
    actors = ("host", "p2", "p3")
    sequences = {actor: 0 for actor in actors}
    bootstrap = [
        _packet("host", sequences, Command.JOIN),
        _packet("p2", sequences, Command.JOIN),
        _packet("host", sequences, Command.READY, value=True),
        _packet("p2", sequences, Command.READY, value=True),
        _packet("host", sequences, Command.BUY, count=2),
        _packet("host", sequences, Command.START),
    ]
    packets = bootstrap[:steps]
    while len(packets) < steps:
        actor = rng.choice(actors)
        command = rng.choices(
            [
                Command.JOIN,
                Command.READY,
                Command.BUY,
                Command.START,
                Command.ATTACK,
                Command.HEAL,
                Command.FINISH,
            ],
            weights=[3, 5, 12, 3, 35, 15, 2],
            k=1,
        )[0]
        args: dict[str, Any] = {}
        if command is Command.READY:
            args["value"] = rng.random() > 0.15
        elif command is Command.BUY:
            args["count"] = rng.randint(1, 3)
        elif command is Command.ATTACK:
            targets = [name for name in actors if name != actor]
            args = {"target": rng.choice(targets), "damage": rng.randint(5, 30)}
        packets.append(_packet(actor, sequences, command, **args))
    return packets


def evaluate_deliveries(
    deliveries: Iterable[Delivery],
    *,
    mutant: str = "correct",
) -> Finding | None:
    deliveries = list(deliveries)
    reference = ProtocolMachine("correct")
    candidate = CandidateProtocolMachine(mutant)
    for index, delivery in enumerate(deliveries):
        reference.receive(delivery.packet)
        candidate.receive(delivery.packet)
        violations = candidate.safety_violations()
        if violations:
            return Finding(
                mutant,
                index,
                "; ".join(violations),
                reference.observable(),
                candidate.observable(),
                deliveries,
            )
        expected = reference.observable()
        actual = candidate.observable()
        if actual != expected:
            return Finding(
                mutant,
                index,
                "candidate diverged from the reference protocol model",
                expected,
                actual,
                deliveries,
            )
    return None


def minimize_finding(finding: Finding) -> Finding:
    reduced = ddmin(
        finding.deliveries,
        lambda candidate: evaluate_deliveries(candidate, mutant=finding.mutant)
        is not None,
    )
    minimized = evaluate_deliveries(reduced, mutant=finding.mutant)
    if minimized is None:
        raise RuntimeError("reducer lost the failure")
    return minimized


def hunt(
    *,
    mutant: str,
    cases: int,
    steps: int,
    seed: int,
    profile: FaultProfile,
) -> tuple[Finding | None, dict[str, int | float]]:
    if cases < 1:
        raise ValueError("cases must be positive")
    if steps < 1:
        raise ValueError("steps must be positive")
    started = perf_counter()
    deliveries_executed = 0
    for case_index in range(cases):
        case_seed = seed + case_index
        packets = generate_trace(case_seed, steps)
        deliveries = inject_faults(
            packets,
            seed=case_seed ^ 0x5EED5EED,
            profile=profile,
        )
        deliveries_executed += len(deliveries)
        finding = evaluate_deliveries(deliveries, mutant=mutant)
        if finding:
            elapsed = perf_counter() - started
            return finding, {
                "case_index": case_index,
                "case_seed": case_seed,
                "cases_executed": case_index + 1,
                "deliveries_executed": deliveries_executed,
                "elapsed_seconds": round(elapsed, 6),
            }
    elapsed = perf_counter() - started
    return None, {
        "case_index": -1,
        "case_seed": -1,
        "cases_executed": cases,
        "deliveries_executed": deliveries_executed,
        "elapsed_seconds": round(elapsed, 6),
    }


def artifact(
    finding: Finding,
    *,
    seed: int,
    original_delivery_count: int,
    base_seed: int | None = None,
    case_index: int | None = None,
) -> dict[str, Any]:
    value = {
        "schema": "sentinel.replay/v1",
        "seed": seed,
        "mutant": finding.mutant,
        "reason": finding.reason,
        "original_delivery_count": original_delivery_count,
        "minimized_delivery_count": len(finding.deliveries),
        "deliveries": [delivery.to_dict() for delivery in finding.deliveries],
        "expected": finding.expected,
        "actual": finding.actual,
    }
    if base_seed is not None:
        value["base_seed"] = base_seed
    if case_index is not None:
        value["case_index"] = case_index
    return value


def write_artifact(path: Path, value: dict[str, Any]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        json.dumps(value, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )


def _load_artifact(path: Path) -> tuple[dict[str, Any], str, list[Delivery]]:
    value = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(value, dict):
        raise ValueError("replay artifact root must be an object")
    if value.get("schema") != "sentinel.replay/v1":
        raise ValueError("unsupported replay schema")
    mutant = str(value.get("mutant", ""))
    if mutant not in CandidateProtocolMachine.VALID_MUTANTS - {"correct"}:
        raise ValueError("replay artifact must name a supported mutant")
    raw_deliveries = value.get("deliveries")
    if not isinstance(raw_deliveries, list):
        raise ValueError("replay artifact deliveries must be an array")
    deliveries: list[Delivery] = []
    for item in raw_deliveries:
        if not isinstance(item, dict):
            raise ValueError("each replay delivery must be an object")
        deliveries.append(Delivery.from_dict(item))
    minimized_count = value.get("minimized_delivery_count")
    if (
        isinstance(minimized_count, bool)
        or not isinstance(minimized_count, int)
        or minimized_count != len(deliveries)
    ):
        raise ValueError("minimized_delivery_count does not match deliveries")
    original_count = value.get("original_delivery_count")
    if (
        isinstance(original_count, bool)
        or not isinstance(original_count, int)
        or original_count < len(deliveries)
    ):
        raise ValueError("original_delivery_count is invalid")
    return value, mutant, deliveries


def read_artifact(path: Path) -> tuple[str, list[Delivery]]:
    _, mutant, deliveries = _load_artifact(path)
    return mutant, deliveries


def replay_artifact(
    path: Path,
) -> tuple[str, list[Delivery], Finding | None, list[str]]:
    """Replay an artifact and verify its stored oracle snapshots are self-consistent."""

    value, mutant, deliveries = _load_artifact(path)
    finding = evaluate_deliveries(deliveries, mutant=mutant)
    errors: list[str] = []
    if finding is None:
        errors.append("deliveries no longer reproduce a divergence")
        return mutant, deliveries, None, errors
    for field, actual in (
        ("reason", finding.reason),
        ("expected", finding.expected),
        ("actual", finding.actual),
    ):
        if value.get(field) != actual:
            errors.append(f"stored {field} does not match replay")
    return mutant, deliveries, finding, errors


def benchmark(cases: int, steps: int, seed: int) -> dict[str, int | float]:
    if cases < 1:
        raise ValueError("cases must be positive")
    if steps < 1:
        raise ValueError("steps must be positive")
    profile = FaultProfile(loss_rate=0.08, duplicate_rate=0.2, max_delay_ticks=6)
    started = perf_counter()
    deliveries = 0
    for case_index in range(cases):
        packets = generate_trace(seed + case_index, steps)
        schedule = inject_faults(
            packets,
            seed=(seed + case_index) ^ 0xA11CE,
            profile=profile,
        )
        deliveries += len(schedule)
        if evaluate_deliveries(schedule, mutant="correct") is not None:
            raise AssertionError("correct endpoint diverged")
    elapsed = perf_counter() - started
    return {
        "cases": cases,
        "steps_per_case": steps,
        "deliveries": deliveries,
        "elapsed_seconds": round(elapsed, 6),
        "cases_per_second": round(cases / elapsed, 2),
        "deliveries_per_second": round(deliveries / elapsed, 2),
    }
