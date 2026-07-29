import unittest

from sentinel_lab.model import (
    Command,
    MAX_BUFFERED_PACKETS_PER_ACTOR,
    Packet,
    ProtocolMachine,
)


class ProtocolMachineTests(unittest.TestCase):
    def test_out_of_order_packets_are_buffered_and_drained(self) -> None:
        machine = ProtocolMachine()
        machine.receive(Packet("host", 1, Command.READY, {"value": True}))
        self.assertEqual(machine.expected_seq["host"], 0)
        self.assertEqual(machine.observable()["buffered_seq"], {"host": [1]})
        machine.receive(Packet("host", 0, Command.JOIN))
        self.assertEqual(machine.expected_seq["host"], 2)
        self.assertTrue(machine.players["host"].ready)
        self.assertEqual(machine.observable()["buffered_seq"], {})

    def test_duplicate_purchase_is_exactly_once(self) -> None:
        machine = ProtocolMachine()
        join = Packet("host", 0, Command.JOIN)
        buy = Packet("host", 1, Command.BUY, {"count": 2})
        for packet in (join, buy, buy, buy):
            machine.receive(packet)
        self.assertEqual(machine.players["host"].coins, 60)
        self.assertEqual(machine.players["host"].potions, 2)

    def test_non_host_cannot_start_match(self) -> None:
        machine = ProtocolMachine()
        for packet in (
            Packet("host", 0, Command.JOIN),
            Packet("host", 1, Command.READY),
            Packet("p2", 0, Command.JOIN),
            Packet("p2", 1, Command.READY),
            Packet("p2", 2, Command.START),
        ):
            machine.receive(packet)
        self.assertEqual(machine.phase, "lobby")

    def test_damage_and_healing_respect_bounds(self) -> None:
        machine = ProtocolMachine()
        for packet in (
            Packet("host", 0, Command.JOIN),
            Packet("host", 1, Command.BUY, {"count": 1}),
            Packet("host", 2, Command.READY),
            Packet("p2", 0, Command.JOIN),
            Packet("p2", 1, Command.READY),
            Packet("host", 3, Command.START),
            Packet("p2", 2, Command.ATTACK, {"target": "host", "damage": 30}),
            Packet("host", 4, Command.HEAL),
        ):
            machine.receive(packet)
        self.assertEqual(machine.players["host"].hp, 95)
        self.assertEqual(machine.players["host"].potions, 0)
        self.assertEqual(machine.safety_violations(), [])

    def test_malformed_numeric_argument_is_ignored_without_crashing(self) -> None:
        machine = ProtocolMachine()
        machine.receive(Packet("host", 0, Command.JOIN))
        machine.receive(Packet("host", 1, Command.BUY, {"count": "invalid"}))
        self.assertEqual(machine.players["host"].coins, 100)
        self.assertEqual(machine.players["host"].potions, 0)
        self.assertEqual(machine.expected_seq["host"], 2)

    def test_reorder_buffer_is_bounded_per_actor(self) -> None:
        machine = ProtocolMachine()
        for sequence in range(1, MAX_BUFFERED_PACKETS_PER_ACTOR + 500):
            machine.receive(Packet("host", sequence, Command.JOIN))
        self.assertEqual(
            len(machine.buffers["host"]),
            MAX_BUFFERED_PACKETS_PER_ACTOR,
        )
        self.assertEqual(machine.safety_violations(), [])


if __name__ == "__main__":
    unittest.main()
