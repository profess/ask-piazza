from collections.abc import Awaitable, Callable
from copy import deepcopy
from dataclasses import asdict
from datetime import datetime, timedelta, timezone
import json
import time
from typing import Any

from ask_piazza.config import COURSE_ID_PATTERN, PiazzaConfig
from ask_piazza.models.piazza import (
    MAX_PIAZZA_BATCH_ITEMS,
    MAX_PIAZZA_REVISIONS,
    PiazzaMessage,
    PiazzaPostHistory,
    PiazzaPostSummary,
    PiazzaRevision,
    PiazzaThread,
)

from .client import (
    PiazzaClientProtocol,
    PiazzaResponseError,
    PiazzaTimeoutError,
)
from .errors import PiazzaAuthenticationError, PiazzaClientError
from .normalizer import PiazzaNormalizationError, PiazzaNormalizer


PIAZZA_CACHE_SECONDS = 60
MAX_PIAZZA_FILTER_FEED_SCAN = 500
PIAZZA_FILTER_ORDER = (
    "updated",
    "unread",
    "unanswered",
    "following",
    "folder",
)
MAX_PIAZZA_FILTERS = 3
PIAZZA_ACTIVITY_PAGE_SIZE = 100
MAX_PIAZZA_BATCH_LENGTH = 100_000
PIAZZA_LIMITATIONS = [
    "unofficial_internal_api",
    "write_actions_unavailable",
    "attachments_unavailable",
    "opening_posts_may_mark_read",
]


class PiazzaValidationError(ValueError):
    """Raised for rejected tool arguments; messages never echo their values."""


class PiazzaService:
    def __init__(
        self,
        config: PiazzaConfig,
        client: PiazzaClientProtocol,
        normalizer: PiazzaNormalizer,
        *,
        monotonic_provider: Callable[[], float] | None = None,
        utc_now_provider: Callable[[], datetime] | None = None,
    ):
        self.config = config
        self.client = client
        self.normalizer = normalizer
        self.monotonic_provider = monotonic_provider or time.monotonic
        self.utc_now_provider = utc_now_provider or (
            lambda: datetime.now(timezone.utc)
        )
        self._cache: dict[str, tuple[float, dict[str, Any]]] = {}

    async def list_courses(
        self,
        include_inactive: bool = False,
    ) -> dict[str, Any]:
        if type(include_inactive) is not bool:
            raise PiazzaValidationError("include_inactive must be true or false")
        directory = await self._course_directory()
        courses = directory["courses"]
        if self.config.courses is None and not include_inactive:
            courses = [
                course for course in courses if course["is_active"] is not False
            ]
        if not courses:
            if self.config.courses is not None:
                message = "No configured Piazza courses are accessible"
            elif include_inactive:
                message = "No Piazza courses found"
            else:
                message = (
                    "No active Piazza courses found; try include_inactive"
                )
            raise PiazzaClientError(message)
        return {
            **directory,
            "courses": courses,
            "returned_count": len(courses),
        }

    async def _course_directory(self) -> dict[str, Any]:
        """Return every course the user may read, which may be none."""
        allowlist = self.config.courses

        async def load() -> dict[str, Any]:
            courses = []
            for raw in await self.client.list_courses():
                course_id = raw.get("nid")
                if not isinstance(course_id, str) or (
                    allowlist is not None and course_id not in allowlist
                ):
                    continue
                try:
                    course = self.normalizer.normalize_course(
                        raw,
                        allowlist[course_id] if allowlist is not None else None,
                    )
                except PiazzaNormalizationError:
                    continue
                courses.append(
                    {**asdict(course), "folders": list(course.folders)}
                )
            courses.sort(key=lambda course: course["name"].casefold())
            return self._response(courses=courses)

        return await self._cached("courses", load)

    async def list_posts(
        self,
        course_id: str,
        limit: int = 10,
        offset: int = 0,
    ) -> dict[str, Any]:
        self._validate_integer(limit, "limit", 1, 25)
        self._validate_integer(offset, "offset", 0, 500)
        await self._require_course(course_id)

        async def load() -> dict[str, Any]:
            raw_posts = await self.client.list_posts(course_id, limit, offset)
            posts, skipped = self._normalize_summaries(raw_posts, course_id, limit)
            return self._response(
                course_id=course_id,
                returned_count=len(posts),
                skipped_post_count=skipped,
                truncated=len(raw_posts) >= limit,
                posts=posts,
            )

        return await self._cached(f"feed:{course_id}:{limit}:{offset}", load)

    async def get_post(
        self,
        course_id: str,
        post_number: int,
    ) -> dict[str, Any]:
        self._validate_integer(post_number, "post_number", 1, 1_000_000_000)
        await self._require_course(course_id)

        async def load() -> dict[str, Any]:
            raw_post = await self.client.get_post(course_id, post_number)
            try:
                thread = self.normalizer.normalize_thread(raw_post, course_id)
            except PiazzaNormalizationError:
                raise PiazzaClientError(
                    "Piazza returned an unusable post"
                ) from None
            return self._response(thread=self._serialize_thread(thread))

        return await self._cached(f"post:{course_id}:{post_number}", load)

    async def get_post_history(
        self,
        course_id: str,
        post_number: int,
        max_revisions: int = 10,
    ) -> dict[str, Any]:
        self._validate_integer(post_number, "post_number", 1, 1_000_000_000)
        self._validate_integer(
            max_revisions,
            "max_revisions",
            1,
            MAX_PIAZZA_REVISIONS,
        )
        await self._require_course(course_id)

        async def load() -> dict[str, Any]:
            raw_post = await self.client.get_post(course_id, post_number)
            try:
                history = self.normalizer.normalize_history(
                    raw_post,
                    course_id,
                    post_number,
                    max_revisions,
                )
            except PiazzaNormalizationError:
                raise PiazzaClientError("Piazza returned an unusable post") from None
            return self._response(**self._serialize_post_history(history))

        return await self._cached(
            f"history:{course_id}:{post_number}:{max_revisions}",
            load,
        )

    async def search_posts(
        self,
        course_id: str,
        query: str,
        max_results: int = 10,
    ) -> dict[str, Any]:
        normalized_query = self._validate_query(query)
        self._validate_integer(max_results, "max_results", 1, 25)
        await self._require_course(course_id)

        async def load() -> dict[str, Any]:
            raw_posts = await self.client.search_posts(course_id, normalized_query)
            posts, skipped = self._normalize_summaries(
                raw_posts,
                course_id,
                max_results,
            )
            return self._response(
                course_id=course_id,
                query=normalized_query,
                returned_count=len(posts),
                skipped_post_count=skipped,
                truncated=len(raw_posts) > max_results,
                posts=posts,
            )

        cache_query = normalized_query.casefold()
        return await self._cached(
            f"search:{course_id}:{cache_query}:{max_results}",
            load,
        )

    async def list_filtered_posts(
        self,
        course_id: str,
        filters: list[str],
        folder_name: str | None = None,
        max_results: int = 10,
    ) -> dict[str, Any]:
        canonical_filters = self._validate_filters(filters)
        self._validate_integer(max_results, "max_results", 1, 25)
        normalized_folder = self._validate_filter_folder(
            canonical_filters,
            folder_name,
        )
        await self._require_course(course_id)

        async def load() -> dict[str, Any]:
            feed_maps: list[dict[int, PiazzaPostSummary]] = []
            skipped = 0
            scan_truncated = False

            for filter_name in canonical_filters:
                raw_posts = await self.client.list_filtered_posts(
                    course_id,
                    filter_name,
                    normalized_folder if filter_name == "folder" else None,
                )
                scan_truncated = (
                    scan_truncated
                    or len(raw_posts) > MAX_PIAZZA_FILTER_FEED_SCAN
                )
                normalized_posts: dict[int, PiazzaPostSummary] = {}
                for raw in raw_posts[:MAX_PIAZZA_FILTER_FEED_SCAN]:
                    try:
                        summary = self.normalizer.normalize_summary(
                            raw,
                            course_id,
                        )
                    except PiazzaNormalizationError:
                        skipped += 1
                        continue
                    normalized_posts.setdefault(summary.post_number, summary)
                feed_maps.append(normalized_posts)

            matching_post_numbers = set(feed_maps[0])
            for feed_map in feed_maps[1:]:
                matching_post_numbers.intersection_update(feed_map)

            matched_posts = [
                self._serialize_summary(summary)
                for post_number, summary in feed_maps[0].items()
                if post_number in matching_post_numbers
            ]
            return self._response(
                course_id=course_id,
                filters=list(canonical_filters),
                match_mode="all",
                folder_name=normalized_folder,
                upstream_request_count=len(canonical_filters),
                returned_count=min(len(matched_posts), max_results),
                skipped_post_count=skipped,
                truncated=(
                    scan_truncated or len(matched_posts) > max_results
                ),
                posts=matched_posts[:max_results],
            )

        cache_filters = ",".join(canonical_filters)
        cache_folder = normalized_folder or ""
        return await self._cached(
            (
                f"filtered-feed:{course_id}:{cache_filters}:"
                f"{cache_folder}:{max_results}"
            ),
            load,
        )

    async def list_recent_activity(
        self,
        course_ids: list[str] | None = None,
        hours: int = 24,
        max_results: int = 25,
    ) -> dict[str, Any]:
        self._validate_integer(hours, "hours", 1, 720)
        self._validate_integer(max_results, "max_results", 1, 50)
        selected, parts = await self._select_courses(course_ids)
        cutoff = self.utc_now_provider() - timedelta(hours=hours)

        matches = []
        courses = []
        errors = []
        for position, (course_id, name) in enumerate(selected):
            feed, error = await self._attempt(self._activity_feed(course_id))
            entry = {
                "course_id": course_id,
                "name": name,
                **self._status(error),
                "matched_count": 0,
                "undated_post_count": 0,
                "skipped_post_count": 0,
                "coverage_complete": False,
            }
            courses.append(entry)
            if feed is None:
                errors.append(error)
                continue
            parts.append(feed)
            entry["skipped_post_count"] = feed["skipped_post_count"]
            entry["coverage_complete"] = (
                feed["raw_count"] < PIAZZA_ACTIVITY_PAGE_SIZE
            )
            for post in feed["posts"]:
                if post["updated_at"] is None:
                    entry["undated_post_count"] += 1
                    continue
                updated = self.normalizer.parse_timestamp(post["updated_at"])
                if updated >= cutoff:
                    entry["matched_count"] += 1
                    matches.append(
                        ((updated, -position, post["post_number"]), post)
                    )
                elif post["is_pinned"] is False:
                    # Only pinned posts are out of order, so the page reached
                    # back past the cutoff.
                    entry["coverage_complete"] = True
        self._raise_if_all_failed(errors, selected)

        matches.sort(key=lambda match: match[0], reverse=True)
        posts = [post for _, post in matches[:max_results]]
        return self._combined_response(
            parts,
            hours=hours,
            since=cutoff.isoformat(),
            returned_count=len(posts),
            truncated=len(matches) > max_results,
            posts=posts,
            courses=courses,
        )

    async def _activity_feed(self, course_id: str) -> dict[str, Any]:
        """Load one course's newest posts, cached for any number of hours."""

        async def load() -> dict[str, Any]:
            raw_posts = await self.client.list_posts(
                course_id,
                PIAZZA_ACTIVITY_PAGE_SIZE,
                0,
            )
            posts, skipped = self._normalize_summaries(
                raw_posts,
                course_id,
                PIAZZA_ACTIVITY_PAGE_SIZE,
            )
            return self._response(
                raw_count=len(raw_posts),
                skipped_post_count=skipped,
                posts=posts,
            )

        return await self._cached(f"activity:{course_id}", load)

    async def search_all_courses(
        self,
        query: str,
        course_ids: list[str] | None = None,
        max_results_per_course: int = 5,
    ) -> dict[str, Any]:
        normalized_query = self._validate_query(query)
        self._validate_integer(
            max_results_per_course,
            "max_results_per_course",
            1,
            5,
        )
        selected, parts = await self._select_courses(course_ids)

        courses = []
        errors = []
        for course_id, name in selected:
            result, error = await self._attempt(
                self.search_posts(
                    course_id,
                    normalized_query,
                    max_results_per_course,
                )
            )
            if result is None:
                errors.append(error)
            else:
                parts.append(result)
            courses.append(
                {
                    "course_id": course_id,
                    "name": name,
                    **self._status(error),
                    "returned_count": result["returned_count"] if result else 0,
                    "truncated": result["truncated"] if result else False,
                    "posts": result["posts"] if result else [],
                }
            )
        self._raise_if_all_failed(errors, selected)

        return self._combined_response(
            parts,
            query=normalized_query,
            returned_count=sum(course["returned_count"] for course in courses),
            courses=courses,
        )

    async def get_posts(
        self,
        course_id: str,
        post_numbers: list[int],
    ) -> dict[str, Any]:
        self._validate_unique_list(post_numbers, "post_numbers", int)
        for post_number in post_numbers:
            self._validate_integer(
                post_number,
                "post_numbers items",
                1,
                1_000_000_000,
            )
        await self._require_course(course_id)

        parts = []
        failed = []
        errors = []
        omitted = []
        length = 0
        for position, post_number in enumerate(post_numbers):
            if length >= MAX_PIAZZA_BATCH_LENGTH:
                # Not fetched, so Piazza does not mark them as read.
                omitted = post_numbers[position:]
                break
            result, error = await self._attempt(
                self.get_post(course_id, post_number)
            )
            if result is None:
                errors.append(error)
                failed.append(
                    {
                        "post_number": post_number,
                        "error_code": self._status(error)["error_code"],
                    }
                )
                continue
            parts.append(result)
            length += len(json.dumps(result["thread"], ensure_ascii=False))
        self._raise_if_all_failed(errors, post_numbers)

        return self._combined_response(
            parts,
            course_id=course_id,
            returned_count=len(parts),
            threads=[part["thread"] for part in parts],
            failed=failed,
            omitted_post_numbers=omitted,
        )

    async def _select_courses(
        self,
        course_ids: list[str] | None,
    ) -> tuple[list[tuple[str, str]], list[dict[str, Any]]]:
        """Return course IDs with names, and any response used to choose them."""
        if course_ids is not None:
            self._validate_unique_list(course_ids, "course_ids", str)
            return [
                (course_id, await self._require_course(course_id))
                for course_id in course_ids
            ], []

        directory = await self._course_directory()
        courses = [
            (course["course_id"], course["name"])
            for course in directory["courses"]
            if course["is_active"] is not False
        ]
        if not courses:
            raise PiazzaClientError("No active Piazza courses found")
        if len(courses) > MAX_PIAZZA_BATCH_ITEMS:
            raise PiazzaValidationError(
                "More than 10 active courses; pass course_ids"
            )
        return courses, [directory]

    @staticmethod
    async def _attempt(
        load: Awaitable[dict[str, Any]],
    ) -> tuple[dict[str, Any] | None, PiazzaClientError | None]:
        """Return a result or the failure that affects only this item."""
        try:
            return await load, None
        except PiazzaAuthenticationError:
            raise
        except PiazzaClientError as error:
            return None, error

    @staticmethod
    def _status(error: PiazzaClientError | None) -> dict[str, str | None]:
        if error is None:
            return {"status": "ok", "error_code": None}
        if isinstance(error, PiazzaTimeoutError):
            code = "timeout"
        elif isinstance(error, PiazzaResponseError):
            code = "invalid_response"
        else:
            code = "unavailable"
        return {"status": "failed", "error_code": code}

    @staticmethod
    def _raise_if_all_failed(
        errors: list[PiazzaClientError],
        items: list[Any],
    ) -> None:
        if len(errors) == len(items):
            raise errors[0]

    def _combined_response(
        self,
        parts: list[dict[str, Any]],
        **values: Any,
    ) -> dict[str, Any]:
        """Report the age of the oldest part, not the time of assembly."""
        return self._response(
            fetched_at=min(
                (part["fetched_at"] for part in parts),
                key=datetime.fromisoformat,
            ),
            stale=any(part["stale"] for part in parts),
            **values,
        )

    async def _cached(
        self,
        key: str,
        loader: Callable[[], Awaitable[dict[str, Any]]],
    ) -> dict[str, Any]:
        now = self.monotonic_provider()
        cached = self._cache.get(key)
        if cached is not None and now - cached[0] < PIAZZA_CACHE_SECONDS:
            return deepcopy(cached[1])
        try:
            result = await loader()
        except PiazzaAuthenticationError:
            # Never hidden behind stale data, because the user has to act.
            raise
        except PiazzaClientError:
            if cached is None:
                raise
            result = deepcopy(cached[1])
            result["stale"] = True
            return result
        self._cache[key] = (now, deepcopy(result))
        return result

    def _normalize_summaries(
        self,
        raw_posts: list[dict[str, Any]],
        course_id: str,
        limit: int,
    ) -> tuple[list[dict[str, Any]], int]:
        posts = []
        skipped = 0
        for raw in raw_posts:
            if len(posts) >= limit:
                break
            try:
                summary = self.normalizer.normalize_summary(raw, course_id)
            except PiazzaNormalizationError:
                skipped += 1
                continue
            posts.append(self._serialize_summary(summary))
        return posts, skipped

    async def _require_course(self, course_id: str) -> str:
        """Return the course's name, or reject one the user may not read.

        Validate other input first, because this may make a request.
        """
        if not isinstance(course_id, str) or not COURSE_ID_PATTERN.fullmatch(
            course_id
        ):
            raise PiazzaValidationError("course_id is not a valid course ID")
        if self.config.courses is not None:
            if course_id not in self.config.courses:
                raise PiazzaValidationError(
                    "course_id is not a configured Piazza course"
                )
            return self.config.courses[course_id]
        directory = await self._course_directory()
        for course in directory["courses"]:
            if course["course_id"] == course_id:
                return course["name"]
        raise PiazzaValidationError(
            "course_id is not one of your Piazza courses"
        )

    @staticmethod
    def _validate_query(query: object) -> str:
        if not isinstance(query, str):
            raise PiazzaValidationError("query must be a string")
        normalized_query = query.strip()
        if not normalized_query:
            raise PiazzaValidationError("query must not be empty")
        if len(normalized_query) > 200:
            raise PiazzaValidationError("query cannot exceed 200 characters")
        return normalized_query

    @staticmethod
    def _validate_unique_list(values: object, name: str, kind: type) -> None:
        if (
            type(values) is not list
            or not 1 <= len(values) <= MAX_PIAZZA_BATCH_ITEMS
            or any(type(value) is not kind for value in values)
        ):
            raise PiazzaValidationError(
                f"{name} must be a list of 1 to {MAX_PIAZZA_BATCH_ITEMS} values"
            )
        if len(set(values)) != len(values):
            raise PiazzaValidationError(f"{name} must be unique")

    @staticmethod
    def _validate_filters(filters: object) -> tuple[str, ...]:
        valid_filters = set(PIAZZA_FILTER_ORDER)
        if (
            type(filters) is not list
            or not 1 <= len(filters) <= MAX_PIAZZA_FILTERS
            or any(type(value) is not str for value in filters)
            or any(value not in valid_filters for value in filters)
            or len(set(filters)) != len(filters)
        ):
            raise PiazzaValidationError(
                "filters must contain 1 to 3 unique values from updated, "
                "unread, unanswered, following, or folder"
            )
        return tuple(value for value in PIAZZA_FILTER_ORDER if value in filters)

    @staticmethod
    def _validate_filter_folder(
        filters: tuple[str, ...],
        folder_name: object,
    ) -> str | None:
        if "folder" not in filters:
            if folder_name is not None:
                raise PiazzaValidationError(
                    "folder_name is only valid for the folder filter"
                )
            return None
        if type(folder_name) is not str or not folder_name.strip():
            raise PiazzaValidationError(
                "folder_name is required for the folder filter"
            )
        normalized_folder = folder_name.strip()
        if len(normalized_folder) > 100:
            raise PiazzaValidationError("folder_name cannot exceed 100 characters")
        return normalized_folder

    @staticmethod
    def _validate_integer(
        value: int,
        name: str,
        minimum: int,
        maximum: int,
    ) -> None:
        if type(value) is not int or not minimum <= value <= maximum:
            raise PiazzaValidationError(
                f"{name} must be an integer from {minimum} to {maximum}"
            )

    def _response(self, **values: Any) -> dict[str, Any]:
        return {
            "source": "piazza",
            "content_trust": "untrusted_user_generated",
            "fetched_at": self.utc_now_provider().isoformat(),
            "stale": False,
            "limitations": list(PIAZZA_LIMITATIONS),
            **values,
        }

    @classmethod
    def _serialize_message(cls, message: PiazzaMessage) -> dict[str, Any]:
        return {
            "kind": message.kind,
            "body": message.body,
            "created_at": message.created_at,
            "updated_at": message.updated_at,
            "children": [
                cls._serialize_message(child) for child in message.children
            ],
            "truncated": message.truncated,
            "resolved": message.resolved,
            "instructor_endorsed": message.instructor_endorsed,
        }

    @staticmethod
    def _serialize_summary(summary: PiazzaPostSummary) -> dict[str, Any]:
        return {
            "post_number": summary.post_number,
            "course_id": summary.course_id,
            "kind": summary.kind,
            "subject": summary.subject,
            "snippet": summary.snippet,
            "folders": list(summary.folders),
            "created_at": summary.created_at,
            "updated_at": summary.updated_at,
            "resolved": summary.resolved,
            "source_url": summary.source_url,
            "truncated": summary.truncated,
            "has_instructor_answer": summary.has_instructor_answer,
            "has_student_answer": summary.has_student_answer,
            "unresolved_followup_count": summary.unresolved_followup_count,
            "instructor_endorsed": summary.instructor_endorsed,
            "is_unread": summary.is_unread,
            "is_pinned": summary.is_pinned,
        }

    @staticmethod
    def _serialize_revision(revision: PiazzaRevision) -> dict[str, Any]:
        return {
            "sequence": revision.sequence,
            "subject": revision.subject,
            "body": revision.body,
            "created_at": revision.created_at,
            "truncated": revision.truncated,
        }

    @classmethod
    def _serialize_post_history(
        cls,
        history: PiazzaPostHistory,
    ) -> dict[str, Any]:
        return {
            "course_id": history.course_id,
            "post_number": history.post_number,
            "history_available": history.history_available,
            "ordering": history.ordering,
            "returned_count": len(history.revisions),
            "skipped_revision_count": history.skipped_revision_count,
            "truncated": history.truncated,
            "revisions": [
                cls._serialize_revision(revision)
                for revision in history.revisions
            ],
        }

    @classmethod
    def _serialize_thread(cls, thread: PiazzaThread) -> dict[str, Any]:
        return {
            "post_number": thread.post_number,
            "course_id": thread.course_id,
            "kind": thread.kind,
            "subject": thread.subject,
            "body": thread.body,
            "folders": list(thread.folders),
            "created_at": thread.created_at,
            "updated_at": thread.updated_at,
            "resolved": thread.resolved,
            "instructor_answer": (
                cls._serialize_message(thread.instructor_answer)
                if thread.instructor_answer is not None
                else None
            ),
            "student_answer": (
                cls._serialize_message(thread.student_answer)
                if thread.student_answer is not None
                else None
            ),
            "followups": [
                cls._serialize_message(message) for message in thread.followups
            ],
            "source_url": thread.source_url,
            "truncated": thread.truncated,
            "skipped_child_count": thread.skipped_child_count,
            "unresolved_followup_count": thread.unresolved_followup_count,
            "instructor_endorsed": thread.instructor_endorsed,
            "is_pinned": thread.is_pinned,
        }
