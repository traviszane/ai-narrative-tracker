class RateLimitError(Exception):
    """Raised by adapters for retryable errors (HTTP 429, 503, per-minute quota)."""


class QuotaExhaustedError(RateLimitError):
    """The provider's daily quota is used up. Not retried: stop classifying for this run."""
