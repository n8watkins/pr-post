"""The GitHub collector's HTTP handling: a GitHub server error must not sink the whole run.

On 2026-12-13 one 502 on page 3 of a busy person's public events ended the
paper's collect run before the other people were written.
"""

import datetime as dt
import io
import json
import unittest
import urllib.error
from email.message import Message
from unittest import mock

import helpers  # noqa: F401  (puts scripts/ on the path)
import collect


def http_error(code, body=b'{"message": "Server Error"}'):
    return urllib.error.HTTPError("https://api.github.com/x", code, "error", Message(), io.BytesIO(body))


class Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def ok(data):
    return Response(json.dumps(data).encode())


class Get(unittest.TestCase):
    def setUp(self):
        self.slept = []
        patcher = mock.patch.object(collect.time, "sleep", self.slept.append)
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_a_server_error_is_tried_again(self):
        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=[http_error(502), ok([1])]):
            self.assertEqual(collect.get("/users/x/events/public"), [1])
        self.assertEqual(self.slept, [collect.SERVER_ERROR_WAITS[0]])

    def test_a_server_error_that_stays_raises_after_three_tries(self):
        opener = mock.Mock(side_effect=[http_error(502), http_error(503), http_error(502)])
        with mock.patch.object(collect.urllib.request, "urlopen", opener):
            with self.assertRaises(collect.GitHubError) as caught:
                collect.get("/users/x/events/public")
        self.assertEqual(opener.call_count, collect.ATTEMPTS)
        self.assertIn("GitHub API 502", str(caught.exception))
        self.assertIsInstance(caught.exception, SystemExit)  # uncaught, it still ends the run with its message

    def test_not_found_is_none_and_other_client_errors_are_not_retried(self):
        with mock.patch.object(collect.urllib.request, "urlopen", side_effect=[http_error(404)]):
            self.assertIsNone(collect.get("/repos/gone/repo"))
        opener = mock.Mock(side_effect=[http_error(422)])
        with mock.patch.object(collect.urllib.request, "urlopen", opener), self.assertRaises(collect.GitHubError):
            collect.get("/search/issues")
        self.assertEqual(opener.call_count, 1)
        self.assertEqual(self.slept, [])


class EventsFailure(unittest.TestCase):
    """A failing events page ends the paging for that person; the rest of the collection goes on."""

    def test_the_run_goes_on_with_the_pages_already_read(self):
        today = dt.date.today().isoformat()
        page1 = [{"created_at": f"{today}T10:00:00Z", "repo": {"name": "u/busy"}, "type": "PushEvent"}] * 100

        def fake_get(path, params=None):
            if path.endswith("/events/public"):
                if params["page"] == 1:
                    return page1
                raise collect.GitHubError("GitHub API 502 on events page 2")
            if path.startswith("/repos/"):
                return {"full_name": "u/busy", "created_at": "2020-01-01T00:00:00Z", "html_url": "https://github.com/u/busy"}
            return []

        person = {"id": "u", "github": "u", "orgs": [], "youtube_channel_id": None}
        with mock.patch.object(collect, "get", fake_get), \
                mock.patch.object(collect, "search", return_value=([], 0)), \
                mock.patch.object(collect, "contributions", return_value=None), \
                mock.patch.object(collect, "social_links", return_value=[]), \
                mock.patch("sys.stderr"):
            out = collect.collect_person(person, dt.date.today() - dt.timedelta(days=8))
        self.assertEqual(out["github"]["events_by_repo"], {"u/busy": {"PushEvent": 100}})
        self.assertEqual(out["errors"], [{"source": "github-events", "message": "GitHub API 502 on events page 2"}])


if __name__ == "__main__":
    unittest.main()
