"""Exception hierarchy shared by every provider, real or fake.

Two flags drive caller behaviour:

* ``retryable``: the same call may succeed if repeated after a backoff.
* ``write_may_have_happened``: a mutating call failed in a way where the
  server may still have applied it (e.g. a timeout). Callers must reconcile
  (look for the result) instead of blindly retrying, or they risk duplicates.
"""

from __future__ import annotations


class JobPilotError(Exception):
    """Base class for all JobPilot errors."""


class ConfigError(JobPilotError):
    """The config file is missing, unreadable or invalid."""


class AuthError(JobPilotError):
    """Base for authentication / authorization problems."""


class CredentialsMissingError(AuthError):
    """The OAuth client file (credentials.json) is not where we expect it."""


class AuthRequiredError(AuthError):
    """No usable token: the user needs to run ``jobpilot auth``."""


class IllegalTransitionError(JobPilotError):
    """An application status change that the state machine forbids."""


class DuplicateDraftError(JobPilotError):
    """A draft of this kind already exists (or is being created) for this thread."""


class LeaseLostError(JobPilotError):
    """Our claim on a message expired and another run took it over mid-work."""


class LocalFileError(JobPilotError):
    """A local file or directory could not be read or written."""


class SendBlockedError(JobPilotError):
    """The HTTP guard refused a request that would deliver email. Never caught/retried."""


class ProviderError(JobPilotError):
    """A mail/calendar provider call failed."""

    default_retryable = False

    def __init__(
        self,
        message: str = "",
        *,
        retryable: bool | None = None,
        write_may_have_happened: bool = False,
        status: int | None = None,
        retry_after: float | None = None,
    ) -> None:
        super().__init__(message or self.__class__.__name__)
        self.retryable = self.default_retryable if retryable is None else retryable
        self.write_may_have_happened = write_may_have_happened
        self.status = status
        self.retry_after = retry_after  # seconds, from a Retry-After header


class RateLimitError(ProviderError):
    default_retryable = True


class ServerError(ProviderError):
    default_retryable = True


class ProviderTimeout(ProviderError):
    default_retryable = True


class NetworkError(ProviderError):
    """Connection-level failure (DNS, refused, reset)."""

    default_retryable = True


class AuthExpiredError(ProviderError, AuthError):
    """Token expired or revoked. Never retried; the user must re-run ``jobpilot auth``."""

    def __init__(self, message: str = "", **kwargs) -> None:
        super().__init__(
            message or "Google authorization expired or was revoked. Run `jobpilot auth` again.",
            **kwargs,
        )


class PermissionDeniedError(ProviderError):
    """403 that is not a rate limit (e.g. missing scope)."""


class NotFoundError(ProviderError):
    pass


class ClientError(ProviderError):
    """Any other 4xx: our request was wrong; retrying will not help."""


class LLMError(JobPilotError):
    """An LLM call failed. ``retryable`` says whether repeating it later may help."""

    def __init__(self, message: str = "", *, retryable: bool = False) -> None:
        super().__init__(message or self.__class__.__name__)
        self.retryable = retryable


class LLMUnavailableError(LLMError):
    """The LLM cannot be used at all right now (bad/missing API key, unknown model,
    repeated outages). Not the message's fault: stops the drain without counting."""


class LLMOutputError(LLMError):
    """The model answered, but not usably (refusal, max_tokens, invalid JSON)."""

    def __init__(self, message: str = "", *, stop_reason: str | None = None, **kw) -> None:
        super().__init__(message, **kw)
        self.stop_reason = stop_reason


class CassetteMissError(LLMError):
    """Replay mode found no recorded response for a request (never goes to the network)."""
