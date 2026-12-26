import asyncio
from collections.abc import Awaitable, Callable
import time
from typing import Any, Protocol, TypeVar

from piazza_api import Piazza
from piazza_api.exceptions import (
    AuthenticationError,
    NotAuthenticatedError,
    RequestError,
)
from piazza_api.rpc import PiazzaRPC
import requests
from requests.cookies import CookieConflictError

from ask_piazza.config import PiazzaConfig

from .errors import PiazzaAuthenticationError, PiazzaClientError
from .session import load_session


MIN_REQUEST_INTERVAL_SECONDS = 0.5


class PiazzaTimeoutError(PiazzaClientError):
    """Raised when Piazza does not respond before the configured timeout."""


class PiazzaResponseError(PiazzaClientError):
    """Raised when Piazza returns an unusable response."""


class _SessionExpired(Exception):
    """Raised inside the client when Piazza no longer accepts the session."""


class PiazzaClientProtocol(Protocol):
    async def list_courses(self) -> list[dict[str, Any]]: ...

    async def list_posts(
        self,
        course_id: str,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]: ...

    async def get_post(
        self,
        course_id: str,
        post_number: int,
    ) -> dict[str, Any]: ...

    async def search_posts(
        self,
        course_id: str,
        query: str,
    ) -> list[dict[str, Any]]: ...

    async def list_filtered_posts(
        self,
        course_id: str,
        filter_name: str,
        folder_name: str | None,
    ) -> list[dict[str, Any]]: ...


class _TimeoutSession(requests.Session):
    def __init__(self, timeout_seconds: float):
        super().__init__()
        self.timeout_seconds = timeout_seconds

    def request(self, method, url, **kwargs):
        kwargs.setdefault("timeout", self.timeout_seconds)
        return super().request(method, url, **kwargs)


def create_rpc(timeout_seconds: float) -> PiazzaRPC:
    """Return a logged-out Piazza connection whose requests time out."""
    rpc = PiazzaRPC()
    rpc.session = _TimeoutSession(timeout_seconds)
    return rpc


T = TypeVar("T")


class PiazzaClient:
    """Async, bounded adapter around the synchronous unofficial Piazza API."""

    def __init__(
        self,
        config: PiazzaConfig,
        *,
        clock: Callable[[], float] = time.monotonic,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self.config = config
        self._clock = clock
        self._sleep = sleep
        self._last_start: float | None = None
        self._piazza: Piazza | None = None
        self._lock = asyncio.Lock()

    async def list_courses(self) -> list[dict[str, Any]]:
        return await self._run(self._load_courses)

    @staticmethod
    def _load_courses(piazza: Piazza) -> list[dict[str, Any]]:
        """Read enrolled courses with fields that ``piazza-api`` drops."""
        status = piazza.get_user_status()
        if not isinstance(status, dict) or not status.get("id"):
            raise _SessionExpired
        networks = status.get("networks")
        if not isinstance(networks, list):
            raise PiazzaResponseError("Piazza returned an invalid course list")
        courses = []
        for network in networks:
            if not isinstance(network, dict):
                continue
            staff = network.get("prof_hash")
            courses.append(
                {
                    "nid": network.get("id"),
                    "name": network.get("name"),
                    "num": network.get("course_number"),
                    "term": network.get("term"),
                    "status": network.get("status"),
                    "folders": network.get("folders"),
                    "is_ta": (
                        status["id"] in staff
                        if isinstance(staff, (dict, list))
                        else None
                    ),
                }
            )
        return courses

    async def list_posts(
        self,
        course_id: str,
        limit: int,
        offset: int,
    ) -> list[dict[str, Any]]:
        result = await self._run(
            lambda piazza: piazza.network(course_id).get_feed(limit, offset)
        )
        return self._extract_posts(result, "Piazza feed")

    async def get_post(
        self,
        course_id: str,
        post_number: int,
    ) -> dict[str, Any]:
        result = await self._run(
            lambda piazza: piazza.network(course_id).get_post(post_number)
        )
        if not isinstance(result, dict) or not result:
            raise PiazzaResponseError("Piazza returned an invalid post")
        return result

    async def search_posts(
        self,
        course_id: str,
        query: str,
    ) -> list[dict[str, Any]]:
        result = await self._run(
            lambda piazza: piazza.network(course_id).search_feed(query)
        )
        return self._extract_posts(result, "Piazza search")

    async def list_filtered_posts(
        self,
        course_id: str,
        filter_name: str,
        folder_name: str | None,
    ) -> list[dict[str, Any]]:
        def load(piazza: Piazza) -> Any:
            if filter_name in {"unread", "unanswered"}:
                return self._load_direct_filter(piazza, course_id, filter_name)
            network = piazza.network(course_id)
            if filter_name == "updated":
                feed_filter = network.feed_filters.unread()
            elif filter_name == "following":
                feed_filter = network.feed_filters.following()
            elif filter_name == "folder":
                feed_filter = network.feed_filters.folder(folder_name)
            else:
                raise PiazzaClientError("Unsupported Piazza feed filter")
            return network.get_filtered_feed(feed_filter)

        result = await self._run(load)
        return self._extract_posts(result, "filtered Piazza feed")

    @staticmethod
    def _load_direct_filter(
        piazza: Piazza,
        course_id: str,
        filter_name: str,
    ) -> Any:
        """Request a feed filter that ``piazza-api`` has no class for."""
        result = piazza._rpc_api.request(
            "network.filter_feed",
            {"sort": "updated", filter_name: 1},
            nid=course_id,
        )
        if not isinstance(result, dict) or result.get("error"):
            raise PiazzaResponseError("Piazza rejected the feed filter")
        return result.get("result")

    async def _run(self, operation: Callable[[Piazza], T]) -> T:
        async with self._lock:
            await self._space_requests()
            return await asyncio.to_thread(self._run_sync, operation)

    async def _space_requests(self) -> None:
        """Keep operations apart, so that bursts do not get the account blocked."""
        if self._last_start is not None:
            elapsed = self._clock() - self._last_start
            if elapsed < MIN_REQUEST_INTERVAL_SECONDS:
                await self._sleep(MIN_REQUEST_INTERVAL_SECONDS - elapsed)
        self._last_start = self._clock()

    def _run_sync(self, operation: Callable[[Piazza], T]) -> T:
        """Run one operation, logging in again once if the session expired."""
        for _ in range(2):
            if self._piazza is None:
                self._start_session()
            # requests' JSON error is also a ValueError and a RequestException,
            # so the order of these handlers matters.
            try:
                return operation(self._piazza)
            except PiazzaClientError:
                raise
            except requests.Timeout:
                raise PiazzaTimeoutError("Piazza request timed out") from None
            except (
                _SessionExpired,
                AuthenticationError,
                NotAuthenticatedError,
                CookieConflictError,
            ):
                pass
            except RequestError:
                self._raise_unless_expired(
                    PiazzaClientError("Piazza rejected the request")
                )
            except ValueError:
                self._raise_unless_expired(
                    PiazzaResponseError("Piazza returned an invalid response")
                )
            except requests.RequestException:
                raise PiazzaClientError("Unable to reach Piazza") from None
            except Exception:
                raise PiazzaClientError("Unable to load Piazza data") from None
            self._piazza = None

        if self.config.email is not None:
            raise PiazzaAuthenticationError("Unable to authenticate with Piazza")
        raise PiazzaAuthenticationError(
            "Your Piazza session expired. Run ask-piazza login in a terminal, "
            "then try again"
        )

    def _raise_unless_expired(self, failure: PiazzaClientError) -> None:
        """Raise ``failure`` if the session works; return if it expired.

        Piazza reports an expired session like any other rejected request, so
        this asks for the account status to tell them apart.
        """
        try:
            status = self._piazza.get_user_status()
        except requests.Timeout:
            raise PiazzaTimeoutError("Piazza request timed out") from None
        except requests.RequestException as error:
            if isinstance(error, ValueError):
                return
            raise PiazzaClientError("Unable to reach Piazza") from None
        except Exception:
            return
        if isinstance(status, dict) and status.get("id"):
            raise failure from None

    def _start_session(self) -> None:
        """Authenticate once; a failure here is never retried."""
        try:
            self._authenticate()
        except PiazzaClientError:
            raise
        except requests.Timeout:
            raise PiazzaTimeoutError("Piazza request timed out") from None
        except Exception as error:
            if isinstance(error, requests.RequestException) and not isinstance(
                error, ValueError
            ):
                raise PiazzaClientError("Unable to reach Piazza") from None
            raise PiazzaAuthenticationError(
                "Unable to authenticate with Piazza"
            ) from None

    def _authenticate(self) -> None:
        rpc = create_rpc(self.config.request_timeout_seconds)
        if self.config.email is not None:
            rpc.user_login(
                email=self.config.email,
                password=self.config.password,
            )
        else:
            # Read every time, so a new login works without a restart.
            session_id = load_session(self.config.session_file)
            if session_id is None:
                raise PiazzaAuthenticationError(
                    "Not logged in to Piazza. Run ask-piazza login in a "
                    "terminal, then try again"
                )
            rpc.set_cookies({"session_id": session_id})
        self._piazza = Piazza(piazza_rpc=rpc)

    @staticmethod
    def _require_dict_list(value: Any, label: str) -> list[dict[str, Any]]:
        if not isinstance(value, list) or any(
            not isinstance(item, dict) for item in value
        ):
            raise PiazzaResponseError(f"Piazza returned an invalid {label}")
        return value

    @classmethod
    def _extract_posts(
        cls,
        value: Any,
        label: str,
    ) -> list[dict[str, Any]]:
        if isinstance(value, list):
            return cls._require_dict_list(value, label)
        if isinstance(value, dict):
            for key in ("feed", "posts", "results"):
                if key in value:
                    return cls._require_dict_list(value[key], label)
        raise PiazzaResponseError(f"Piazza returned an invalid {label}")
