import unittest

from football_sim.cli import _build_parser


class CliTests(unittest.TestCase):
    def test_ui_command_parses(self):
        args = _build_parser().parse_args(["ui", "--port", "8123", "--no-open"])
        self.assertEqual(args.command, "ui")
        self.assertEqual(args.host, "127.0.0.1")
        self.assertEqual(args.port, 8123)
        self.assertTrue(args.no_open)
        self.assertTrue(callable(args.func))

    def test_serve_command_parses_open_flag(self):
        args = _build_parser().parse_args(["serve", "--port", "8124", "--open"])
        self.assertEqual(args.command, "serve")
        self.assertEqual(args.port, 8124)
        self.assertTrue(args.open)
        self.assertTrue(callable(args.func))

    def test_career_command_parses(self):
        args = _build_parser().parse_args(
            [
                "career",
                "--countries",
                "England,Spain",
                "--seasons",
                "5",
                "--seed",
                "42",
                "--transfers",
                "--transfer-activity",
                "0.2",
                "--state",
                "career.json",
            ]
        )
        self.assertEqual(args.command, "career")
        self.assertEqual(args.countries, "England,Spain")
        self.assertEqual(args.seasons, 5)
        self.assertEqual(args.seed, 42)
        self.assertTrue(args.transfers)
        self.assertAlmostEqual(args.transfer_activity, 0.2)
        self.assertEqual(args.state, "career.json")
        self.assertTrue(callable(args.func))


if __name__ == "__main__":
    unittest.main()
