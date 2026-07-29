import json
from pathlib import Path
import tempfile
import unittest

from sentinel_lab.candidate import CandidateProtocolMachine
from sentinel_lab.model import Command, Packet
from sentinel_lab.network import Delivery, FaultProfile, inject_faults
from sentinel_lab.runner import (
    artifact,
    evaluate_deliveries,
    generate_trace,
    hunt,
    minimize_finding,
    read_artifact,
    replay_artifact,
    write_artifact,
)
from sentinel_lab.shrink import ddmin


class RunnerTests(unittest.TestCase):
    def test_candidate_is_an_independent_endpoint_type(self) -> None:
        from sentinel_lab.model import ProtocolMachine

        self.assertFalse(issubclass(CandidateProtocolMachine, ProtocolMachine))

    def test_correct_machine_survives_seed_matrix(self) -> None:
        profile = FaultProfile(0.1, 0.3, 7)
        for seed in range(60):
            packets = generate_trace(seed, 45)
            deliveries = inject_faults(packets, seed=seed ^ 99, profile=profile)
            self.assertIsNone(evaluate_deliveries(deliveries))

    def test_duplicate_mutant_is_detected(self) -> None:
        join = Packet("host", 0, Command.JOIN)
        buy = Packet("host", 1, Command.BUY, {"count": 2})
        deliveries = [
            Delivery(0, 0, join),
            Delivery(1, 0, buy),
            Delivery(2, 1, buy),
        ]
        finding = evaluate_deliveries(deliveries, mutant="duplicate-apply")
        self.assertIsNotNone(finding)
        assert finding is not None
        self.assertEqual(finding.actual["players"]["host"]["coins"], 20)
        self.assertEqual(finding.expected["players"]["host"]["coins"], 60)

    def test_gap_apply_mutant_is_detected(self) -> None:
        deliveries = [
            Delivery(0, 0, Packet("host", 1, Command.READY)),
            Delivery(1, 0, Packet("host", 0, Command.JOIN)),
        ]
        finding = evaluate_deliveries(deliveries, mutant="gap-apply")
        self.assertIsNotNone(finding)
        assert finding is not None
        self.assertNotEqual(finding.expected["expected_seq"], finding.actual["expected_seq"])

    def test_missing_authorization_mutant_is_detected(self) -> None:
        deliveries = [
            Delivery(0, 0, Packet("host", 0, Command.JOIN)),
            Delivery(1, 0, Packet("host", 1, Command.READY)),
            Delivery(2, 0, Packet("p2", 0, Command.JOIN)),
            Delivery(3, 0, Packet("p2", 1, Command.READY)),
            Delivery(4, 0, Packet("p2", 2, Command.START)),
        ]
        finding = evaluate_deliveries(deliveries, mutant="missing-auth")
        self.assertIsNotNone(finding)
        assert finding is not None
        self.assertEqual(finding.expected["phase"], "lobby")
        self.assertEqual(finding.actual["phase"], "match")

    def test_hunt_minimize_write_and_replay(self) -> None:
        finding, metrics = hunt(
            mutant="duplicate-apply",
            cases=100,
            steps=50,
            seed=2026,
            profile=FaultProfile(0, 0.8, 2),
        )
        self.assertIsNotNone(finding)
        self.assertGreater(metrics["deliveries_executed"], 0)
        assert finding is not None
        minimized = minimize_finding(finding)
        self.assertLessEqual(len(minimized.deliveries), len(finding.deliveries))
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "replay.json"
            write_artifact(
                path,
                artifact(
                    minimized,
                    seed=2026,
                    original_delivery_count=len(finding.deliveries),
                ),
            )
            mutant, deliveries = read_artifact(path)
            self.assertIsNotNone(evaluate_deliveries(deliveries, mutant=mutant))
            self.assertEqual(json.loads(path.read_text())["schema"], "sentinel.replay/v1")

    def test_ddmin_finds_one_minimal_failure(self) -> None:
        values = list(range(30))
        reduced = ddmin(values, lambda candidate: 7 in candidate and 19 in candidate)
        self.assertEqual(set(reduced), {7, 19})

    def test_replay_rejects_forged_or_stale_snapshots(self) -> None:
        deliveries = [
            Delivery(0, 0, Packet("host", 0, Command.JOIN)),
            Delivery(1, 0, Packet("host", 1, Command.BUY, {"count": 2})),
            Delivery(2, 1, Packet("host", 1, Command.BUY, {"count": 2})),
        ]
        finding = evaluate_deliveries(deliveries, mutant="duplicate-apply")
        assert finding is not None
        value = artifact(
            finding,
            seed=7,
            original_delivery_count=len(deliveries),
        )
        value["expected"] = {"forged": True}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "forged.json"
            path.write_text(json.dumps(value), encoding="utf-8")
            _, _, replayed, errors = replay_artifact(path)
        self.assertIsNotNone(replayed)
        self.assertIn("stored expected does not match replay", errors)

    def test_hunt_rejects_vacuous_case_count(self) -> None:
        with self.assertRaisesRegex(ValueError, "cases must be positive"):
            hunt(
                mutant="duplicate-apply",
                cases=0,
                steps=10,
                seed=1,
                profile=FaultProfile(),
            )


if __name__ == "__main__":
    unittest.main()
