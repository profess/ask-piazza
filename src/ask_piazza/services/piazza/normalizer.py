from dataclasses import replace
from datetime import datetime
from typing import Any

from ask_piazza.config import COURSE_ID_PATTERN
from ask_piazza.models.piazza import (
    MAX_PIAZZA_BODY_LENGTH,
    MAX_PIAZZA_COURSE_FOLDERS,
    MAX_PIAZZA_FOLDER_LENGTH,
    MAX_PIAZZA_FOLLOWUPS,
    MAX_PIAZZA_HISTORY_SCAN,
    MAX_PIAZZA_MESSAGE_LENGTH,
    MAX_PIAZZA_MESSAGE_COUNT,
    MAX_PIAZZA_MESSAGES_TOTAL_LENGTH,
    MAX_PIAZZA_NESTING_DEPTH,
    MAX_PIAZZA_REVISION_BODY_LENGTH,
    MAX_PIAZZA_REVISION_TOTAL_LENGTH,
    MAX_PIAZZA_SNIPPET_LENGTH,
    MAX_PIAZZA_STATE_COUNT,
    MAX_PIAZZA_SUBJECT_LENGTH,
    PiazzaCourse,
    PiazzaPostHistory,
    PiazzaMessage,
    PiazzaMessageKind,
    PiazzaPostKind,
    PiazzaPostSummary,
    PiazzaRevision,
    PiazzaThread,
)

from .text import render_block, render_inline, truncate_block


_INSTRUCTOR_ROLES = {"instructor", "professor", "ta"}


class PiazzaNormalizationError(ValueError):
    """Raised when a Piazza object lacks required usable fields."""


class PiazzaNormalizer:
    """Convert irregular Piazza dictionaries into bounded domain models."""

    def normalize_course(
        self,
        raw: dict[str, Any],
        configured_name: str | None,
    ) -> PiazzaCourse:
        course_id = raw.get("nid")
        if not isinstance(course_id, str) or not COURSE_ID_PATTERN.fullmatch(
            course_id
        ):
            raise PiazzaNormalizationError("Piazza course has no usable ID")
        course_number = self._optional_text(raw.get("num"), 200)
        return PiazzaCourse(
            course_id=course_id,
            name=(
                configured_name
                or self._optional_text(raw.get("name"), 200)
                or course_number
                or course_id
            ),
            course_number=course_number,
            term=self._optional_text(raw.get("term"), 200),
            is_ta=raw.get("is_ta") if isinstance(raw.get("is_ta"), bool) else None,
            is_active=self._active(raw.get("status")),
            folders=self._course_folders(raw.get("folders")),
        )

    @staticmethod
    def _active(status: Any) -> bool | None:
        if not isinstance(status, str) or not status.strip():
            return None
        return status == "active"

    @staticmethod
    def _course_folders(folders: Any) -> tuple[str, ...]:
        """Keep exact names; a shortened one would not work as a filter."""
        if not isinstance(folders, list):
            return ()
        usable = [
            folder
            for folder in folders
            if isinstance(folder, str)
            and folder.strip()
            and len(folder) <= MAX_PIAZZA_FOLDER_LENGTH
        ]
        return tuple(usable[:MAX_PIAZZA_COURSE_FOLDERS])

    def normalize_summary(
        self,
        raw: dict[str, Any],
        course_id: str,
    ) -> PiazzaPostSummary:
        post_number = self._post_number(raw)
        subject, subject_truncated = self._bounded_field(
            raw,
            "subject",
            MAX_PIAZZA_SUBJECT_LENGTH,
        )
        if not subject:
            subject = f"Piazza post {post_number}"
        snippet, snippet_truncated = self._first_bounded(
            (
                raw.get("content_snipet"),  # Piazza's own spelling.
                raw.get("content_snip"),
                raw.get("snippet"),
                raw.get("content"),
                self._history_value(raw, "content"),
            ),
            MAX_PIAZZA_SNIPPET_LENGTH,
        )
        return PiazzaPostSummary(
            post_number=post_number,
            course_id=course_id,
            kind=self._post_kind(raw.get("type")),
            subject=subject,
            snippet=snippet,
            folders=self._folders(raw),
            created_at=self._timestamp(raw.get("created")),
            updated_at=self._first_timestamp(
                raw.get("updated"),
                raw.get("modified"),
            ),
            resolved=self._resolved(raw),
            source_url=self._source_url(course_id, post_number),
            truncated=subject_truncated or snippet_truncated,
            has_instructor_answer=self._flag(raw.get("has_i")),
            has_student_answer=self._flag(raw.get("has_s")),
            unresolved_followup_count=self._count(
                raw.get("no_answer_followup")
            ),
            instructor_endorsed=self._summary_endorsed(raw),
            is_unread=self._flag(raw.get("is_new")),
            is_pinned=self._pinned(raw),
        )

    def normalize_thread(
        self,
        raw: dict[str, Any],
        course_id: str,
    ) -> PiazzaThread:
        post_number = self._post_number(raw)
        subject, subject_truncated = self._bounded_field(
            raw,
            "subject",
            MAX_PIAZZA_SUBJECT_LENGTH,
        )
        if not subject:
            subject = f"Piazza post {post_number}"
        body, body_truncated = self._bounded_field(
            raw,
            "content",
            MAX_PIAZZA_BODY_LENGTH,
            block=True,
        )

        instructor_answer = None
        student_answer = None
        followups: list[PiazzaMessage] = []
        skipped = 0
        message_budget = [
            MAX_PIAZZA_MESSAGE_COUNT,
            MAX_PIAZZA_MESSAGES_TOTAL_LENGTH,
        ]
        children = raw.get("children")
        if not isinstance(children, list):
            children = []

        for child in children:
            if not isinstance(child, dict):
                skipped += 1
                continue
            message, child_skipped = self._normalize_message(
                child,
                depth=1,
                budget=message_budget,
            )
            skipped += child_skipped
            if message is None:
                skipped += 1
                continue
            if message.kind == "instructor_answer" and instructor_answer is None:
                instructor_answer = message
            elif message.kind == "student_answer" and student_answer is None:
                student_answer = message
            elif len(followups) < MAX_PIAZZA_FOLLOWUPS:
                followups.append(message)
            else:
                skipped += 1

        truncated = (
            subject_truncated
            or body_truncated
            or skipped > 0
            or any(message.truncated for message in followups)
            or (instructor_answer is not None and instructor_answer.truncated)
            or (student_answer is not None and student_answer.truncated)
        )
        return PiazzaThread(
            post_number=post_number,
            course_id=course_id,
            kind=self._post_kind(raw.get("type")),
            subject=subject,
            body=body,
            folders=self._folders(raw),
            created_at=self._timestamp(raw.get("created")),
            updated_at=self._first_timestamp(
                raw.get("updated"),
                raw.get("modified"),
                self._newest_revision_created(raw),
            ),
            resolved=self._resolved(raw),
            instructor_answer=instructor_answer,
            student_answer=student_answer,
            followups=tuple(followups),
            source_url=self._source_url(course_id, post_number),
            truncated=truncated,
            skipped_child_count=skipped,
            unresolved_followup_count=self._count(
                raw.get("no_answer_followup")
            ),
            instructor_endorsed=self._endorsed(raw),
            is_pinned=self._pinned(raw),
        )

    def normalize_history(
        self,
        raw_post: dict[str, Any],
        course_id: str,
        post_number: int,
        max_revisions: int,
    ) -> PiazzaPostHistory:
        history = raw_post.get("history")
        if not isinstance(history, list) or not history:
            return PiazzaPostHistory(
                course_id=course_id,
                post_number=post_number,
                history_available=False,
                ordering="unavailable",
                revisions=(),
            )

        revisions: list[PiazzaRevision] = []
        skipped = 0
        for raw_revision in history[:MAX_PIAZZA_HISTORY_SCAN]:
            if not isinstance(raw_revision, dict):
                skipped += 1
                continue
            subject, subject_truncated = self._first_bounded(
                (raw_revision.get("subject"),),
                MAX_PIAZZA_SUBJECT_LENGTH,
            )
            body, body_truncated = self._first_bounded(
                (raw_revision.get("content"),),
                MAX_PIAZZA_REVISION_BODY_LENGTH,
                block=True,
            )
            if subject is None and body is None:
                skipped += 1
                continue
            revisions.append(
                PiazzaRevision(
                    sequence=0,
                    subject=subject,
                    body=body,
                    created_at=self._timestamp(raw_revision.get("created")),
                    truncated=subject_truncated or body_truncated,
                )
            )

        if revisions and all(
            revision.created_at is not None for revision in revisions
        ):
            ordering = "chronological"
            revisions.sort(
                key=lambda revision: self._parsed_timestamp(
                    revision.created_at
                )
            )
            selected = revisions[-max_revisions:]
        else:
            ordering = "piazza"
            selected = revisions[:max_revisions]

        truncated = (
            len(history) > MAX_PIAZZA_HISTORY_SCAN
            or len(revisions) > len(selected)
        )
        budgeted: list[PiazzaRevision] = []
        total_length = 0
        for revision in selected:
            revision_length = len(revision.subject or "") + len(
                revision.body or ""
            )
            if total_length + revision_length > MAX_PIAZZA_REVISION_TOTAL_LENGTH:
                truncated = True
                break
            budgeted.append(revision)
            total_length += revision_length

        sequenced = tuple(
            replace(revision, sequence=sequence)
            for sequence, revision in enumerate(budgeted, start=1)
        )
        return PiazzaPostHistory(
            course_id=course_id,
            post_number=post_number,
            history_available=True,
            ordering=ordering,
            revisions=sequenced,
            skipped_revision_count=skipped,
            truncated=(
                truncated or any(revision.truncated for revision in sequenced)
            ),
        )

    def _normalize_message(
        self,
        raw: dict[str, Any],
        depth: int,
        budget: list[int],
    ) -> tuple[PiazzaMessage | None, int]:
        if budget[0] <= 0 or budget[1] <= 0:
            return None, 1
        kind = self._message_kind(raw.get("type"))
        field_order = (
            ("subject", "content")
            if kind in {"followup", "feedback"}
            else ("content", "subject")
        )
        body_limit = min(MAX_PIAZZA_MESSAGE_LENGTH, budget[1])
        body, body_truncated = self._first_bounded(
            (
                raw.get(field_order[0]),
                raw.get(field_order[1]),
                self._history_value(raw, field_order[0]),
                self._history_value(raw, field_order[1]),
            ),
            body_limit,
            block=True,
        )
        if not body:
            return None, 0
        budget[0] -= 1
        budget[1] -= len(body)

        children: list[PiazzaMessage] = []
        skipped = 0
        raw_children = raw.get("children")
        if isinstance(raw_children, list):
            if depth >= MAX_PIAZZA_NESTING_DEPTH:
                skipped += len(raw_children)
            else:
                for child in raw_children:
                    if not isinstance(child, dict):
                        skipped += 1
                        continue
                    message, child_skipped = self._normalize_message(
                        child,
                        depth + 1,
                        budget,
                    )
                    skipped += child_skipped
                    if message is None:
                        skipped += 1
                    else:
                        children.append(message)

        return (
            PiazzaMessage(
                kind=kind,
                body=body,
                created_at=self._timestamp(raw.get("created")),
                updated_at=self._timestamp(raw.get("updated")),
                children=tuple(children),
                truncated=body_truncated or skipped > 0,
                resolved=(
                    self._answered(raw) if kind == "followup" else None
                ),
                instructor_endorsed=self._endorsed(raw),
            ),
            skipped,
        )

    def _bounded_field(
        self,
        raw: dict[str, Any],
        field: str,
        limit: int,
        *,
        block: bool = False,
    ) -> tuple[str | None, bool]:
        return self._first_bounded(
            (self._history_value(raw, field), raw.get(field)),
            limit,
            block=block,
        )

    def _first_bounded(
        self,
        values: tuple[Any, ...],
        limit: int,
        *,
        block: bool = False,
    ) -> tuple[str | None, bool]:
        for value in values:
            text = render_block(value) if block else render_inline(value)
            if text:
                cut = truncate_block(text, limit) if block else text[:limit]
                return cut, len(text) > limit
        return None, False

    @staticmethod
    def _history_value(raw: dict[str, Any], field: str) -> Any:
        history = raw.get("history")
        if isinstance(history, list):
            for revision in history:
                if isinstance(revision, dict) and revision.get(field):
                    return revision[field]
        return None

    @staticmethod
    def _post_number(raw: dict[str, Any]) -> int:
        value = raw.get("nr", raw.get("id"))
        if isinstance(value, bool):
            raise PiazzaNormalizationError("Piazza post has an invalid number")
        try:
            number = int(value)
        except (TypeError, ValueError):
            raise PiazzaNormalizationError("Piazza post has no number") from None
        if number < 1:
            raise PiazzaNormalizationError("Piazza post has an invalid number")
        return number

    def _folders(self, raw: dict[str, Any]) -> tuple[str, ...]:
        folders = raw.get("folders")
        if not isinstance(folders, list):
            folders = raw.get("tags")
        if not isinstance(folders, list):
            return ()
        normalized = []
        for folder in folders[:20]:
            text = self._optional_text(folder, 100)
            if text:
                normalized.append(text)
        return tuple(normalized)

    @staticmethod
    def _post_kind(value: Any) -> PiazzaPostKind:
        return value if value in {"question", "note", "poll"} else "unknown"

    @staticmethod
    def _message_kind(value: Any) -> PiazzaMessageKind:
        return {
            "i_answer": "instructor_answer",
            "s_answer": "student_answer",
            "followup": "followup",
            "feedback": "feedback",
        }.get(value, "unknown")

    @staticmethod
    def _flag(value: Any) -> bool | None:
        """Read a Piazza flag; anything but a boolean, 0, or 1 is unknown."""
        if isinstance(value, bool):
            return value
        if isinstance(value, int) and value in (0, 1):
            return value == 1
        return None

    @staticmethod
    def _count(value: Any) -> int | None:
        if type(value) is not int or value < 0:
            return None
        return min(value, MAX_PIAZZA_STATE_COUNT)

    @staticmethod
    def _tags(raw: dict[str, Any]) -> list[Any]:
        tags = raw.get("tags")
        return tags if isinstance(tags, list) else []

    def _answered(self, raw: dict[str, Any]) -> bool | None:
        no_answer = self._flag(raw.get("no_answer"))
        return None if no_answer is None else not no_answer

    def _resolved(self, raw: dict[str, Any]) -> bool | None:
        """Return whether a question has an answer.

        ``status`` is deliberately ignored: ``active`` only means the post is
        live.
        """
        value = raw.get("resolved")
        if isinstance(value, bool):
            return value
        if raw.get("type") != "question":
            return None
        if "unanswered" in self._tags(raw):
            return False
        return self._answered(raw)

    def _pinned(self, raw: dict[str, Any]) -> bool | None:
        # Feed items carry ``pin``; full threads carry ``is_pinned``.
        flags = (
            self._flag(raw.get("pin")),
            self._flag(raw.get("is_pinned")),
        )
        bucket = raw.get("bucket_name")
        if True in flags or "pin" in self._tags(raw) or bucket == "Pinned":
            return True
        if (
            False in flags
            or isinstance(raw.get("tags"), list)
            or isinstance(bucket, str)
        ):
            return False
        return None

    def _summary_endorsed(self, raw: dict[str, Any]) -> bool | None:
        flags = (
            self._flag(raw.get("tag_endorse_prof")),
            self._flag(raw.get("tag_good_prof")),
        )
        if True in flags:
            return True
        return False if False in flags else None

    @staticmethod
    def _endorsed(raw: dict[str, Any]) -> bool | None:
        """Report instructor endorsement without exposing who endorsed."""
        endorsers = raw.get("tag_good")
        if not isinstance(endorsers, list):
            return None
        return any(
            isinstance(endorser, dict)
            and isinstance(endorser.get("role"), str)
            and endorser["role"] in _INSTRUCTOR_ROLES
            for endorser in endorsers
        )

    @staticmethod
    def _newest_revision_created(raw: dict[str, Any]) -> Any:
        history = raw.get("history")
        if isinstance(history, list) and history and isinstance(history[0], dict):
            return history[0].get("created")
        return None

    def _first_timestamp(self, *values: Any) -> str | None:
        for value in values:
            timestamp = self._timestamp(value)
            if timestamp is not None:
                return timestamp
        return None

    @staticmethod
    def _timestamp(value: Any) -> str | None:
        if not isinstance(value, str) or not value.strip():
            return None
        text = value.strip()
        try:
            parsed = datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
        if parsed.tzinfo is None:
            return None
        return parsed.isoformat().replace("+00:00", "Z")[:100]

    @staticmethod
    def _parsed_timestamp(value: str | None) -> datetime:
        if value is None:
            raise ValueError("timestamp is required for chronological ordering")
        return datetime.fromisoformat(value.replace("Z", "+00:00"))

    def _optional_text(self, value: Any, limit: int) -> str | None:
        text = render_inline(value)
        return text[:limit] if text else None

    @staticmethod
    def _source_url(course_id: str, post_number: int) -> str:
        return f"https://piazza.com/class/{course_id}/post/{post_number}"
