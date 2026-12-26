from ask_piazza.services.piazza import PiazzaShapeProfiler
from tests.support import assert_sensitive_value_absent


def test_profiler_reports_aggregate_shapes_without_private_values():
    private_marker = "PRIVATE_PIAZZA_VALUE"
    summaries = [
        {
            "id": 7,
            "type": "question",
            "subject": private_marker,
            "content_snip": f"<p>{private_marker}</p>",
        }
    ]
    thread = {
        "nr": 7,
        "type": "question",
        "history": [{"content": private_marker}],
        "children": [
            {
                "type": "followup",
                "subject": private_marker,
                "children": [{"type": "feedback", "subject": private_marker}],
            }
        ],
    }

    profile = PiazzaShapeProfiler().profile(summaries, thread)
    assert profile["summary_count"] == 1
    assert profile["full_thread_profiled"] is True
    assert profile["post_kind_counts"] == {"question": 2}
    assert profile["child_depth_counts"] == {"1": 1, "2": 1}
    assert profile["html_field_count"] == 1
    assert_sensitive_value_absent(profile, private_marker)


def test_profiler_classifies_state_flags_without_their_values():
    private_marker = "PRIVATE_FLAG_VALUE_93D0"
    values = [None, False, True, 0, 1, 2, private_marker]
    summaries = [{"no_answer": value} for value in values] + [{}]

    profile = PiazzaShapeProfiler().profile(summaries, None)

    assert profile["flag_value_counts"]["no_answer"] == {
        "missing": 1,
        "null": 1,
        "false": 1,
        "true": 1,
        "zero": 1,
        "one": 1,
        "other": 2,
    }
    assert profile["flag_value_counts"]["pin"]["missing"] == len(summaries)
    assert_sensitive_value_absent(profile, private_marker)
