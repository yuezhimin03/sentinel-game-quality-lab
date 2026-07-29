import unittest

from sentinel_lab.model import Command, Packet
from sentinel_lab.network import FaultProfile, inject_faults


class NetworkFaultTests(unittest.TestCase):
    def setUp(self) -> None:
        self.packets = [
            Packet("host", index, Command.JOIN)
            for index in range(10)
        ]

    def test_schedule_is_seed_deterministic(self) -> None:
        profile = FaultProfile(0.1, 0.5, 5)
        first = inject_faults(self.packets, seed=42, profile=profile)
        second = inject_faults(self.packets, seed=42, profile=profile)
        self.assertEqual(first, second)

    def test_full_duplication_makes_two_copies(self) -> None:
        deliveries = inject_faults(
            self.packets,
            seed=7,
            profile=FaultProfile(0, 1, 0),
        )
        self.assertEqual(len(deliveries), len(self.packets) * 2)
        self.assertEqual({delivery.copy for delivery in deliveries}, {0, 1})

    def test_full_loss_has_no_deliveries(self) -> None:
        deliveries = inject_faults(
            self.packets,
            seed=7,
            profile=FaultProfile(1, 0, 0),
        )
        self.assertEqual(deliveries, [])

    def test_invalid_profile_is_rejected(self) -> None:
        with self.assertRaises(ValueError):
            FaultProfile(loss_rate=-0.1)


if __name__ == "__main__":
    unittest.main()
