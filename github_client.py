"""
The one module that talks to GitHub.

Callers get three verbs: `graphql`, `paginate` and `rest` (plus `download`
for raw bytes). Auth, retry with backoff, rate-limit handling, partial GraphQL
errors and per-label call counting all live here, so no caller has to know
which status codes are transient or remember to bump a counter.

The seam is the transport: `RequestsTransport` in production, a scripted fake
in tests. Both satisfy `send(method, url, json) -> (status, body_bytes)` and
raise `TransportError` when no response arrived at all.
"""
import collections
import json as jsonlib
import time

API = 'https://api.github.com'
RETRYABLE = (502, 503, 504)
RATE_LIMITED = (403, 429)


class GitHubError(Exception):
    """GitHub could not give us an answer we trust. Never read this as a zero."""


class TransportError(Exception):
    """The request never produced an HTTP response (DNS, timeout, reset...)."""


class RequestsTransport:
    """Production adapter: an authenticated requests.Session."""

    def __init__(self, token):
        import requests  # only the production adapter needs it
        self._requests = requests
        self.session = requests.Session()
        self.session.headers.update({'authorization': 'token ' + token})

    def send(self, method, url, json=None):
        try:
            response = self.session.request(method, url, json=json, timeout=30)
        except self._requests.exceptions.RequestException as error:
            raise TransportError(str(error)) from error
        return response.status_code, response.content


class _Retry(Exception):
    """Raised by a response parser to say 'that 200 was not a real answer'."""


class GitHubClient:
    def __init__(self, transport, retries=4, initial_delay=2, sleep=time.sleep, log=print):
        self.transport = transport
        self.retries = retries
        self.initial_delay = initial_delay
        self.sleep = sleep
        self.log = log
        self.calls = collections.Counter()

    # ---- interface ---------------------------------------------------------

    def graphql(self, query, variables, label='graphql'):
        """
        Runs one GraphQL query and returns its `data` dict.

        Partial errors (data present alongside an `errors` block, e.g. 'additions
        unavailable' on huge commits) are logged and the data returned: the
        affected fields come back null. A response with no data at all is
        retried, then raised -- never handed back as an empty result.
        """
        def parse(body):
            payload = jsonlib.loads(body)
            if payload.get('data') is None:
                raise _Retry(f'GraphQL query returned errors: {payload.get("errors")}')
            for error in payload.get('errors') or []:
                self.log('   partial GraphQL error:', error.get('message'), error.get('path'))
            return payload['data']

        _, data = self._request('POST', API + '/graphql', label,
                                json={'query': query, 'variables': variables}, parse=parse)
        return data

    def paginate(self, query, variables, path, label='graphql', empty_if_null=()):
        """
        Yields every edge of the connection found at `path` inside `data`,
        following `pageInfo` and passing `$cursor` to the query.

        Lazy: a caller that stops iterating early never fetches the next page.
        Keys listed in `empty_if_null` may be null, which means 'no edges' (an
        empty repository has no defaultBranchRef). Any other null is an error.
        """
        cursor = None
        while True:
            node = self.graphql(query, {**variables, 'cursor': cursor}, label)
            for key in path:
                node = node[key]
                if node is None:
                    if key in empty_if_null:
                        return
                    raise GitHubError(f'GraphQL returned null at {key!r} in {path}')
            yield from node['edges']
            if not node['pageInfo']['hasNextPage']:
                return
            cursor = node['pageInfo']['endCursor']

    def rest(self, path, label='rest'):
        """
        GET a REST endpoint and return its parsed JSON, or None on 422 (GitHub's
        'this diff is too large to compute' answer).
        """
        status, body = self._request('GET', API + path, label, passthrough=(422,))
        if status == 422:
            return None
        return jsonlib.loads(body)

    def download(self, url, label='download'):
        """GET any URL and return the raw bytes."""
        _, body = self._request('GET', url, label)
        return body

    # ---- implementation ----------------------------------------------------

    def _request(self, method, url, label, json=None, parse=None, passthrough=()):
        self.calls[label] += 1
        delay = self.initial_delay
        for attempt in range(1, self.retries + 1):
            last = attempt == self.retries
            try:
                status, body = self.transport.send(method, url, json)
            except TransportError as error:
                if last:
                    raise GitHubError(f'{method} {url} failed after {self.retries} attempts: {error}') from error
                reason = f'request failed ({error})'
            else:
                if status in passthrough:
                    return status, body
                if status == 200:
                    if parse is None:
                        return status, body
                    try:
                        return status, parse(body)
                    except _Retry as retry:
                        if last:
                            raise GitHubError(str(retry)) from None
                        reason = 'query errored'
                elif status in RATE_LIMITED:
                    raise GitHubError(f'Rate limited by the GitHub API ({status}): {body[:200]!r}')
                elif status in RETRYABLE and not last:
                    reason = f'received {status}'
                else:
                    raise GitHubError(f'{method} {url} failed with {status}: {body[:200]!r}')
            self.log(f'{reason}, retrying in {delay}s... (attempt {attempt}/{self.retries})')
            self.sleep(delay)
            delay *= 2
