"""Exception hierarchy.

The split that matters at runtime is :class:`TransientError` vs
:class:`PermanentError`.  The polling loop retries the former with backoff and
stops re-trying the latter until configuration changes.
"""

from __future__ import annotations


class DaylistError(Exception):
    """Base class for every error this package raises deliberately."""


class ConfigError(DaylistError):
    """Configuration is missing, malformed, or internally inconsistent."""


class TransientError(DaylistError):
    """Something failed but is expected to work again on its own.

    Network blips, 5xx responses, rate limiting.  The runner keeps going.
    """

    def __init__(self, message: str, retry_after: float | None = None) -> None:
        super().__init__(message)
        self.retry_after = retry_after


class PermanentError(DaylistError):
    """Retrying without human intervention will not help."""


class RateLimitedError(TransientError):
    """HTTP 429.  ``retry_after`` carries the server's requested delay."""


class AuthError(PermanentError):
    """Credentials are absent, invalid, or revoked."""


class AuthExpiredError(TransientError):
    """The access token expired; refreshing should fix it."""


class NotFoundError(PermanentError):
    """The playlist does not exist, or this token may not see it."""


class SourceError(DaylistError):
    """A source could not produce a snapshot."""


class AllSourcesFailedError(TransientError):
    """Every configured source failed for one poll.

    Carries the per-source causes so operators can see the whole picture in a
    single log line instead of five.
    """

    def __init__(self, failures: dict[str, BaseException]) -> None:
        detail = "; ".join(f"{name}: {exc}" for name, exc in failures.items())
        super().__init__(f"all sources failed ({detail})")
        self.failures = failures

    @property
    def all_permanent(self) -> bool:
        """True when no configured source can recover without intervention."""
        return bool(self.failures) and all(
            isinstance(exc, PermanentError) for exc in self.failures.values()
        )


class WriterError(DaylistError):
    """An output writer failed to persist a snapshot."""
