from dataclasses import asdict

import pytest

from ask_piazza.models.piazza import (
    MAX_PIAZZA_BODY_LENGTH,
    MAX_PIAZZA_HISTORY_SCAN,
    MAX_PIAZZA_MESSAGE_LENGTH,
    MAX_PIAZZA_REVISION_BODY_LENGTH,
    MAX_PIAZZA_REVISION_TOTAL_LENGTH,
    MAX_PIAZZA_SUBJECT_LENGTH,
)
from ask_piazza.services.piazza.normalizer import (
    PiazzaNormalizationError,
    PiazzaNormalizer,
)
from tests.support import assert_sensitive_value_absent


def test_normalizes_course_with_configured_name():
    course = PiazzaNormalizer().normalize_course(
        {
            "nid": "abc123",
            "name": "Untrusted upstream name",
            "num": "CMSC 132",
            "term": "Fall 2026",
            "is_ta": False,
        },
        "Local CMSC 132",
    )

    assert course.course_id == "abc123"
    assert course.name == "Local CMSC 132"
    assert course.course_number == "CMSC 132"
    assert course.is_ta is False


def test_normalizes_thread_answers_followups_and_nested_feedback():
    thread = PiazzaNormalizer().normalize_thread(
        {
            "nr": 42,
            "type": "question",
            "history": [
                {"subject": "Question", "content": "<p>Main body</p>"}
            ],
            "children": [
                {"type": "i_answer", "content": "Instructor response"},
                {"type": "s_answer", "content": "Student response"},
                {
                    "type": "followup",
                    "subject": "Follow-up text",
                    "children": [
                        {"type": "feedback", "subject": "Nested reply"}
                    ],
                },
            ],
        },
        "abc123",
    )

    assert thread.subject == "Question"
    assert thread.body == "Main body"
    assert thread.instructor_answer.body == "Instructor response"
    assert thread.student_answer.body == "Student response"
    assert thread.followups[0].body == "Follow-up text"
    assert thread.followups[0].children[0].body == "Nested reply"


def test_reply_without_history_preserves_subject_text():
    thread = PiazzaNormalizer().normalize_thread(
        {
            "nr": 7,
            "subject": "Question",
            "children": [{"type": "followup", "subject": "Still here"}],
        },
        "abc123",
    )

    assert thread.followups[0].body == "Still here"


def test_normalizer_bounds_text_and_reports_truncation():
    thread = PiazzaNormalizer().normalize_thread(
        {
            "nr": 3,
            "subject": "Question",
            "content": "x" * (MAX_PIAZZA_BODY_LENGTH + 1),
            "children": [
                {
                    "type": "followup",
                    "subject": "y" * (MAX_PIAZZA_MESSAGE_LENGTH + 1),
                }
            ],
        },
        "abc123",
    )

    assert len(thread.body) == MAX_PIAZZA_BODY_LENGTH
    assert len(thread.followups[0].body) == MAX_PIAZZA_MESSAGE_LENGTH
    assert thread.truncated is True


def test_history_sanitizes_fields_and_sorts_timestamps():
    history = PiazzaNormalizer().normalize_history(
        {
            "history": [
                {
                    "subject": "<b>Later</b><script>ignore me</script>",
                    "content": "<p>Revised <em>body</em></p>",
                    "created": "2026-08-20T10:00:00-05:00",
                },
                {
                    "subject": "Earlier",
                    "content": "Original body",
                    "created": "2026-08-20T14:00:00Z",
                },
            ]
        },
        "abc123",
        42,
        10,
    )

    assert history.ordering == "chronological"
    assert [revision.subject for revision in history.revisions] == [
        "Earlier",
        "Later",
    ]
    assert history.revisions[1].body == "Revised body"
    assert [revision.sequence for revision in history.revisions] == [1, 2]


def test_history_does_not_leak_identity_or_audit_fields():
    sentinel = "SENSITIVE_HISTORY_IDENTITY_SENTINEL_7D4A"
    history = PiazzaNormalizer().normalize_history(
        {
            "history": [
                {
                    "subject": "Visible subject",
                    "content": "Visible body",
                    "uid": sentinel,
                    "name": sentinel,
                    "anon": sentinel,
                    "change_log": {"private": sentinel},
                    "unknown": sentinel,
                }
            ]
        },
        "abc123",
        42,
        10,
    )

    assert_sensitive_value_absent(asdict(history), sentinel)
    assert set(asdict(history.revisions[0])) == {
        "sequence",
        "subject",
        "body",
        "created_at",
        "truncated",
    }


def test_history_preserves_piazza_order_when_a_timestamp_is_invalid():
    history = PiazzaNormalizer().normalize_history(
        {
            "history": [
                {"subject": "First", "created": "not-a-timestamp"},
                {"subject": "Second", "created": "2026-08-20T14:00:00Z"},
                {"subject": "Third", "created": "2026-08-20T15:00:00Z"},
            ]
        },
        "abc123",
        42,
        2,
    )

    assert history.ordering == "piazza"
    assert [revision.subject for revision in history.revisions] == [
        "First",
        "Second",
    ]
    assert history.revisions[0].created_at is None
    assert history.truncated is True


def test_history_keeps_most_recent_chronological_revisions():
    history = PiazzaNormalizer().normalize_history(
        {
            "history": [
                {"subject": "Newest", "created": "2026-08-20T16:00:00Z"},
                {"subject": "Oldest", "created": "2026-08-20T14:00:00Z"},
                {"subject": "Middle", "created": "2026-08-20T15:00:00Z"},
            ]
        },
        "abc123",
        42,
        2,
    )

    assert [revision.subject for revision in history.revisions] == [
        "Middle",
        "Newest",
    ]
    assert [revision.sequence for revision in history.revisions] == [1, 2]
    assert history.truncated is True


@pytest.mark.parametrize(
    "raw_post",
    [
        {},
        {"history": None},
        {"history": {}},
        {"history": []},
    ],
)
def test_history_returns_unavailable_for_missing_or_unusable_history(raw_post):
    history = PiazzaNormalizer().normalize_history(
        raw_post,
        "abc123",
        42,
        10,
    )

    assert history.history_available is False
    assert history.ordering == "unavailable"
    assert history.revisions == ()
    assert history.skipped_revision_count == 0
    assert history.truncated is False


def test_history_skips_malformed_and_empty_entries():
    history = PiazzaNormalizer().normalize_history(
        {
            "history": [
                None,
                {},
                {"subject": "<script>empty</script>"},
                {"content": "<p>Usable</p>"},
            ]
        },
        "abc123",
        42,
        10,
    )

    assert history.history_available is True
    assert history.skipped_revision_count == 3
    assert [revision.body for revision in history.revisions] == ["Usable"]
    assert history.truncated is False


def test_history_caps_scan_count_before_normalizing_entries():
    raw_history = [
        {"subject": f"Revision {index}"}
        for index in range(1, MAX_PIAZZA_HISTORY_SCAN + 1)
    ]
    raw_history.append({})

    history = PiazzaNormalizer().normalize_history(
        {"history": raw_history},
        "abc123",
        42,
        20,
    )

    assert history.truncated is True
    assert history.skipped_revision_count == 0
    assert history.revisions[0].subject == "Revision 1"
    assert history.revisions[-1].subject == "Revision 20"


def test_history_caps_fields_and_aggregate_text():
    history = PiazzaNormalizer().normalize_history(
        {
            "history": [
                {
                    "subject": "s" * (MAX_PIAZZA_SUBJECT_LENGTH + 1),
                    "content": "x" * (MAX_PIAZZA_REVISION_BODY_LENGTH + 1),
                },
                *(
                    {"content": "x" * MAX_PIAZZA_REVISION_BODY_LENGTH}
                    for _ in range(4)
                ),
            ]
        },
        "abc123",
        42,
        20,
    )

    assert len(history.revisions[0].subject) == MAX_PIAZZA_SUBJECT_LENGTH
    assert len(history.revisions[0].body) == MAX_PIAZZA_REVISION_BODY_LENGTH
    assert history.revisions[0].truncated is True
    assert sum(
        len(revision.subject or "") + len(revision.body or "")
        for revision in history.revisions
    ) <= MAX_PIAZZA_REVISION_TOTAL_LENGTH
    assert len(history.revisions) == 3
    assert history.truncated is True


@pytest.mark.parametrize("value", [None, 0, -1, True, "not-a-number"])
def test_normalizer_rejects_invalid_post_numbers(value):
    with pytest.raises(PiazzaNormalizationError):
        PiazzaNormalizer().normalize_summary({"id": value}, "abc123")


def test_every_message_body_keeps_line_breaks():
    code = "<pre>if x:\n    go()</pre>"
    rendered = "```\nif x:\n    go()\n```"
    raw = {
        "nr": 9,
        "type": "question",
        "history": [{"subject": "Question", "content": code}],
        "children": [
            {"type": "i_answer", "history": [{"content": code}]},
            {
                "type": "followup",
                "subject": code,
                "children": [{"type": "feedback", "subject": code}],
            },
        ],
    }

    thread = PiazzaNormalizer().normalize_thread(raw, "abc123")
    history = PiazzaNormalizer().normalize_history(raw, "abc123", 9, 10)

    assert thread.body == rendered
    assert thread.instructor_answer.body == rendered
    assert thread.followups[0].body == rendered
    assert thread.followups[0].children[0].body == rendered
    assert [revision.body for revision in history.revisions] == [rendered]


def test_subjects_and_snippets_stay_on_one_line():
    raw = {
        "nr": 9,
        "subject": "Exam<br>room",
        "content_snip": "Where<br>is it?",
    }

    summary = PiazzaNormalizer().normalize_summary(raw, "abc123")
    thread = PiazzaNormalizer().normalize_thread(raw, "abc123")

    assert summary.subject == thread.subject == "Exam room"
    assert summary.snippet == "Where is it?"


def test_long_code_body_is_cut_with_its_fence_closed():
    thread = PiazzaNormalizer().normalize_thread(
        {
            "nr": 9,
            "subject": "Question",
            "content": f"<pre>{'x' * MAX_PIAZZA_BODY_LENGTH}</pre>",
        },
        "abc123",
    )

    assert len(thread.body) <= MAX_PIAZZA_BODY_LENGTH
    assert thread.body.endswith("x\n```")
    assert thread.truncated is True


def summarize(**raw):
    return PiazzaNormalizer().normalize_summary(
        {"nr": 1, "type": "question", "subject": "Question", **raw},
        "abc123",
    )


def read_thread(**raw):
    return PiazzaNormalizer().normalize_thread(
        {"nr": 1, "type": "question", "subject": "Question", **raw},
        "abc123",
    )


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"status": "active"}, None),
        ({"status": "resolved"}, None),
        ({"no_answer": 0}, True),
        ({"no_answer": 1}, False),
        ({"no_answer": False, "status": "active"}, True),
        ({"no_answer": 0, "no_answer_followup": 3}, True),
        ({"no_answer": 0, "tags": ["unanswered"]}, False),
        ({"no_answer": 1, "resolved": True}, True),
        ({"no_answer": 0, "type": "note"}, None),
        ({"no_answer": "yes"}, None),
        ({"no_answer": 2}, None),
        ({"no_answer": []}, None),
        ({"tags": "unanswered"}, None),
    ],
)
def test_resolved_means_a_question_has_an_answer(raw, expected):
    assert summarize(**raw).resolved is expected
    assert read_thread(**raw).resolved is expected


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({}, None),
        ({"pin": "yes"}, None),
        ({"pin": None, "tags": None, "bucket_name": None}, None),
        ({"pin": 0}, False),
        ({"tags": []}, False),
        ({"bucket_name": "Today"}, False),
        ({"pin": 1}, True),
        ({"is_pinned": False}, False),
        ({"is_pinned": True, "tags": [], "bucket_name": "Today"}, True),
        ({"pin": 0, "tags": ["pin"]}, True),
        ({"bucket_name": "Pinned"}, True),
    ],
)
def test_pinned_state_is_unknown_without_a_usable_signal(raw, expected):
    assert summarize(**raw).is_pinned is expected
    assert read_thread(**raw).is_pinned is expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (0, 0),
        (3, 3),
        (1_000_001, 1_000_000),
        (True, None),
        (-1, None),
        ("2", None),
        (None, None),
    ],
)
def test_unresolved_followup_count_never_guesses(value, expected):
    # ``==`` alone would accept ``True`` where 1 is meant.
    for count in (
        summarize(no_answer_followup=value).unresolved_followup_count,
        read_thread(no_answer_followup=value).unresolved_followup_count,
    ):
        assert (type(count), count) == (type(expected), expected)


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({}, None),
        ({"tag_good_prof": 0}, False),
        ({"tag_endorse_prof": True, "tag_good_prof": 0}, True),
        ({"tag_endorse_prof": 0, "tag_good_prof": True}, True),
        ({"tag_good_prof": "yes"}, None),
    ],
)
def test_summary_endorsement_combines_both_flags(raw, expected):
    assert summarize(**raw).instructor_endorsed is expected


@pytest.mark.parametrize(
    ("endorsers", "expected"),
    [
        (None, None),
        ("instructor", None),
        ([], False),
        ([{"role": "student"}, {"role": ["ta"]}, "ta", {}], False),
        ([{"role": "student"}, {"role": "professor"}], True),
        ([{"role": "ta"}], True),
    ],
)
def test_thread_and_answer_endorsement_come_from_instructor_roles(
    endorsers,
    expected,
):
    thread = read_thread(
        tag_good=endorsers,
        children=[
            {"type": "s_answer", "content": "Answer", "tag_good": endorsers}
        ],
    )

    assert thread.instructor_endorsed is expected
    assert thread.student_answer.instructor_endorsed is expected


def test_endorser_identity_is_not_exposed():
    sentinel = "SENSITIVE_ENDORSER_SENTINEL_2B9E"
    endorsers = [{"role": "instructor", "name": sentinel, "id": sentinel}]
    thread = read_thread(
        tag_good=endorsers,
        children=[
            {"type": "i_answer", "content": "Answer", "tag_good": endorsers}
        ],
    )

    assert thread.instructor_answer.instructor_endorsed is True
    assert_sensitive_value_absent(asdict(thread), sentinel)


def test_only_followups_report_whether_they_are_resolved():
    thread = read_thread(
        children=[
            {"type": "i_answer", "content": "Answer", "no_answer": 0},
            {
                "type": "followup",
                "subject": "Open",
                "no_answer": 1,
                "children": [
                    {"type": "feedback", "subject": "Reply", "no_answer": 1}
                ],
            },
            {"type": "followup", "subject": "Closed", "no_answer": 0},
            {"type": "followup", "subject": "Unknown"},
        ]
    )

    assert {item.body: item.resolved for item in thread.followups} == {
        "Open": False,
        "Closed": True,
        "Unknown": None,
    }
    assert thread.instructor_answer.resolved is None
    assert thread.followups[0].children[0].resolved is None


@pytest.mark.parametrize(
    ("raw", "expected"),
    [
        ({"content_snipet": "Real", "content_snip": "Other"}, "Real"),
        ({"content_snipet": " ", "content_snip": "Other"}, "Other"),
        ({"content_snipet": 5, "content": "Body"}, "Body"),
    ],
)
def test_snippet_prefers_the_name_piazza_uses(raw, expected):
    assert summarize(**raw).snippet == expected


def test_updated_time_falls_back_to_the_next_usable_source():
    modified = "2026-10-01T10:00:00Z"
    newest = {"content": "Body", "created": "2026-10-02T10:00:00Z"}
    oldest = {"content": "Old", "created": "2026-09-01T10:00:00Z"}

    assert summarize(modified=modified).updated_at == modified
    assert summarize(updated="soon", modified=modified).updated_at == modified
    assert read_thread(
        modified=modified, history=[newest]
    ).updated_at == modified
    assert read_thread(
        updated="soon", history=[newest, oldest]
    ).updated_at == newest["created"]
    assert read_thread(history=["bad"]).updated_at is None
