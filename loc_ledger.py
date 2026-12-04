"""
The LOC ledger: how many lines of code I have written across every repository,
counted incrementally and remembered between runs.

One entry point, `tally`. Everything that has historically gone wrong with
this number lives behind it:

- Only my non-merge commits count. GitHub reports a merge's diff as the whole
  merged branch, which roughly triples the total if merges are included.
- Generated / vendored / lockfile paths are excluded by glob.
- A repository is only revisited when its commit total moves, and then only
  commits newer than the last one counted are fetched. If the cached newest
  commit is no longer in history (force push, rebase) the repo is recounted.
- A failed fetch must never be recorded as "0 lines": the cache is saved with
  everything known so far and the error propagates.

The cache file keeps the original on-disk format, so existing caches resume.
"""
import fnmatch
import hashlib
from dataclasses import dataclass
from typing import Iterable, Optional, Protocol

COMMENT_SIZE = 7
DEFAULT_COMMENT = ['This line is a comment block. Write whatever you want here.\n'] * COMMENT_SIZE
NO_SHA = '-'


@dataclass(frozen=True)
class Repo:
    name: str                     # "owner/name"
    total_commits: Optional[int]  # on the default branch; None for an empty repo


@dataclass(frozen=True)
class Commit:
    sha: str
    parents: int


@dataclass(frozen=True)
class FileChange:
    filename: str
    additions: int
    deletions: int


class CommitHistory(Protocol):
    def commits(self, repo: str) -> Iterable[Commit]:
        """My commits on the default branch, newest first, each sha once."""

    def changes(self, repo: str, sha: str) -> Optional[list]:
        """The FileChanges of one commit, or None if GitHub cannot diff it."""


@dataclass(frozen=True)
class Totals:
    additions: int
    deletions: int
    commits: int
    all_cached: bool  # True when no repository needed fetching

    @property
    def net(self):
        return self.additions - self.deletions


def tally(repos, history, cache_path, excludes=(), force=False):
    """
    Brings the cache up to date for `repos` and returns the Totals across them.
    Repositories that no longer appear in `repos` drop out of the cache.
    """
    comment, rows = _read(cache_path)
    order, all_cached = [], True

    for repo in repos:
        key = hashlib.sha256(repo.name.encode('utf-8')).hexdigest()
        order.append(key)

        if repo.total_commits is None:
            rows[key] = _Row(0, 0, 0, 0, NO_SHA)
            continue

        row = rows.get(key)
        if row is not None and row.total_commits == repo.total_commits and not force:
            continue

        all_cached = False
        try:
            rows[key] = _recount(repo, None if force else row, history, excludes)
        except Exception:
            # Keep every row we have, including repos not reached yet.
            _write(cache_path, comment, rows, order + [k for k in rows if k not in order])
            raise

    _write(cache_path, comment, rows, order)
    counted = [rows[k] for k in order]
    return Totals(
        additions=sum(r.additions for r in counted),
        deletions=sum(r.deletions for r in counted),
        commits=sum(r.my_commits for r in counted),
        all_cached=all_cached,
    )


def load_excludes(path):
    """fnmatch globs from a file, one per line, '#' comments allowed."""
    try:
        with open(path) as f:
            lines = [line.strip() for line in f]
    except FileNotFoundError:
        return []
    return [line.lower() for line in lines if line and not line.startswith('#')]


# ---- implementation ---------------------------------------------------------

@dataclass(frozen=True)
class _Row:
    total_commits: int
    my_commits: int
    additions: int
    deletions: int
    newest: str  # newest counted sha, or NO_SHA

    def fields(self):
        return [self.total_commits, self.my_commits, self.additions, self.deletions, self.newest]


def _recount(repo, row, history, excludes):
    stop_at = row.newest if row is not None and row.newest != NO_SHA else None

    new_shas, resumed = [], False
    for commit in history.commits(repo.name):
        if commit.sha == stop_at:
            resumed = True
            break
        if commit.parents > 1:
            continue
        new_shas.append(commit.sha)

    if resumed:
        commits, additions, deletions = row.my_commits, row.additions, row.deletions
    else:
        commits = additions = deletions = 0

    for sha in new_shas:
        for change in history.changes(repo.name, sha) or []:
            if _excluded(change.filename, excludes):
                continue
            additions += change.additions
            deletions += change.deletions

    newest = new_shas[0] if new_shas else (stop_at or NO_SHA)
    return _Row(repo.total_commits, commits + len(new_shas), additions, deletions, newest)


def _excluded(path, excludes):
    path = path.lower()
    return any(fnmatch.fnmatch(path, pattern) for pattern in excludes)


def _read(cache_path):
    """
    Rows are keyed by sha256(repo name). Rows that are not exactly six fields
    (an older format) are ignored, so those repos get recounted once.
    """
    try:
        with open(cache_path) as f:
            lines = f.readlines()
    except FileNotFoundError:
        return list(DEFAULT_COMMENT), {}

    rows = {}
    for line in lines[COMMENT_SIZE:]:
        fields = line.split()
        if len(fields) == 6:
            rows[fields[0]] = _Row(*(int(v) for v in fields[1:5]), fields[5])
    return lines[:COMMENT_SIZE], rows


def _write(cache_path, comment, rows, order):
    with open(cache_path, 'w') as f:
        f.writelines(comment)
        for key in order:
            f.write(key + ' ' + ' '.join(str(v) for v in rows[key].fields()) + '\n')
