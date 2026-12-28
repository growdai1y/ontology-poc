import unittest

from tools.scale_check import run


class ScaleTests(unittest.TestCase):
    def test_scope_delta_and_portability(self):
        report = run(count=5)
        self.assertEqual(report["lines"], 50_000)
        self.assertEqual(report["initial"]["code_lines"], 16)
        self.assertEqual(report["idle"]["bytes"], 0)
        self.assertEqual(report["edited"]["unchanged"], 1)
        self.assertEqual(report["expanded"]["unchanged"], 2)
