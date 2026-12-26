"""Tests for tools that combine several courses or threads."""

import asyncio
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from ask_piazza.config import PiazzaConfig
from ask_piazza.services.piazza import (
    PiazzaAuthenticationError,
    PiazzaClientError,
    PiazzaNormalizer,
    PiazzaResponseError,
    PiazzaTimeoutError,
    PiazzaValidationError,
)
from ask_piazza.services.piazza.service import PiazzaService


NOW = datetime(2026, 10, 2, 12, tzinfo=timezone.utc)
ALLOWLIST = {"b": "Biology", "a": "Algebra"}


class FakeClient:
    """Answer by course or post number; an exception answer is raised."""

    def __init__(self, feeds=None, searches=None, threads=None, courses=()):
        self.answers = {
            "posts": feeds or {},
            "search": searches or {},
            "post": threads or {},
            "courses": {None: list(courses)},
        }
        self.calls = []

    def _answer(self, operation, key):
        answer = self.answers[operation][key]
        if isinstance(answer, Exception):
            raise answer
        return answer

    async def list_courses(self):
        self.calls.append(("courses",))
        return self._answer("courses", None)

    async def list_posts(self, course_id, limit, offset):
        self.calls.append(("posts", course_id, limit, offset))
        return self._answer("posts", course_id)

    async def search_posts(self, course_id, query):
        self.calls.append(("search", course_id, query))
        return self._answer("search", course_id)

    async def get_post(self, course_id, post_number):
        self.calls.append(("post", course_id, post_number))
        return self._answer("post", post_number)


class Clock:
    def __init__(self):
        self.elapsed = 0

    def monotonic(self):
        return float(self.elapsed)

    def utc_now(self):
        return NOW + timedelta(seconds=self.elapsed)


def make_service(client, courses=ALLOWLIST):
    clock = Clock()
    service = PiazzaService(
        PiazzaConfig(
            email=None,
            password=None,
            courses=courses,
            session_file=Path("unused-session.json"),
        ),
        client,
        PiazzaNormalizer(),
        monotonic_provider=clock.monotonic,
        utc_now_provider=clock.utc_now,
    )
    return service, clock


def post(number, seconds_ago=None, pin=0):
    raw = {"id": number, "subject": f"Post {number}", "pin": pin}
    if seconds_ago is not None:
        raw["updated"] = (NOW - timedelta(seconds=seconds_ago)).isoformat()
    return raw


def thread(number, body="Body"):
    return {"nr": number, "subject": f"Post {number}", "content": body}


def numbers(result):
    return [
        (item["course_id"], item["post_number"]) for item in result["posts"]
    ]


HOUR = 3_600


def test_activity_merges_courses_newest_first_from_the_cutoff():
    client = FakeClient(
        feeds={
            "a": [post(1, HOUR), post(2, HOUR + 1), post(3, 60), post(4)],
            "b": [post(5, 30), post(6, 60), post(7, 60), {"id": "unusable"}],
        }
    )
    service, _ = make_service(client)

    result = asyncio.run(service.list_recent_activity(["b", "a"], hours=1))

    assert numbers(result) == [("b", 5), ("b", 7), ("b", 6), ("a", 3), ("a", 1)]
    assert result["since"] == "2026-10-02T11:00:00+00:00"
    assert (result["returned_count"], result["truncated"]) == (5, False)
    assert result["courses"] == [
        {
            "course_id": "b",
            "name": "Biology",
            "status": "ok",
            "error_code": None,
            "matched_count": 3,
            "undated_post_count": 0,
            "skipped_post_count": 1,
            "coverage_complete": True,
        },
        {
            "course_id": "a",
            "name": "Algebra",
            "status": "ok",
            "error_code": None,
            "matched_count": 2,
            "undated_post_count": 1,
            "skipped_post_count": 0,
            "coverage_complete": True,
        },
    ]
    assert client.calls == [("posts", "b", 100, 0), ("posts", "a", 100, 0)]


def test_activity_reports_matches_cut_by_max_results():
    client = FakeClient(feeds={"a": [post(1, 10), post(2, 5)]})
    service, _ = make_service(client)

    result = asyncio.run(service.list_recent_activity(["a"], max_results=1))

    assert numbers(result) == [("a", 2)]
    assert (result["returned_count"], result["truncated"]) == (1, True)
    assert result["courses"][0]["matched_count"] == 2


@pytest.mark.parametrize(
    ("size", "last", "complete"),
    [
        (99, post(999, 60), True),
        (100, post(999, 60), False),
        (100, post(999, 2 * HOUR), True),
        (100, post(999, 2 * HOUR, pin=1), False),
        (100, {**post(999, 2 * HOUR), "pin": None}, False),
        (100, post(999), False),
    ],
)
def test_activity_coverage_needs_proof_that_the_page_reached_the_cutoff(
    size, last, complete
):
    feed = [post(number, 60) for number in range(1, size)] + [last]
    service, _ = make_service(FakeClient(feeds={"a": feed}))

    result = asyncio.run(service.list_recent_activity(["a"], hours=1))

    assert len(feed) == size
    assert result["courses"][0]["coverage_complete"] is complete


def test_activity_reuses_one_feed_request_for_different_hours():
    client = FakeClient(feeds={"a": [post(1, 60), post(2, 2 * HOUR)]})
    service, clock = make_service(client)

    recent = asyncio.run(service.list_recent_activity(["a"], hours=1))
    clock.elapsed = 59
    longer = asyncio.run(service.list_recent_activity(["a"], hours=3))

    assert numbers(recent) == [("a", 1)]
    assert numbers(longer) == [("a", 1), ("a", 2)]
    assert client.calls == [("posts", "a", 100, 0)]


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (PiazzaTimeoutError("slow"), "timeout"),
        (PiazzaResponseError("odd"), "invalid_response"),
        (PiazzaClientError("down"), "unavailable"),
    ],
)
def test_one_failed_course_keeps_the_others(error, code):
    client = FakeClient(
        feeds={"a": error, "b": [post(1, 60)]},
        searches={"a": error, "b": [post(1)]},
    )
    service, _ = make_service(client)

    activity = asyncio.run(service.list_recent_activity(["a", "b"]))
    search = asyncio.run(service.search_all_courses("exam", ["a", "b"]))

    assert numbers(activity) == [("b", 1)]
    assert activity["courses"][0] == {
        "course_id": "a",
        "name": "Algebra",
        "status": "failed",
        "error_code": code,
        "matched_count": 0,
        "undated_post_count": 0,
        "skipped_post_count": 0,
        "coverage_complete": False,
    }
    assert search["returned_count"] == 1
    assert search["courses"][0] == {
        "course_id": "a",
        "name": "Algebra",
        "status": "failed",
        "error_code": code,
        "returned_count": 0,
        "truncated": False,
        "posts": [],
    }
    assert search["courses"][1]["status"] == "ok"


def run_activity(service):
    return service.list_recent_activity(["a", "b"])


def run_search(service):
    return service.search_all_courses("exam", ["a", "b"])


def run_batch(service):
    return service.get_posts("a", [1, 2])


@pytest.mark.parametrize("run", [run_activity, run_search, run_batch])
def test_the_first_error_is_raised_when_everything_fails(run):
    first, second = PiazzaTimeoutError("first"), PiazzaClientError("second")
    by_course = {"a": first, "b": second}
    client = FakeClient(by_course, by_course, {1: first, 2: second})
    service, _ = make_service(client)

    with pytest.raises(PiazzaTimeoutError, match="first"):
        asyncio.run(run(service))

    assert len(client.calls) == 2


@pytest.mark.parametrize("run", [run_activity, run_search, run_batch])
def test_a_login_problem_stops_at_once(run):
    login = PiazzaAuthenticationError("Log in again")
    by_course = {"a": login, "b": []}
    client = FakeClient(by_course, by_course, {1: login, 2: thread(2)})
    service, _ = make_service(client)

    with pytest.raises(PiazzaAuthenticationError, match="Log in again"):
        asyncio.run(run(service))

    assert len(client.calls) == 1


def test_a_stale_part_marks_the_response_and_keeps_its_fetch_time():
    client = FakeClient(feeds={"a": [post(1, 60)], "b": [post(2, 60)]})
    service, clock = make_service(client)

    asyncio.run(service.list_recent_activity(["a"]))
    clock.elapsed = 600
    client.answers["posts"]["a"] = PiazzaClientError("down")
    result = asyncio.run(service.list_recent_activity(["b", "a"]))

    assert result["stale"] is True
    assert result["fetched_at"] == NOW.isoformat()
    assert [course["status"] for course in result["courses"]] == ["ok", "ok"]


def test_a_stale_course_list_counts_only_when_it_chose_the_courses():
    client = FakeClient(
        feeds={"a": [post(1, 60)]},
        courses=[{"nid": "a", "name": "Algebra", "status": "active"}],
    )
    service, clock = make_service(client, courses=None)

    fresh = asyncio.run(service.list_recent_activity())
    clock.elapsed = 600
    client.answers["courses"][None] = PiazzaClientError("down")
    chosen = asyncio.run(service.list_recent_activity())
    named = asyncio.run(service.list_recent_activity(["a"]))

    assert fresh["stale"] is False
    assert (chosen["stale"], chosen["fetched_at"]) == (True, NOW.isoformat())
    assert (named["stale"], named["fetched_at"]) == (
        False,
        (NOW + timedelta(seconds=600)).isoformat(),
    )


def enrolled(count):
    return [
        {"nid": f"c{number}", "name": f"Course {number:02}", "status": "active"}
        for number in range(count, 0, -1)
    ]


def test_omitted_course_ids_use_active_and_unknown_courses_by_name():
    client = FakeClient(
        searches={"z": [], "m": []},
        courses=[
            {"nid": "z", "name": "Zoology", "status": "active"},
            {"nid": "old", "name": "Old", "status": "inactive"},
            {"nid": "m", "name": "Music"},
        ],
    )
    service, _ = make_service(client, courses=None)

    result = asyncio.run(service.search_all_courses("exam"))

    assert [course["name"] for course in result["courses"]] == ["Music", "Zoology"]
    assert client.calls == [
        ("courses",),
        ("search", "m", "exam"),
        ("search", "z", "exam"),
    ]


@pytest.mark.parametrize(
    ("count", "error_type", "message"),
    [
        (0, PiazzaClientError, "No active Piazza courses found"),
        (11, PiazzaValidationError, "pass course_ids"),
    ],
)
def test_omitted_course_ids_need_one_to_ten_active_courses(
    count, error_type, message
):
    client = FakeClient(courses=enrolled(count))
    service, _ = make_service(client, courses=None)

    with pytest.raises(error_type, match=message):
        asyncio.run(service.list_recent_activity())

    assert client.calls == [("courses",)]


@pytest.mark.parametrize(
    ("call", "message"),
    [
        (lambda s: s.list_recent_activity(["a", "a"]), "course_ids must be unique"),
        (lambda s: s.list_recent_activity([]), "course_ids must be a list"),
        (lambda s: s.list_recent_activity(["a", "x"]), "not a configured"),
        (lambda s: s.list_recent_activity(["x"], hours=0), "hours"),
        (lambda s: s.search_all_courses(" ", ["x"]), "query"),
        (lambda s: s.search_all_courses("exam", ["x"], 6), "max_results_per"),
        (lambda s: s.get_posts("a", [1, 1]), "post_numbers must be unique"),
        (lambda s: s.get_posts("a", [1, True]), "post_numbers must be a list"),
        (lambda s: s.get_posts("x", [1, 0]), "post_numbers items"),
        (lambda s: s.get_posts("x", [1]), "not a configured"),
    ],
)
def test_invalid_input_makes_no_request(call, message):
    client = FakeClient()
    service, _ = make_service(client)

    with pytest.raises(PiazzaValidationError, match=message):
        asyncio.run(call(service))

    assert client.calls == []


def test_search_groups_results_in_the_requested_order():
    client = FakeClient(
        searches={"a": [post(9), post(1), post(5)], "b": [post(3)]}
    )
    service, _ = make_service(client)

    result = asyncio.run(service.search_all_courses(" Exam ", ["b", "a"], 2))

    assert (result["query"], result["returned_count"]) == ("Exam", 3)
    assert [
        (
            course["name"],
            course["truncated"],
            [item["post_number"] for item in course["posts"]],
        )
        for course in result["courses"]
    ] == [("Biology", False, [3]), ("Algebra", True, [9, 1])]
    assert client.calls == [("search", "b", "Exam"), ("search", "a", "Exam")]


def test_batch_keeps_order_and_reports_failed_posts():
    client = FakeClient(
        threads={7: thread(7), 3: PiazzaTimeoutError("slow"), 5: thread(5)}
    )
    service, _ = make_service(client)

    result = asyncio.run(service.get_posts("a", [7, 3, 5]))

    assert [item["post_number"] for item in result["threads"]] == [7, 5]
    assert result["returned_count"] == 2
    assert result["failed"] == [{"post_number": 3, "error_code": "timeout"}]
    assert result["omitted_post_numbers"] == []


def test_batch_never_opens_posts_past_the_size_limit():
    # Each body is cut to 20,000 characters, so five threads pass 100,000.
    client = FakeClient(
        threads={number: thread(number, "x" * 20_000) for number in range(1, 9)}
    )
    service, _ = make_service(client)

    result = asyncio.run(service.get_posts("a", [8, 7, 6, 5, 4, 3, 2]))

    assert [item["post_number"] for item in result["threads"]] == [8, 7, 6, 5, 4]
    assert result["omitted_post_numbers"] == [3, 2]
    assert client.calls == [("post", "a", number) for number in (8, 7, 6, 5, 4)]
