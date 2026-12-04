"""
Collects my GitHub stats and renders them into profile.svg.

Environment:
  ACCESS_TOKEN   must be a *classic* personal access token with the `repo` scope.
                 A fine-grained PAT will not work here. Fine-grained tokens can
                 only reach repositories owned by the token's own account, or by
                 an organization that has approved them -- they can never reach a
                 private repository on *another user's* account where you are
                 only a collaborator. swamsy/nexus-scraper and swamsy/nexusodds
                 are exactly that, so a fine-grained token reports 7 repos and
                 misses ~660 of my commits. The classic `repo` scope covers
                 collaborator repos.
  USER_NAME      the GitHub login, e.g. 'swandavid'.
  AUTHOR_EMAILS  optional comma-separated git author emails that are not linked
                 to the GitHub account. Commits made with these show up as
                 author.user == null in the API, so without listing them here
                 they are silently attributed to nobody.

Card facts (name, role, contact rows) live in profile.toml.
"""
import base64
import datetime
import hashlib
import os

import loc_ledger
import profile_facts
import render
from github_client import GitHubClient, GitHubError, RequestsTransport
from loc_ledger import Commit, FileChange, Repo
from run_report import RunReport

UNKNOWN_LANGUAGE_COLOR = '#8b949e'


# ---- GitHub queries ---------------------------------------------------------

def user_id(client, login):
    """The account's GraphQL node id, which commit-history author filters use."""
    query = '''
    query($login: String!) {
        user(login: $login) { id }
    }'''
    return client.graphql(query, {'login': login}, 'user_getter')['user']['id']


def follower_count(client, login):
    query = '''
    query($login: String!) {
        user(login: $login) { followers { totalCount } }
    }'''
    return int(client.graphql(query, {'login': login}, 'follower_getter')['user']['followers']['totalCount'])


def repository_list(client, login, affiliations):
    """
    Every repository I own, collaborate on, or am an organization member of,
    as {'name', 'stars', 'total_commits'} dicts. One paginated walk.
    """
    query = '''
    query ($affiliations: [RepositoryAffiliation], $login: String!, $cursor: String) {
        user(login: $login) {
            repositories(first: 60, after: $cursor, ownerAffiliations: $affiliations) {
                edges {
                    node {
                        nameWithOwner
                        stargazers { totalCount }
                        defaultBranchRef {
                            target { ... on Commit { history { totalCount } } }
                        }
                    }
                }
                pageInfo { endCursor hasNextPage }
            }
        }
    }'''
    repos = []
    for edge in client.paginate(query, {'affiliations': affiliations, 'login': login},
                                ['user', 'repositories'], 'graph_repos_stars'):
        node = (edge or {}).get('node')
        if not node:
            continue
        branch = node.get('defaultBranchRef')  # None for an empty repo
        repos.append({
            'name': node['nameWithOwner'],
            'stars': (node.get('stargazers') or {}).get('totalCount', 0),
            'total_commits': branch['target']['history']['totalCount'] if branch else None,
        })
    return repos


def owned_repos(repos, login):
    """Repositories under my own account, filtered rather than re-queried."""
    prefix = login.lower() + '/'
    return [repo for repo in repos if repo['name'].lower().startswith(prefix)]


def languages(client, login):
    """
    Language share by bytes across owned and collaborator repos -- the same
    measure GitHub's own repo bars use -- with GitHub's brand colour for each.
    """
    query = '''
    query($login: String!, $cursor: String) {
        user(login: $login) {
            repositories(first: 100, after: $cursor, ownerAffiliations: [OWNER, COLLABORATOR]) {
                edges {
                    node {
                        languages(first: 10, orderBy: {field: SIZE, direction: DESC}) {
                            edges { size node { name color } }
                        }
                    }
                }
                pageInfo { endCursor hasNextPage }
            }
        }
    }'''
    sizes, colors = {}, {}
    for edge in client.paginate(query, {'login': login}, ['user', 'repositories'], 'profile_stats'):
        for lang in edge['node']['languages']['edges']:
            name = lang['node']['name']
            sizes[name] = sizes.get(name, 0) + lang['size']
            colors[name] = lang['node']['color'] or UNKNOWN_LANGUAGE_COLOR
    total = sum(sizes.values()) or 1
    return [
        {'name': name, 'pct': 100.0 * size / total, 'color': colors[name]}
        for name, size in sorted(sizes.items(), key=lambda item: -item[1])
    ]


def activity(client, login):
    """The last year of contributions: weekly totals and the overall count."""
    query = '''
    query($login: String!) {
        user(login: $login) {
            contributionsCollection {
                contributionCalendar {
                    totalContributions
                    weeks { contributionDays { contributionCount } }
                }
            }
        }
    }'''
    calendar = client.graphql(query, {'login': login}, 'profile_stats')['user']['contributionsCollection']['contributionCalendar']
    weeks = [sum(day['contributionCount'] for day in week['contributionDays']) for week in calendar['weeks']]
    return weeks, calendar['totalContributions']


def avatar_data_uri(client, login):
    """
    The account's avatar as a data: URI. An SVG rendered through GitHub's image
    proxy cannot reference anything external, so the portrait is embedded.
    """
    try:
        png = client.download(f'https://github.com/{login}.png?size=400', 'avatar')
    except GitHubError as error:
        print('   avatar unavailable, falling back to initials:', error)
        return None
    return 'data:image/png;base64,' + base64.b64encode(png).decode('ascii')


class GitHubHistory:
    """
    The LOC ledger's CommitHistory, backed by GitHub.

    GitHub ANDs the fields of a single CommitAuthor, so an {id, emails} filter
    matches nothing. Each identity is walked in turn and commits are yielded
    once each, in case a commit matches more than one.
    """
    COMMITS = '''
    query ($repo_name: String!, $owner: String!, $cursor: String, $author: CommitAuthor!) {
        repository(name: $repo_name, owner: $owner) {
            defaultBranchRef {
                target {
                    ... on Commit {
                        history(first: 100, after: $cursor, author: $author) {
                            edges { node { ... on Commit { oid parents { totalCount } } } }
                            pageInfo { endCursor hasNextPage }
                        }
                    }
                }
            }
        }
    }'''

    def __init__(self, client, owner_id, emails=()):
        self.client = client
        self.authors = [{'id': owner_id}] + ([{'emails': list(emails)}] if emails else [])

    def commits(self, repo):
        owner, name = repo.split('/')
        seen = set()
        for author in self.authors:
            edges = self.client.paginate(
                self.COMMITS, {'repo_name': name, 'owner': owner, 'author': author},
                ['repository', 'defaultBranchRef', 'target', 'history'], 'recursive_loc',
                empty_if_null=('defaultBranchRef',))
            for edge in edges:
                node = edge['node']
                if node is None or node['oid'] in seen:
                    continue
                seen.add(node['oid'])
                yield Commit(node['oid'], node['parents']['totalCount'])

    def changes(self, repo, sha):
        # GraphQL exposes a commit's totals but not its per-file breakdown, so
        # this is one REST request per commit -- the ledger only asks for new ones.
        commit = self.client.rest(f'/repos/{repo}/commits/{sha}', 'commit_files')
        if commit is None:
            print('   commit diff unavailable:', repo, sha[:8])
            return None
        return [FileChange(f['filename'], f.get('additions', 0), f.get('deletions', 0))
                for f in commit.get('files') or []]


# ---- build ------------------------------------------------------------------

def main():
    login = os.environ['USER_NAME']
    emails = [e.strip() for e in os.environ.get('AUTHOR_EMAILS', '').split(',') if e.strip()]
    client = GitHubClient(RequestsTransport(os.environ['ACCESS_TOKEN']))
    report = RunReport()
    print('Calculation times:')

    with report.step('account data'):
        owner_id = user_id(client, login)

    with report.step('repository list'):
        all_repos = repository_list(client, login, ['OWNER', 'COLLABORATOR', 'ORGANIZATION_MEMBER'])
    my_repos = owned_repos(all_repos, login)

    with report.step('LOC') as step:
        # The cache is named after a hash of the login, so several users can
        # share one checkout without clobbering each other.
        loc = loc_ledger.tally(
            [Repo(r['name'], r['total_commits']) for r in all_repos],
            GitHubHistory(client, owner_id, emails),
            cache_path='cache/' + hashlib.sha256(login.encode('utf-8')).hexdigest() + '.txt',
            excludes=loc_ledger.load_excludes('cache/exclude_paths.txt'),
        )
        step.label = 'LOC (cached)' if loc.all_cached else 'LOC (no cache)'

    with report.step('follower counter'):
        followers = follower_count(client, login)

    with report.step('languages/activity'):
        langs = languages(client, login)
        weeks, contributions = activity(client, login)

    with report.step('avatar'):
        avatar = avatar_data_uri(client, login)

    facts = profile_facts.load('profile.toml', datetime.date.today())
    render.write('profile.svg', {
        **facts,
        'login': login,
        'avatar': avatar,
        'repos': len(my_repos),
        'contrib': len(all_repos),
        'commits': loc.commits,
        'followers': followers,
        'stars': sum(r['stars'] for r in my_repos),
        'loc_add': loc.additions,
        'loc_del': loc.deletions,
        'loc_net': loc.net,
        'languages': langs,
        'weeks': weeks,
        'contributions': contributions,
    })

    report.summary(client.calls)


if __name__ == '__main__':
    main()
