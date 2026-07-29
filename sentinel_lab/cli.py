"""Command-line interface for CI verification, fault hunting and replay."""

from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Sequence

from .network import FaultProfile
from .runner import (
    artifact,
    benchmark,
    evaluate_deliveries,
    hunt,
    minimize_finding,
    replay_artifact,
    write_artifact,
)


def _positive_int(value: str) -> int:
    number = int(value)
    if number < 1:
        raise argparse.ArgumentTypeError("must be a positive integer")
    return number


def _profile(args: argparse.Namespace) -> FaultProfile:
    return FaultProfile(args.loss, args.duplicate, args.max_delay)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="sentinel-lab",
        description="Deterministic model-based quality lab for game protocols.",
    )
    sub = parser.add_subparsers(dest="command", required=True)

    common = argparse.ArgumentParser(add_help=False)
    common.add_argument("--cases", type=_positive_int, default=200)
    common.add_argument("--steps", type=_positive_int, default=50)
    common.add_argument("--seed", type=int, default=20260729)
    common.add_argument("--loss", type=float, default=0.06)
    common.add_argument("--duplicate", type=float, default=0.25)
    common.add_argument("--max-delay", type=int, default=6)

    verify = sub.add_parser(
        "verify",
        parents=[common],
        help="prove the correct endpoint equivalent across generated schedules",
    )
    verify.set_defaults(mutant="correct")

    hunting = sub.add_parser(
        "hunt",
        parents=[common],
        help="find and minimize a regression",
    )
    hunting.add_argument(
        "--mutant",
        choices=["duplicate-apply", "gap-apply", "missing-auth"],
        default="duplicate-apply",
    )
    hunting.add_argument("--output", type=Path, default=Path("build/replay.json"))

    replay = sub.add_parser("replay", help="replay a minimized JSON artifact")
    replay.add_argument("artifact", type=Path)

    bench = sub.add_parser("benchmark", help="measure deterministic exploration throughput")
    bench.add_argument("--cases", type=_positive_int, default=1000)
    bench.add_argument("--steps", type=_positive_int, default=80)
    bench.add_argument("--seed", type=int, default=20260729)
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    if args.command == "benchmark":
        print(json.dumps(benchmark(args.cases, args.steps, args.seed), indent=2))
        return 0

    if args.command == "replay":
        try:
            mutant, deliveries, finding, integrity_errors = replay_artifact(
                args.artifact
            )
        except (OSError, ValueError, KeyError, json.JSONDecodeError) as error:
            print(
                json.dumps(
                    {
                        "reproduced": False,
                        "artifact": str(args.artifact),
                        "error": str(error),
                    },
                    indent=2,
                )
            )
            return 2
        result = {
            "reproduced": finding is not None and not integrity_errors,
            "mutant": mutant,
            "deliveries": len(deliveries),
            "reason": finding.reason if finding else None,
            "integrity_errors": integrity_errors,
        }
        print(json.dumps(result, indent=2))
        return 0 if finding and not integrity_errors else 2

    finding, metrics = hunt(
        mutant=args.mutant,
        cases=args.cases,
        steps=args.steps,
        seed=args.seed,
        profile=_profile(args),
    )
    if args.command == "verify":
        print(
            json.dumps(
                {"status": "passed" if finding is None else "failed", **metrics},
                indent=2,
            )
        )
        return 0 if finding is None else 2

    if finding is None:
        print(json.dumps({"status": "not_found", **metrics}, indent=2))
        return 1
    original_count = len(finding.deliveries)
    minimized = minimize_finding(finding)
    value = artifact(
        minimized,
        seed=int(metrics["case_seed"]),
        original_delivery_count=original_count,
        base_seed=args.seed,
        case_index=int(metrics["case_index"]),
    )
    write_artifact(args.output, value)
    print(
        json.dumps(
            {
                "status": "found",
                **metrics,
                "original_delivery_count": original_count,
                "minimized_delivery_count": len(minimized.deliveries),
                "reduction_percent": round(
                    (1 - len(minimized.deliveries) / original_count) * 100,
                    2,
                ),
                "artifact": str(args.output),
            },
            indent=2,
        )
    )
    return 0
