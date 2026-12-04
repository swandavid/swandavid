"""
Timing for the build log: wrap each step in `report.step(label)` and the
report prints its duration as it finishes, then the total and the GitHub
call counts at the end.
"""
import time
from contextlib import contextmanager


class _Step:
    def __init__(self, label):
        self.label = label  # may be changed inside the block, e.g. once a result is known


class RunReport:
    def __init__(self, out=print, clock=time.perf_counter):
        self.out = out
        self.clock = clock
        self.durations = []

    @contextmanager
    def step(self, label):
        step = _Step(label)
        start = self.clock()
        try:
            yield step
        finally:
            elapsed = self.clock() - start
            self.durations.append((step.label, elapsed))
            self.out('{:<23}{:>12}'.format('   ' + step.label + ':', _duration(elapsed)))

    def summary(self, calls):
        total = sum(elapsed for _, elapsed in self.durations)
        self.out('Total function time:', '{:>11}'.format('%.4f' % total), ' s')
        self.out('Total GitHub API calls:', '{:>3}'.format(sum(calls.values())))
        for label, count in calls.items():
            self.out('{:<28}'.format('   ' + label + ':'), '{:>6}'.format(count))


def _duration(seconds):
    if seconds > 1:
        return '%.4f s ' % seconds
    return '%.4f ms' % (seconds * 1000)
