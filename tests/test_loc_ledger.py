import hashlib
import os
import tempfile
import unittest

import loc_ledger
from loc_ledger import Commit, FileChange, Repo


class FakeHistory:
    """
    Test adapter for CommitHistory. `repos` maps name -> list of
    (sha, parents, [FileChange...] or None), newest first.
    """

    def __init__(self, repos, fail_on=None):
        self.repos = repos
        self.fail_on = fail_on
        self.diffed = []

    def commits(self, repo):
        for sha, parents, _ in self.repos.get(repo, []):
            yield Commit(sha, parents)

    def changes(self, repo, sha):
        if (repo, sha) == self.fail_on:
            raise RuntimeError('GitHub fell over')
        self.diffed.append(sha)
        return next(files for s, _, files in self.repos[repo] if s == sha)


def code(add, delete=0, name='src/main.py'):
    return [FileChange(name, add, delete)]


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.TemporaryDirectory()
        self.cache = os.path.join(self.dir.name, 'cache.txt')

    def tearDown(self):
        self.dir.cleanup()

    def tally(self, repos, history, **kwargs):
        return loc_ledger.tally(repos, history, self.cache, **kwargs)

    def test_first_run_counts_everything(self):
        history = FakeHistory({'me/a': [('c2', 1, code(10, 2)), ('c1', 1, code(5))]})
        totals = self.tally([Repo('me/a', 2)], history)
        self.assertEqual((totals.additions, totals.deletions, totals.net, totals.commits), (15, 2, 13, 2))
        self.assertFalse(totals.all_cached)

    def test_unchanged_repo_is_not_refetched(self):
        history = FakeHistory({'me/a': [('c1', 1, code(5))]})
        self.tally([Repo('me/a', 1)], history)
        history.diffed.clear()
        totals = self.tally([Repo('me/a', 1)], history)
        self.assertEqual(history.diffed, [])
        self.assertTrue(totals.all_cached)
        self.assertEqual(totals.additions, 5)

    def test_resume_only_fetches_new_commits(self):
        self.tally([Repo('me/a', 1)], FakeHistory({'me/a': [('c1', 1, code(5))]}))
        history = FakeHistory({'me/a': [('c3', 1, code(1)), ('c2', 1, code(2)), ('c1', 1, code(5))]})
        totals = self.tally([Repo('me/a', 3)], history)
        self.assertEqual(history.diffed, ['c3', 'c2'])
        self.assertEqual((totals.additions, totals.commits), (8, 3))

    def test_force_push_recounts_from_scratch(self):
        self.tally([Repo('me/a', 1)], FakeHistory({'me/a': [('old', 1, code(100))]}))
        rewritten = FakeHistory({'me/a': [('new2', 1, code(3)), ('new1', 1, code(4))]})
        totals = self.tally([Repo('me/a', 2)], rewritten)
        self.assertEqual((totals.additions, totals.commits), (7, 2))

    def test_merge_commits_are_skipped(self):
        history = FakeHistory({'me/a': [('m', 2, code(1000)), ('c1', 1, code(5))]})
        totals = self.tally([Repo('me/a', 2)], history)
        self.assertEqual((totals.additions, totals.commits), (5, 1))
        self.assertNotIn('m', history.diffed)

    def test_excluded_paths_do_not_count(self):
        files = [FileChange('package-lock.json', 9000, 0), FileChange('App.TSX', 7, 1)]
        totals = self.tally([Repo('me/a', 1)], FakeHistory({'me/a': [('c1', 1, files)]}),
                            excludes=['*package-lock.json'])
        self.assertEqual((totals.additions, totals.deletions), (7, 1))

    def test_undiffable_commit_counts_as_zero_lines_but_one_commit(self):
        totals = self.tally([Repo('me/a', 1)], FakeHistory({'me/a': [('huge', 1, None)]}))
        self.assertEqual((totals.additions, totals.commits), (0, 1))

    def test_empty_repo_is_zero(self):
        totals = self.tally([Repo('me/empty', None)], FakeHistory({}))
        self.assertEqual((totals.additions, totals.commits), (0, 0))

    def test_force_flag_ignores_cache(self):
        history = FakeHistory({'me/a': [('c1', 1, code(5))]})
        self.tally([Repo('me/a', 1)], history)
        history.diffed.clear()
        totals = self.tally([Repo('me/a', 1)], history, force=True)
        self.assertEqual(history.diffed, ['c1'])
        self.assertEqual(totals.additions, 5)

    def test_failure_saves_progress_and_never_records_zero(self):
        repos = [Repo('me/a', 1), Repo('me/b', 1), Repo('me/c', 1)]
        self.tally(repos, FakeHistory({r.name: [('c1', 1, code(10))] for r in repos}))

        grown = [Repo('me/a', 2), Repo('me/b', 2), Repo('me/c', 1)]
        history = FakeHistory({
            'me/a': [('a2', 1, code(1)), ('c1', 1, code(10))],
            'me/b': [('b2', 1, code(1)), ('c1', 1, code(10))],
            'me/c': [('c1', 1, code(10))],
        }, fail_on=('me/b', 'b2'))
        with self.assertRaises(RuntimeError):
            self.tally(grown, history)

        # me/a's progress is kept, me/b keeps its old count rather than zero,
        # and me/c -- not reached yet -- is still in the cache.
        totals = self.tally(grown, FakeHistory({
            'me/a': [('a2', 1, code(1))],
            'me/b': [('b2', 1, code(1)), ('c1', 1, code(10))],
            'me/c': [],
        }))
        self.assertEqual(totals.additions, 11 + 11 + 10)

    def test_dropped_repos_leave_the_total(self):
        history = FakeHistory({'me/a': [('c1', 1, code(5))], 'me/b': [('c1', 1, code(7))]})
        self.tally([Repo('me/a', 1), Repo('me/b', 1)], history)
        totals = self.tally([Repo('me/a', 1)], history)
        self.assertEqual(totals.additions, 5)

    def test_reads_existing_cache_format(self):
        key = hashlib.sha256(b'me/a').hexdigest()
        with open(self.cache, 'w') as f:
            f.writelines(['comment\n'] * 7)
            f.write(f'{key} 3 2 40 10 c2\n')
            f.write('stale-five-field-row 1 1 1 1\n')
        history = FakeHistory({'me/a': [('c3', 1, code(1)), ('c2', 1, code(99))]})
        totals = self.tally([Repo('me/a', 4)], history)
        self.assertEqual((totals.additions, totals.deletions, totals.commits), (41, 10, 3))
        with open(self.cache) as f:
            lines = f.readlines()
        self.assertEqual(lines[:7], ['comment\n'] * 7)
        self.assertEqual(lines[7], f'{key} 4 3 41 10 c3\n')


class ExcludesTests(unittest.TestCase):
    def test_parses_globs_and_comments(self):
        with tempfile.NamedTemporaryFile('w', suffix='.txt', delete=False) as f:
            f.write('# comment\n\n*Cargo.lock\n  *node_modules/*  \n')
        try:
            self.assertEqual(loc_ledger.load_excludes(f.name), ['*cargo.lock', '*node_modules/*'])
        finally:
            os.unlink(f.name)

    def test_missing_file_is_empty(self):
        self.assertEqual(loc_ledger.load_excludes('/nonexistent/excludes.txt'), [])


if __name__ == '__main__':
    unittest.main()
