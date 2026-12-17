"""Failure taxonomy. The class decides what the system does next."""


class PublishError(Exception):
    error_class = "unknown"
    retry_automatically = False


class Transient(PublishError):
    """Network problem / 5xx: retried automatically with backoff, resuming from saved progress."""
    error_class = "transient"
    retry_automatically = True


class RateLimited(PublishError):
    """Wait, then continue; does not consume an attempt."""
    error_class = "rate_limited"

    def __init__(self, msg, retry_after=300):
        super().__init__(msg)
        self.retry_after = retry_after


class QuotaExceeded(PublishError):
    error_class = "quota_exceeded"

    def __init__(self, msg, retry_after=3600):
        super().__init__(msg)
        self.retry_after = retry_after


class TokenExpired(PublishError):
    """Credentials rejected (after one refresh attempt). A person must reconnect the account."""
    error_class = "token_expired"


class Rejected(PublishError):
    """The platform refused this content/request (4xx). Retrying unchanged will not help."""
    error_class = "platform_rejected"


class Invalid(PublishError):
    """Our own pre-flight / configuration problem."""
    error_class = "validation"


class Ambiguous(PublishError):
    """The irreversible step may or may not have happened. NEVER blind-retry: a person must check the platform."""
    error_class = "ambiguous"


class Cancelled(PublishError):
    error_class = "cancelled"
