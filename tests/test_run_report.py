import unittest

from run_report import RunReport


class RunReportTests(unittest.TestCase):
    def setUp(self):
        self.lines = []
        self.ticks = iter([0.0, 0.002, 10.0, 12.5])
        self.report = RunReport(out=lambda *parts: self.lines.append(' '.join(parts)),
                                clock=lambda: next(self.ticks))

    def test_prints_each_step_and_the_total(self):
        with self.report.step('fast'):
            pass
        with self.report.step('slow') as step:
            step.label = 'slow (no cache)'
        self.report.summary({'graphql': 3, 'rest': 2})

        self.assertIn('fast:', self.lines[0])
        self.assertIn('2.0000 ms', self.lines[0])
        self.assertIn('slow (no cache):', self.lines[1])
        self.assertIn('2.5000 s', self.lines[1])
        self.assertIn('2.5020', self.lines[2])
        self.assertIn('5', self.lines[3])

    def test_a_failing_step_is_still_timed(self):
        with self.assertRaises(ValueError):
            with self.report.step('boom'):
                raise ValueError
        self.assertEqual(len(self.report.durations), 1)


if __name__ == '__main__':
    unittest.main()
