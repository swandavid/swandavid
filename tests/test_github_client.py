import json
import unittest

from github_client import GitHubClient, GitHubError, TransportError


class ScriptedTransport:
    """Test adapter: replays a fixed list of responses (or exceptions)."""

    def __init__(self, *responses):
        self.responses = list(responses)
        self.sent = []

    def send(self, method, url, json=None):
        self.sent.append((method, url, json))
        response = self.responses.pop(0)
        if isinstance(response, Exception):
            raise response
        status, body = response
        if not isinstance(body, bytes):
            body = jsonlib_dumps(body)
        return status, body


def jsonlib_dumps(value):
    return json.dumps(value).encode()


def client(*responses):
    transport = ScriptedTransport(*responses)
    return GitHubClient(transport, sleep=lambda _: None, log=lambda *_: None), transport


def page(items, has_next, cursor=None):
    return (200, {'data': {'user': {'repositories': {
        'edges': items, 'pageInfo': {'hasNextPage': has_next, 'endCursor': cursor}}}}})


class GraphQLTests(unittest.TestCase):
    def test_returns_data(self):
        gh, _ = client((200, {'data': {'x': 1}}))
        self.assertEqual(gh.graphql('q', {}), {'x': 1})

    def test_partial_errors_still_return_data(self):
        gh, _ = client((200, {'data': {'x': None}, 'errors': [{'message': 'too big'}]}))
        self.assertEqual(gh.graphql('q', {}), {'x': None})

    def test_retries_transient_failures_then_succeeds(self):
        gh, transport = client((502, b''), TransportError('reset'), (200, {'errors': ['boom']}),
                               (200, {'data': {'ok': True}}))
        self.assertEqual(gh.graphql('q', {}), {'ok': True})
        self.assertEqual(len(transport.sent), 4)

    def test_no_data_after_all_retries_raises(self):
        gh, _ = client(*[(200, {'errors': ['boom']})] * 4)
        with self.assertRaises(GitHubError):
            gh.graphql('q', {})

    def test_rate_limit_raises_without_retry(self):
        for status in (403, 429):
            gh, transport = client((status, b'slow down'))
            with self.assertRaisesRegex(GitHubError, 'Rate limited'):
                gh.graphql('q', {})
            self.assertEqual(len(transport.sent), 1)

    def test_other_errors_raise_immediately(self):
        gh, _ = client((401, b'bad creds'))
        with self.assertRaises(GitHubError):
            gh.graphql('q', {})

    def test_counts_one_call_per_request_not_per_retry(self):
        gh, _ = client((503, b''), (200, {'data': {}}), (200, {'data': {}}))
        gh.graphql('q', {}, 'a')
        gh.graphql('q', {}, 'b')
        self.assertEqual(dict(gh.calls), {'a': 1, 'b': 1})


class PaginateTests(unittest.TestCase):
    def test_follows_cursor_across_pages(self):
        gh, transport = client(page([1, 2], True, 'c1'), page([3], False))
        items = list(gh.paginate('q', {'login': 'me'}, ['user', 'repositories'], 'repos'))
        self.assertEqual(items, [1, 2, 3])
        self.assertEqual([sent[2]['variables']['cursor'] for sent in transport.sent], [None, 'c1'])
        self.assertEqual(gh.calls['repos'], 2)

    def test_is_lazy(self):
        gh, transport = client(page([1, 2], True, 'c1'), page([3], False))
        for item in gh.paginate('q', {}, ['user', 'repositories']):
            break
        self.assertEqual(len(transport.sent), 1)

    def test_null_on_allowed_key_means_empty(self):
        gh, _ = client((200, {'data': {'repository': {'defaultBranchRef': None}}}))
        items = gh.paginate('q', {}, ['repository', 'defaultBranchRef', 'target'],
                            empty_if_null=('defaultBranchRef',))
        self.assertEqual(list(items), [])

    def test_null_elsewhere_raises(self):
        gh, _ = client((200, {'data': {'repository': None}}))
        with self.assertRaises(GitHubError):
            list(gh.paginate('q', {}, ['repository', 'defaultBranchRef'],
                             empty_if_null=('defaultBranchRef',)))


class RestTests(unittest.TestCase):
    def test_returns_json(self):
        gh, transport = client((200, {'files': []}))
        self.assertEqual(gh.rest('/repos/a/b/commits/x'), {'files': []})
        self.assertEqual(transport.sent[0][:2], ('GET', 'https://api.github.com/repos/a/b/commits/x'))

    def test_422_is_none(self):
        gh, _ = client((422, b'diff too large'))
        self.assertIsNone(gh.rest('/x'))

    def test_shares_the_retry_policy(self):
        gh, _ = client((504, b''), (200, {'ok': 1}))
        self.assertEqual(gh.rest('/x'), {'ok': 1})


if __name__ == '__main__':
    unittest.main()
