import asyncio
from pathlib import Path
import json
from types import MappingProxyType, SimpleNamespace

from piazza_api.exceptions import (
    AuthenticationError,
    NotAuthenticatedError,
    RequestError,
)
import pytest
import requests
from requests.cookies import CookieConflictError

from ask_piazza.config import PiazzaConfig
import ask_piazza.services.piazza.client as client_module
from ask_piazza.services.piazza.client import (
    PiazzaAuthenticationError,
    PiazzaClient,
    PiazzaClientError,
    PiazzaResponseError,
    PiazzaTimeoutError,
)
from ask_piazza.services.piazza.session import save_session
from tests.support import LEAK_SENTINEL, assert_sensitive_value_absent


def config():
    return PiazzaConfig(
        email="student@example.edu",
        password="private-password",
        courses=MappingProxyType({"abc123": "CMSC 132"}),
        session_file=Path("unused-session.json"),
    )


class FakeNetwork:
    def __init__(self):
        self.filtered_calls = []
        self.feed_filters = SimpleNamespace(
            unread=lambda: ("updated", None),
            following=lambda: ("following", None),
            folder=lambda folder_name: ("folder", folder_name),
        )

    def get_feed(self, limit, offset):
        assert (limit, offset) == (10, 0)
        return {"feed": [{"id": 1}]}

    def get_post(self, post_number):
        return {"nr": post_number, "subject": "Question"}

    def search_feed(self, query):
        assert query == "exam"
        return {"results": [{"id": 2}]}

    def get_filtered_feed(self, feed_filter):
        self.filtered_calls.append(feed_filter)
        return {"posts": [{"id": 3}]}


class FakeRPC:
    def __init__(self, response):
        self.response = response
        self.calls = []

    def request(self, method, data=None, nid=None):
        self.calls.append((method, data, nid))
        return self.response


class FakePiazza:
    def __init__(self, rpc=None):
        self.fake_network = FakeNetwork()
        self._rpc_api = rpc

    def get_user_status(self):
        return {"id": "me", "networks": [{"id": "abc123"}]}

    def network(self, course_id):
        assert course_id == "abc123"
        return self.fake_network


class FakeTime:
    """A clock that only moves when something sleeps or ``now`` is changed."""

    def __init__(self):
        self.now = 100.0
        self.sleeps = []

    def clock(self):
        return self.now

    async def sleep(self, seconds):
        self.sleeps.append(seconds)
        self.now += seconds


def test_client_adapts_supported_read_operations_without_live_requests():
    time = FakeTime()
    client = PiazzaClient(config(), clock=time.clock, sleep=time.sleep)
    client._piazza = FakePiazza()

    courses = asyncio.run(client.list_courses())
    assert [course["nid"] for course in courses] == ["abc123"]
    assert asyncio.run(client.list_posts("abc123", 10, 0)) == [{"id": 1}]
    assert asyncio.run(client.get_post("abc123", 7))["nr"] == 7
    assert asyncio.run(client.search_posts("abc123", "exam")) == [{"id": 2}]


@pytest.mark.parametrize(
    ("filter_name", "folder_name", "expected_filter"),
    [
        ("updated", None, ("updated", None)),
        ("following", None, ("following", None)),
        ("folder", "Exam Review", ("folder", "Exam Review")),
    ],
)
def test_client_adapts_one_filtered_feed_per_call(
    filter_name,
    folder_name,
    expected_filter,
):
    piazza = FakePiazza()
    client = PiazzaClient(config())
    client._piazza = piazza

    result = asyncio.run(
        client.list_filtered_posts("abc123", filter_name, folder_name)
    )

    assert result == [{"id": 3}]
    assert piazza.fake_network.filtered_calls == [expected_filter]


@pytest.mark.parametrize(
    "payload",
    [
        [{"id": 3}],
        {"feed": [{"id": 3}]},
        {"posts": [{"id": 3}]},
        {"results": [{"id": 3}]},
    ],
)
def test_client_accepts_filtered_feed_envelopes(payload):
    class FilteredNetwork(FakeNetwork):
        def get_filtered_feed(self, feed_filter):
            return payload

    piazza = FakePiazza()
    piazza.fake_network = FilteredNetwork()
    client = PiazzaClient(config())
    client._piazza = piazza

    assert asyncio.run(
        client.list_filtered_posts("abc123", "following", None)
    ) == [{"id": 3}]


def test_client_rejects_malformed_filtered_feed_shape():
    class InvalidFilteredNetwork(FakeNetwork):
        def get_filtered_feed(self, feed_filter):
            return {"unexpected": []}

    piazza = FakePiazza()
    piazza.fake_network = InvalidFilteredNetwork()
    client = PiazzaClient(config())
    client._piazza = piazza

    with pytest.raises(PiazzaResponseError, match="invalid filtered Piazza feed"):
        asyncio.run(client.list_filtered_posts("abc123", "following", None))


def test_client_rejects_malformed_feed_shape():
    class InvalidNetwork(FakeNetwork):
        def get_feed(self, limit, offset):
            return {"unexpected": []}

    class InvalidPiazza(FakePiazza):
        def network(self, course_id):
            return InvalidNetwork()

    client = PiazzaClient(config())
    client._piazza = InvalidPiazza()

    with pytest.raises(PiazzaResponseError, match="invalid Piazza feed"):
        asyncio.run(client.list_posts("abc123", 10, 0))


@pytest.mark.parametrize("filter_name", ["unread", "unanswered"])
def test_client_requests_filters_the_library_lacks(filter_name):
    rpc = FakeRPC({"error": None, "result": {"feed": [{"nr": 3}]}})
    client = PiazzaClient(config())
    client._piazza = FakePiazza(rpc)

    result = asyncio.run(
        client.list_filtered_posts("abc123", filter_name, None)
    )

    assert result == [{"nr": 3}]
    assert rpc.calls == [
        (
            "network.filter_feed",
            {"sort": "updated", filter_name: 1},
            "abc123",
        )
    ]


@pytest.mark.parametrize("wrap", [lambda text: {"error": text}, lambda text: text])
def test_client_hides_upstream_text_when_a_filter_is_rejected(wrap):
    sentinel = "UPSTREAM_FILTER_ERROR_SENTINEL_51C2"
    client = PiazzaClient(config())
    client._piazza = FakePiazza(FakeRPC(wrap(sentinel)))

    with pytest.raises(PiazzaResponseError, match="rejected") as error:
        asyncio.run(client.list_filtered_posts("abc123", "unread", None))

    assert_sensitive_value_absent(error.value, sentinel)


def test_client_keeps_course_fields_the_library_drops():
    class StatusPiazza(FakePiazza):
        def get_user_status(self):
            return {
                "id": "me",
                "networks": [
                    {
                        "id": "abc123",
                        "name": "Object-Oriented Programming II",
                        "course_number": "CMSC 132",
                        "term": "Fall 2026",
                        "status": "active",
                        "folders": ["exam"],
                        "prof_hash": {"me": {}},
                    },
                    {"id": "xyz789", "prof_hash": ["someone"]},
                    {"id": "no-staff"},
                    "malformed",
                ],
            }

    client = PiazzaClient(config())
    client._piazza = StatusPiazza()

    courses = asyncio.run(client.list_courses())

    assert courses[0] == {
        "nid": "abc123",
        "name": "Object-Oriented Programming II",
        "num": "CMSC 132",
        "term": "Fall 2026",
        "status": "active",
        "folders": ["exam"],
        "is_ta": True,
    }
    assert [course["is_ta"] for course in courses] == [True, False, None]


class ScriptedRPC:
    """Stand in for one logged-in connection; a script entry may be raised."""

    def __init__(self, world):
        self.world = world
        self.cookies = None

    def user_login(self, email, password):
        self.world.logins.append((email, password))
        self._play(self.world.login_script)

    def set_cookies(self, cookies):
        self.cookies = cookies
        self.world.logins.append(cookies)

    @staticmethod
    def _play(script, default=None):
        result = script.pop(0) if script else default
        if isinstance(result, Exception):
            raise result
        return result


class ScriptedPiazza:
    def __init__(self, piazza_rpc):
        self.rpc = piazza_rpc
        self.world = piazza_rpc.world

    def get_user_status(self):
        self.world.probes += 1
        return self.rpc._play(self.world.status_script, {"id": "me"})

    def network(self, course_id):
        return self

    def get_post(self, post_number):
        self.world.requests += 1
        return self.rpc._play(self.world.request_script, {"nr": post_number})


@pytest.fixture
def world(monkeypatch):
    """Record every login and request, and script how Piazza responds."""
    scripted = SimpleNamespace(
        logins=[],
        login_script=[],
        status_script=[],
        request_script=[],
        probes=0,
        requests=0,
    )
    monkeypatch.setattr(
        client_module, "create_rpc", lambda timeout: ScriptedRPC(scripted)
    )
    monkeypatch.setattr(client_module, "Piazza", ScriptedPiazza)
    return scripted


def session_client(tmp_path, session_id="saved-session"):
    time = FakeTime()
    path = tmp_path / "session.json"
    if session_id is not None:
        save_session(path, session_id)
    return PiazzaClient(
        PiazzaConfig(
            email=None, password=None, courses=None, session_file=path
        ),
        clock=time.clock,
        sleep=time.sleep,
    )


EXPIRED = [
    NotAuthenticatedError(LEAK_SENTINEL),
    AuthenticationError(LEAK_SENTINEL),
    CookieConflictError(LEAK_SENTINEL),
]
UNREACHABLE = requests.ConnectionError(LEAK_SENTINEL)
BAD_JSON = requests.exceptions.JSONDecodeError(LEAK_SENTINEL, "", 0)
REJECTED = RequestError(LEAK_SENTINEL)


@pytest.mark.parametrize("failure", EXPIRED)
def test_expired_session_is_renewed_once_without_a_probe(world, failure):
    world.request_script = [failure]

    post = asyncio.run(PiazzaClient(config()).get_post("abc123", 7))

    assert post == {"nr": 7}
    assert world.logins == [("student@example.edu", "private-password")] * 2
    assert (world.requests, world.probes) == (2, 0)


@pytest.mark.parametrize("failure", [REJECTED, BAD_JSON, ValueError("bad")])
@pytest.mark.parametrize("status", [REJECTED, BAD_JSON, {}, None])
def test_ambiguous_failure_renews_the_session_if_the_probe_fails(
    world, failure, status
):
    world.request_script = [failure]
    world.status_script = [status]

    # ``None`` would mean the default status, so script it as a non-dictionary.
    if status is None:
        world.status_script = ["not a status"]
    post = asyncio.run(PiazzaClient(config()).get_post("abc123", 7))

    assert post == {"nr": 7}
    assert (len(world.logins), world.requests, world.probes) == (2, 2, 1)


@pytest.mark.parametrize(
    ("failure", "status", "error_type", "message", "probes"),
    [
        (REJECTED, {"id": "me"}, PiazzaClientError, "rejected the request", 1),
        (BAD_JSON, {"id": "me"}, PiazzaResponseError, "invalid response", 1),
        (REJECTED, UNREACHABLE, PiazzaClientError, "Unable to reach", 1),
        (REJECTED, requests.Timeout(), PiazzaTimeoutError, "timed out", 1),
        (UNREACHABLE, None, PiazzaClientError, "Unable to reach", 0),
        (
            requests.ConnectTimeout(LEAK_SENTINEL),
            None,
            PiazzaTimeoutError,
            "timed out",
            0,
        ),
        (KeyError(LEAK_SENTINEL), None, PiazzaClientError, "Unable to load", 0),
    ],
)
def test_other_request_failures_are_reported_without_a_retry(
    world, failure, status, error_type, message, probes
):
    world.request_script = [failure]
    world.status_script = [status] if status is not None else []

    with pytest.raises(error_type, match=message) as error:
        asyncio.run(PiazzaClient(config()).get_post("abc123", 7))

    assert type(error.value) is error_type
    assert (len(world.logins), world.requests, world.probes) == (1, 1, probes)
    assert_sensitive_value_absent(error.value, LEAK_SENTINEL)


@pytest.mark.parametrize(
    ("failure", "error_type", "message"),
    [
        (AuthenticationError(LEAK_SENTINEL), PiazzaAuthenticationError, "authenticate"),
        (REJECTED, PiazzaAuthenticationError, "authenticate"),
        (BAD_JSON, PiazzaAuthenticationError, "authenticate"),
        (IndexError(LEAK_SENTINEL), PiazzaAuthenticationError, "authenticate"),
        (UNREACHABLE, PiazzaClientError, "Unable to reach"),
        (requests.ReadTimeout(LEAK_SENTINEL), PiazzaTimeoutError, "timed out"),
    ],
)
def test_failed_login_is_sent_only_once(world, failure, error_type, message):
    world.login_script = [failure]

    with pytest.raises(error_type, match=message) as error:
        asyncio.run(PiazzaClient(config()).get_post("abc123", 7))

    assert type(error.value) is error_type
    assert (len(world.logins), world.requests, world.probes) == (1, 0, 0)
    assert_sensitive_value_absent(error.value, LEAK_SENTINEL)


def test_password_login_that_keeps_expiring_stops_after_two_attempts(world):
    world.request_script = [NotAuthenticatedError(), NotAuthenticatedError()]

    with pytest.raises(PiazzaAuthenticationError, match="Unable to authenticate"):
        asyncio.run(PiazzaClient(config()).get_post("abc123", 7))

    assert (len(world.logins), world.requests) == (2, 2)


def test_saved_session_that_keeps_expiring_says_how_to_log_in(world, tmp_path):
    world.request_script = [NotAuthenticatedError(), NotAuthenticatedError()]

    with pytest.raises(PiazzaAuthenticationError, match="ask-piazza login"):
        asyncio.run(session_client(tmp_path).get_post("abc123", 7))

    assert world.logins == [{"session_id": "saved-session"}] * 2


def test_new_login_is_picked_up_without_a_restart(world, tmp_path):
    client = session_client(tmp_path, session_id=None)

    with pytest.raises(PiazzaAuthenticationError, match="Not logged in"):
        asyncio.run(client.get_post("abc123", 7))
    save_session(tmp_path / "session.json", "first")
    asyncio.run(client.get_post("abc123", 7))
    save_session(tmp_path / "session.json", "second")
    world.request_script = [NotAuthenticatedError()]
    asyncio.run(client.get_post("abc123", 7))

    assert world.logins == [{"session_id": "first"}, {"session_id": "second"}]


@pytest.mark.parametrize("status", ["not a status", {}, {"networks": []}])
def test_course_list_treats_an_anonymous_status_as_expired(world, status):
    world.status_script = [status, {"id": "me", "networks": [{"id": "abc123"}]}]

    courses = asyncio.run(PiazzaClient(config()).list_courses())

    assert [course["nid"] for course in courses] == ["abc123"]
    assert len(world.logins) == 2


def test_course_list_rejects_a_status_without_networks(world):
    world.status_script = [{"id": "me"}]

    with pytest.raises(PiazzaResponseError, match="invalid course list"):
        asyncio.run(PiazzaClient(config()).list_courses())

    assert len(world.logins) == 1


def test_operations_start_at_least_half_a_second_apart(world):
    time = FakeTime()
    client = PiazzaClient(config(), clock=time.clock, sleep=time.sleep)

    asyncio.run(client.get_post("abc123", 1))
    time.now += 0.125
    asyncio.run(client.get_post("abc123", 2))
    asyncio.run(client.get_post("abc123", 3))
    time.now += 0.5
    asyncio.run(client.get_post("abc123", 4))

    assert time.sleeps == [0.375, 0.5]


def test_probe_and_renewed_login_are_not_spaced(world):
    time = FakeTime()
    client = PiazzaClient(config(), clock=time.clock, sleep=time.sleep)
    world.request_script = [REJECTED]
    world.status_script = [{}]

    asyncio.run(client.get_post("abc123", 1))

    assert (len(world.logins), world.requests, world.probes) == (2, 2, 1)
    assert time.sleeps == []
