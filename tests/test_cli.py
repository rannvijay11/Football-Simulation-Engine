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


if __name__ == "__main__":
    unittest.main()
